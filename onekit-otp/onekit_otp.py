"""'휴대폰과 연결' 앱 화면에서 인증번호를 읽어 입력칸에 자동 입력 (Windows 전용).

왼쪽 메시지 목록에서 지정한 발신번호의 최신 문자만 읽는다.
확인 버튼은 누르지 않으며, 번호를 저장하거나 외부로 보내지 않는다.
"""
import ctypes as C
import asyncio
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import namedtuple
from ctypes import wintypes as W
from pathlib import Path

from shortcut import open_receiver

if sys.platform == "win32":
    import winreg

HERE = Path(__file__).parent
CODE = re.compile(r"(?<!\d)\d{6}(?!\d)")
HIDDEN = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
DASH = r"[\s\-\u2010-\u2015]*"
FRESH = 3        # 목록에 표시된 도착 시각이 이 시간(분) 안이면 방금 온 문자로 본다
CLOCK = re.compile(r"(오전|오후|AM|PM)?\s*(\d{1,2}):(\d{2})\s*(AM|PM)?", re.I)
AUTO_AGE = 180  # 새 번호가 나타난 뒤 자동 입력을 시도하는 시간(초)
WATCH = 600     # 인증 창이 앞에 온 뒤 최소화된 앱을 펼쳐 두고 확인하는 시간(초)
LOAD = 8        # 앱을 새로 켰을 때 메시지 목록이 뜨기를 기다리는 시간(초)
GUARD = 3       # 앱을 켠 직후 창이 다시 펼쳐지지 않게 지켜보는 시간(초)
SETTLE = 4      # 앱을 펼친 직후 화면이 최신으로 바뀌기를 기다리는 시간(초)
SHORTCUT_WAIT = 20  # 아이폰 단축어를 이만큼 기다려도 번호가 안 오면 '휴대폰과 연결'로 읽는다(초)
VK_F8 = 0x77
HOST = "com.onekit.otp"  # 확장 프로그램이 이 프로그램을 부르는 이름
EXTENSION_ID = "kbooikbeelgjfmmfgofaepajijlipbgj"  # extension/manifest.json의 key로 정해지는 값
BROWSERS = (r"Google\Chrome", r"Microsoft\Edge")

# 화면 요소: 종류, 글자, 왼쪽/위 좌표, 높이
Node = namedtuple("Node", "kind text x y h")


def sender_pattern(number):
    return re.compile(r"(?<!\d)(?:\+82" + DASH + ")?" + DASH.join(re.sub(r"\D", "", number)) + r"(?!\d)")


def is_fresh(text, now, limit=FRESH):
    """'오후 3:20' 같은 도착 시각이 limit분 안인지 확인한다."""
    if limit < 0:
        return False
    if text.strip() in ("방금", "지금", "Now", "Just now"):
        return True
    m = CLOCK.fullmatch(text.strip())
    if not m:
        return False
    half, hour, minute = (m[1] or m[4] or "").upper(), int(m[2]), int(m[3])
    if half:
        hour = hour % 12 + (12 if half in ("오후", "PM") else 0)
    age = (now.tm_hour * 60 + now.tm_min - hour * 60 - minute) % 1440
    return age <= limit or age == 1439  # 시계가 1분 어긋난 경우까지 허용


def fresh_limit(login):
    """로그인한 분(分)부터 지금까지 몇 분인지. 이보다 먼저 온 문자는 로그인 전의 것이다."""
    return min(FRESH, int(time.time() // 60 - login // 60))


def candidates(nodes, cfg, limit=FRESH, now=None):
    """왼쪽 목록의 미리보기에 보이는 최신 번호 [(번호, limit분 안에 왔는지)]. 열려 있는 대화창은 읽지 않는다."""
    now = now or time.localtime()
    sender = sender_pattern(cfg["sender"])
    labels = [n for n in nodes if sender.fullmatch(n.text.strip())]

    def near(a, b, times):
        return abs(a.x - b.x) <= times * b.h

    # 같은 세로줄에 발신번호가 여러 번 나오면(제목, 부제목, 말풍선) 대화창이다
    chat = [s for s in labels if sum(near(o, s, 3) for o in labels) >= 2]
    listing = [s for s in labels if s not in chat]
    left = []
    for n in nodes:
        codes = set(CODE.findall(n.text))
        if len(codes) != 1 or cfg["keyword"] not in n.text:
            continue
        code, m = codes.pop(), sender.search(n.text)
        if any(near(n, s, 6) and s.y <= n.y + n.h for s in chat):
            continue  # 대화창 안의 문자(예전 번호일 수 있음)
        elif m and m.start() < 30:  # 한 항목에 발신자와 내용이 함께 있는 경우
            left.append((n.x, n.y, code, any(is_fresh(t[0], now, limit) for t in CLOCK.finditer(n.text))))
        else:
            for s in listing:
                if near(n, s, 3) and 0 < n.y - s.y <= 3 * s.h:
                    fresh = any(abs(t.y - s.y) <= s.h and is_fresh(t.text, now, limit) for t in nodes
                                if not any(near(t, c, 3) for c in chat))
                    left.append((n.x, n.y, code, fresh))
    if not left:
        return []
    code = min(left)[2]
    return [(code, any(f[2] == code and f[3] for f in left))]


class Tracker:
    """로그인한 뒤에 온 번호를 한 번만 내준다."""

    def __init__(self):
        self.seen, self.newest, self.pending, self.until = set(), None, None, 0

    def start(self, old):
        """새 로그인: 이미 와 있던 번호는 옛날 번호로 기억하고, 기다리던 번호는 버린다."""
        self.seen.update(old)
        self.newest = self.pending = None

    def update(self, found, now):
        code = next((c for c, fresh in found if fresh and c not in self.seen), None)
        self.seen.update(c for c, _ in found)
        if code:
            self.newest = self.pending = code
            self.until = now + AUTO_AGE
        if now >= self.until:
            self.pending = None
        return self.pending


class Notifications(threading.Thread):
    """Windows 알림으로 온 문자도 함께 확인한다. 쓸 수 없는 환경이면 조용히 끝난다."""

    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg, self.found = cfg, queue.Queue()

    def code_in(self, lines):
        sender = sender_pattern(self.cfg["sender"])
        lines = [HIDDEN.sub("", t).strip() for t in lines]
        text = "\n".join(lines)
        codes = set(CODE.findall(text))
        if any(sender.fullmatch(t) for t in lines) and self.cfg["keyword"] in text and len(codes) == 1:
            return codes.pop()
        return None

    def run(self):
        try:
            asyncio.run(self.watch())
        except Exception:
            pass

    async def watch(self):
        from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
        from winrt.windows.ui.notifications.management import (
            UserNotificationListener as L, UserNotificationListenerAccessStatus as S)
        listener = L.current
        if await listener.request_access_async() != S.ALLOWED:
            return
        seen, first = set(), True
        while True:
            for n in await listener.get_notifications_async(NotificationKinds.TOAST):
                if n.id in seen:
                    continue
                seen.add(n.id)
                try:
                    binding = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                    code = self.code_in([t.text for t in binding.get_text_elements()]) if binding else None
                except (OSError, AttributeError):
                    continue
                if code and not first:  # 시작 전에 와 있던 알림은 무시
                    self.found.put(code)
            first = False
            await asyncio.sleep(0.7)


class KEYBDINPUT(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class MOUSEINPUT(C.Structure):  # INPUT 구조체 크기를 맞추기 위해 필요
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class _U(C.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(C.Structure):
    _fields_ = [("type", W.DWORD), ("u", _U)]


def load_user32():
    u = C.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.restype = W.HWND
    u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    u.GetAsyncKeyState.restype = C.c_short
    u.FindWindowW.argtypes, u.FindWindowW.restype = [W.LPCWSTR, W.LPCWSTR], W.HWND
    u.IsIconic.argtypes = u.IsWindowVisible.argtypes = [W.HWND]
    u.ShowWindow.argtypes = [W.HWND, C.c_int]
    u.SetForegroundWindow.argtypes = [W.HWND]
    u.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
    u.SendInput.argtypes = [W.UINT, C.POINTER(INPUT), C.c_int]
    return u


def front_title(u):
    buf = C.create_unicode_buffer(512)
    u.GetWindowTextW(u.GetForegroundWindow(), buf, 512)
    return buf.value


def allowed(title, titles):
    return any(t.lower() in title.lower() for t in titles)


def type_code(u, code):
    for ch in code:
        ev = (INPUT * 2)()
        for i, flags in enumerate((0, 2)):
            ev[i].type = 1
            ev[i].u.ki = KEYBDINPUT(ord(ch), u.MapVirtualKeyW(ord(ch), 0), flags, 0, 0)
        u.SendInput(2, ev, C.sizeof(INPUT))
        time.sleep(0.04)


def focus(u, hwnd):
    """쓰던 창으로 돌아간다. 움직임이 0인 마우스 입력을 먼저 보내야 Windows가 거부하지 않는다."""
    u.SendInput(1, (INPUT * 1)(), C.sizeof(INPUT))
    u.SetForegroundWindow(hwnd)


class PhoneWindow:
    """'휴대폰과 연결' 창. 최소화돼 있으면 필요할 때만 다른 창 뒤에 펼친다."""

    def __init__(self, u, titles):
        self.u, self.titles, self.opened, self.settle_until = u, titles, None, 0
        self.loaded_at = 0

    def find(self):
        for cls in ("ApplicationFrameWindow", None):
            for title in self.titles:
                hwnd = self.u.FindWindowW(cls, title)
                if hwnd:
                    return hwnd
        return None

    def launch(self):
        """앱이 꺼져 있으면 켜고, 창이 나타나는 즉시 최소화한다."""
        if self.find():
            return
        print("'휴대폰과 연결'을 최소화된 상태로 여는 중입니다.", flush=True)
        front = self.u.GetForegroundWindow()
        self.start_app()
        until, shown = time.monotonic() + 30, False
        while time.monotonic() < until:
            hwnd = self.find()
            if hwnd and self.u.IsWindowVisible(hwnd):
                if not shown:  # 앱이 켜지면서 창을 다시 펼칠 수 있어 잠시 더 지켜본다
                    shown, now = True, time.monotonic()
                    until, self.loaded_at = now + GUARD, now + LOAD
                if not self.u.IsIconic(hwnd):
                    # 앞에 나온 창이면 쓰던 창으로 돌아가고(6), 아니면 활성 창을 건드리지 않는다(7)
                    self.u.ShowWindow(hwnd, 6 if self.u.GetForegroundWindow() == hwnd else 7)
                elif front and front != hwnd and self.u.GetForegroundWindow() == hwnd:
                    focus(self.u, front)  # 최소화된 채 키보드 입력만 잡고 있는 경우
            time.sleep(0.01)

    def start_app(self):
        subprocess.Popen(["explorer.exe", r"shell:AppsFolder\Microsoft.YourPhone_8wekyb3d8bbwe!App"])

    def open_behind(self):
        hwnd = self.find()
        if not hwnd or not self.u.IsIconic(hwnd):
            return
        front = self.u.GetForegroundWindow()
        self.u.ShowWindow(hwnd, 4)  # 활성화하지 않고 펼치기
        self.u.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)  # 맨 뒤로, 크기·위치 유지
        if front and self.u.GetForegroundWindow() != front:
            focus(self.u, front)
        # 방금 켠 앱이면 메시지 목록을 다 불러올 때까지 기다린다
        self.opened, self.settle_until = hwnd, max(time.monotonic() + SETTLE, self.loaded_at)

    def minimize(self):
        """누가 펼쳤든 창을 최소화한다. 프로그램을 시작할 때 한 번 쓴다."""
        hwnd = self.find()
        if hwnd and not self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, 7)  # 활성화하지 않고 최소화
        self.opened = None

    def restore_minimized(self):
        """이 프로그램이 펼친 창만 다시 최소화한다. 사용자가 앞으로 꺼냈으면 그대로 둔다."""
        if self.opened and self.u.GetForegroundWindow() != self.opened:
            self.u.ShowWindow(self.opened, 7)  # 활성화하지 않고 최소화
        self.opened = None

    def settling(self):
        return time.monotonic() < self.settle_until

    def read(self):
        """화면 요소 목록. 창이 없으면 None, 최소화 상태거나 읽지 못하면 빈 목록."""
        hwnd = self.find()
        if not hwnd:
            return None
        if self.u.IsIconic(hwnd):
            return []
        return read_nodes(hwnd)


def read_nodes(hwnd):
    import uiautomation as auto
    nodes = []
    try:
        for c, _ in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=40):
            r = c.BoundingRectangle
            if r.right > r.left and r.bottom > r.top:
                text = HIDDEN.sub("", c.Name or "")
                nodes.append(Node(c.ControlTypeName, text, r.left, r.top, r.bottom - r.top))
    except Exception:  # 읽는 도중 화면이 바뀐 경우: 다음 번에 다시 읽는다
        return []
    return nodes


def save_diagnosis(nodes, cfg):
    """화면 구조만 저장한다. 인증 문자 외의 글자는 빼고 숫자는 가린다."""
    sender = sender_pattern(cfg["sender"])
    lines = []
    for n in nodes:
        text = "발신자 " if sender.search(n.text) else ""
        if cfg["keyword"] in n.text and CODE.search(n.text):
            text += "인증문자 "
        lines.append(f"{n.kind} x={n.x} y={n.y} h={n.h} len={len(n.text)} {text}")
    (HERE / "diagnosis.txt").write_text("\n".join(lines), encoding="utf-8")


def test(cfg, phone):
    print("확인 중입니다. 최소화돼 있으면 잠시 뒤쪽에 펼칩니다. (Ctrl+C: 종료)\n")
    shown, saved, last = None, False, None
    while True:
        phone.open_behind()
        nodes = phone.read()
        found = candidates(nodes, cfg) if nodes else []
        code = found[0][0] if found else None
        if not code and nodes is not None and phone.settling():
            time.sleep(0.5)
            continue
        if nodes is None:
            state = "'휴대폰과 연결' 창을 찾지 못했습니다. 앱을 열어 주세요."
        elif code:
            state = f"성공: 최신 인증번호를 읽었습니다. (끝 두 자리 {code[-2:]})"
        else:
            state = f"창은 찾았지만 인증번호를 못 찾았습니다. (화면 요소 {len(nodes)}개)"
            if nodes and not saved:
                save_diagnosis(nodes, cfg)
                saved = True
        if (state, code) != (shown, last):
            shown, last = state, code
            print(f"[{time.strftime('%H:%M:%S')}] {state}", flush=True)
        time.sleep(1)


def already_running():
    """두 개가 함께 켜져 번호가 두 번 입력되는 것을 막는다. 핸들은 프로그램이 끝날 때 닫힌다."""
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes, k.CreateMutexW.restype = [W.LPVOID, W.BOOL, W.LPCWSTR], W.HANDLE
    k.CreateMutexW(None, False, "onekit-otp-running")
    return C.get_last_error() == 183


class LoginSignal:
    """이미 켜져 있는 프로그램에 새 로그인이 시작됐다고 알린다."""

    def __init__(self):
        self.k = C.WinDLL("kernel32")
        self.k.CreateEventW.argtypes = [W.LPVOID, W.BOOL, W.BOOL, W.LPCWSTR]
        self.k.CreateEventW.restype = W.HANDLE
        self.k.SetEvent.argtypes = [W.HANDLE]
        self.k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        self.event = self.k.CreateEventW(None, False, False, "onekit-otp-login")

    def send(self):
        self.k.SetEvent(self.event)

    def received(self):
        return self.k.WaitForSingleObject(self.event, 0) == 0


def set_autostart(on):
    """onekit에서 "본인명의 휴대전화"를 누를 때 확장 프로그램이 이 프로그램을 켤 수 있게 등록하거나 해제한다."""
    # 예전 방식(노트북을 켤 때 시작)의 바로 가기는 항상 지운다
    link = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/onekit-otp.lnk"
    link.unlink(missing_ok=True)
    manifest = HERE.resolve() / "native_host.json"
    if on:
        manifest.write_text(json.dumps({
            "name": HOST, "description": "onekit-otp", "type": "stdio",
            "path": str(HERE.resolve() / "native_host.bat"),
            "allowed_origins": [f"chrome-extension://{EXTENSION_ID}/"],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    for browser in BROWSERS:
        key = rf"Software\{browser}\NativeMessagingHosts\{HOST}"
        if on:
            winreg.SetValue(winreg.HKEY_CURRENT_USER, key, winreg.REG_SZ, str(manifest))
        else:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except FileNotFoundError:
                pass
    if on:
        print('onekit에서 "본인명의 휴대전화"를 누르면 자동으로 실행됩니다. 노트북을 켤 때는 실행되지 않습니다.')
    else:
        manifest.unlink(missing_ok=True)
        print("자동 실행을 껐습니다. 필요할 때 run.bat을 직접 켜세요.")


def native_host():
    """확장 프로그램의 요청을 받아 프로그램을 따로 켜고 바로 끝난다."""
    size = int.from_bytes(sys.stdin.buffer.read(4), sys.byteorder)
    msg = json.loads(sys.stdin.buffer.read(size)) if size else {}
    if msg.get("cmd") != "start":
        return
    info = subprocess.STARTUPINFO()
    info.dwFlags, info.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 7  # PASS 창을 가리지 않게 최소화로
    command = [sys.executable, str(HERE / "onekit_otp.py"), "--once"]
    if msg.get("login"):
        command.append("--login")
    elif isinstance(msg.get("since"), (int, float)):
        command.append(f"--since={int(msg['since'] / 1000)}")
    flags = subprocess.CREATE_NEW_CONSOLE
    try:  # 브라우저가 이 연결을 닫아도 계속 실행되게 한다
        subprocess.Popen(command, cwd=HERE, startupinfo=info, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    except PermissionError:
        subprocess.Popen(command, cwd=HERE, startupinfo=info, creationflags=flags)
    reply = b'{"ok":true}'
    sys.stdout.buffer.write(len(reply).to_bytes(4, sys.byteorder) + reply)
    sys.stdout.buffer.flush()


def run(cfg, phone, once=False, login=None, new_login=False):
    """once: 확장 프로그램이 켠 경우. PASS 창을 WATCH초 동안 쓰지 않으면 스스로 끝난다.

    login: 로그인을 시작한 시각. 이 뒤에 온 번호만 자동으로 입력한다. 없으면 지금으로 본다.
    new_login: 방금 "본인명의 휴대전화"를 눌러 켠 경우. 이미 켜져 있으면 그쪽에 알린다.
    """
    signal = LoginSignal()
    if already_running():
        if new_login:
            signal.send()
        print("이미 실행 중입니다. 이 창은 닫아도 됩니다.")
        return
    if not login or not 0 <= time.time() - login <= WATCH:
        login = time.time()
    receiver = open_receiver()  # 아이폰 단축어를 설정했을 때만 있다
    phone_on = not receiver     # '휴대폰과 연결'에서 읽는 중인지
    if phone_on:
        phone.launch()
    u, notes, tracker, status = phone.u, Notifications(cfg), Tracker(), None
    signal.received()  # 켜지기 전에 남은 신호는 버린다
    notes.start()

    def begin():
        """로그인 전에 이미 와 있던 번호를 읽어 옛날 번호로 기억한다."""
        old, nodes, found = set(), None, []
        if receiver:
            old.update(receiver.drain())
            receiver.keep_open(WATCH)
        else:
            phone.open_behind()
        while not receiver:
            nodes = phone.read()
            # 로그인과 같은 분에 온 번호는 앞뒤를 알 수 없으므로 옛날 번호로 본다
            found = candidates(nodes, cfg, fresh_limit(login) - 1) if nodes else []
            old.update(c for c, fresh in found if not fresh)
            if not phone.settling():
                break
            time.sleep(0.5)
        while not notes.found.empty():
            old.add(notes.found.get())
        tracker.start(old)
        phone.minimize()
        return nodes, found

    nodes, found = begin()

    def report(nodes, found):
        nonlocal status
        if nodes is None:
            new = "'휴대폰과 연결' 창이 없습니다. 앱을 열어 주세요. (최소화는 괜찮습니다)"
        elif found:
            new = f"화면에서 읽은 {cfg['sender']} 번호: " + ", ".join(f"****{c[-2:]}" for c, _ in found)
        else:
            new = f"화면에서 {cfg['sender']} 문자를 못 찾았습니다. (요소 {len(nodes)}개, diagnosis.txt 저장)"
            save_diagnosis(nodes, cfg)
        if new != status:
            status = new
            print(f"[{time.strftime('%H:%M:%S')}] {new}", flush=True)

    if phone_on:
        report(nodes, found)
    else:
        print("아이폰 단축어가 보내는 번호를 기다립니다.", flush=True)
    print("실행 중입니다. 이 창을 켜 두세요. (F8: 최신 번호 입력, Ctrl+C: 종료)", flush=True)
    u.GetAsyncKeyState(VK_F8)
    shown, session, watch_until, next_read = None, None, 0, 0
    waiting = None  # 단축어 번호를 기다리기 시작한 시각
    last_used = time.monotonic()
    while True:
        time.sleep(0.05)
        if signal.received():
            print("새 로그인을 시작했습니다. 지금부터 온 번호만 입력합니다.", flush=True)
            login, last_used = time.time(), time.monotonic()
            begin()
            shown, session, watch_until, next_read = None, None, 0, 0
            waiting, phone_on = None, not receiver
        title = front_title(u)
        ok, now = allowed(title, cfg["watch_titles"]), time.monotonic()
        if ok:
            last_used = now
            if receiver:
                receiver.keep_open(WATCH)
        elif once and now - last_used > WATCH:
            return
        if ok and title != session:  # 인증 창이 새로 앞에 왔을 때 감시 시작
            watch_until, next_read = now + WATCH, 0
            if allowed(title, cfg["input_titles"]):
                waiting = waiting or now
                print("인증번호 입력 화면을 확인했습니다. 문자를 기다립니다.", flush=True)
        if ok or now >= watch_until:
            session = title if ok else None
        manual = ok and bool(u.GetAsyncKeyState(VK_F8) & 0x8001)
        if manual:
            watch_until = max(watch_until, now + 10)
        alerts = []
        while not notes.found.empty():
            alerts.append((notes.found.get(), True))
        if receiver:
            alerts += [(code, True) for code in receiver.drain()]
        if not manual and not alerts and now < next_read:
            continue
        late = waiting and now < watch_until and now - waiting > SHORTCUT_WAIT
        if not phone_on and not alerts and (late or manual and not tracker.newest):
            print("단축어로 온 번호가 없어 '휴대폰과 연결'에서 읽습니다.", flush=True)
            phone.launch()
            phone_on = True
        if phone_on and now < watch_until:
            phone.open_behind()
        elif phone.opened:
            phone.restore_minimized()
        if manual:  # 방금 펼쳤다면 화면이 최신이 될 때까지 기다린다
            while phone.settling():
                time.sleep(0.1)
        nodes = phone.read() if phone_on else None
        next_read = time.monotonic() + 1
        found = candidates(nodes, cfg, fresh_limit(login)) if nodes else []
        if phone_on and now < watch_until and not phone.settling():
            report(nodes, found)
        pending = tracker.update(alerts + found, time.monotonic())
        code = (pending or tracker.newest or (found[0][0] if found else None)) if manual else pending
        title = front_title(u)  # 입력 직전에 창을 확인
        if code and allowed(title, cfg["input_titles"]):
            type_code(u, code)
            tracker.pending, shown, watch_until, session, waiting = None, None, 0, title, None
            phone.restore_minimized()
            print("인증번호를 입력했습니다.", flush=True)
        elif code and title != shown:
            shown = title
            print(f"새 번호 도착. 지금 창은 입력 대상이 아닙니다: '{title}'", flush=True)
        elif manual:
            print("화면에서 인증번호를 찾지 못했습니다.", flush=True)
        while manual and u.GetAsyncKeyState(VK_F8) & 0x8001:  # 손을 뗄 때까지 대기
            time.sleep(0.05)


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("Windows에서 실행해 주세요.")
    if "--autostart-on" in sys.argv or "--autostart-off" in sys.argv:
        set_autostart("--autostart-on" in sys.argv)
        sys.exit()
    if "--native" in sys.argv:
        native_host()
        sys.exit()
    config = json.loads((HERE / "config.json").read_text(encoding="utf-8-sig"))
    window = PhoneWindow(load_user32(), config["app_titles"])
    try:
        if "--test" in sys.argv:
            test(config, window)
        else:
            since = next((int(a[8:]) for a in sys.argv if re.fullmatch(r"--since=\d+", a)), None)
            run(config, window, "--once" in sys.argv, since, "--login" in sys.argv)
    except KeyboardInterrupt:
        pass
    finally:
        window.restore_minimized()
