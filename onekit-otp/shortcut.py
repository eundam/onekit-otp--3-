"""아이폰 단축어가 보낸 인증번호를 같은 와이파이에서 직접 받는다.

직접 실행하면 단축어에 넣을 값을 보여 주고 연결을 시험한다.
비밀 키가 맞고 로그인 중일 때만 받으며, 번호를 저장하거나 외부로 보내지 않는다.
"""
import hmac
import json
import queue
import re
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8765
SETTINGS = Path(__file__).parent / "shortcut.json"  # 비밀 키와 주소. GitHub에 올리지 않는다.
LOG = Path(__file__).parent / "shortcut.log"        # 도착 시각과 결과만. 번호와 비밀 키는 적지 않는다
NAMED = re.compile(r"인증번호\D{0,10}(\d{6})(?!\d)")
CODE = re.compile(r"(?<!\d)\d{6}(?!\d)")
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # 헷갈리는 글자(i, l, o, 0, 1)는 뺀다


def local_ip():
    """인터넷으로 나갈 때 쓰는 네트워크의 내 주소. 실제로 보내는 데이터는 없다."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


def load():
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) and saved.get("key") else {}
    except (OSError, ValueError):
        return {}


def find_codes(text):
    """문자 전체가 와도 인증번호만 찾는다. 6자리가 여러 개면 "인증번호" 바로 뒤의 것을 고른다."""
    codes = set(CODE.findall(text))
    named = set(NAMED.findall(text))
    return named if len(codes) > 1 and len(named) == 1 else codes


class Receiver(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # Windows에서 같은 포트를 두 번 여는 것을 막는다

    def __init__(self, ip, key, port=PORT, on_hello=None):
        super().__init__((ip, port), Handler)
        self.key, self.on_hello = key, on_hello
        self.found, self.until, self.lines = queue.Queue(), 0, 0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def keep_open(self, seconds):
        """지금부터 이 시간(초) 동안만 번호를 받는다."""
        self.until = time.monotonic() + seconds

    def drain(self):
        codes = []
        while not self.found.empty():
            codes.append(self.found.get())
        return codes

    def note(self, text):
        """왜 번호가 안 들어왔는지 나중에 볼 수 있게 남긴다."""
        line = f"[{time.strftime('%m-%d %H:%M:%S')}] {text}"
        print(line, flush=True)
        self.lines += 1
        if self.lines <= 200:
            with LOG.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def handle_error(self, request, client_address):
        pass  # 상대가 연결을 끊은 경우


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def reply(self, status, text=""):
        data = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refuse(self, status, why):
        if self.server.on_hello:  # 설정 시험 중에만 이유를 알려 준다
            print(f"[{time.strftime('%H:%M:%S')}] 아이폰 연결은 됐지만 실패: {why}", flush=True)
            return self.reply(status, why)
        self.server.note("단축어 요청 거절: " + why)
        self.reply(status)

    def do_GET(self):
        """Safari로 열었거나 단축어의 방법이 GET인 경우: 무엇을 고칠지 알려 준다."""
        if self.server.on_hello and self.path == "/otp":
            print("아이폰 연결은 됐지만 GET으로 왔습니다. Safari가 아니라 단축어에서 실행하고, "
                  "'URL 콘텐츠 가져오기'의 방법을 POST로 바꾸세요.", flush=True)
        self.reply(405, "노트북 연결은 정상입니다. 이 주소는 Safari가 아니라 단축어에 넣어야 합니다. "
                        "단축어에서 실행했는데 이 글이 보이면 '방법'을 POST로 바꾸세요.")

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = 0
        if self.path != "/otp":
            return self.refuse(400, "URL 끝이 /otp가 아닙니다. 노트북에 나온 URL을 그대로 넣으세요.")
        if not 0 < size <= 2000:
            return self.refuse(400, "보낸 내용이 비었거나 너무 깁니다. 본문을 JSON으로 고르고 key와 code를 넣으세요.")
        try:
            # 아이폰이 첫 글자를 대문자로 바꾸는 경우가 있어 대소문자는 구분하지 않는다
            msg = {k.strip().lower(): v for k, v in json.loads(self.rfile.read(size)).items()}
        except (ValueError, AttributeError):
            return self.refuse(400, "JSON 형식이 아닙니다. 본문을 '양식'이나 '파일'이 아니라 JSON으로 고르세요.")
        if "key" not in msg:
            return self.refuse(403, "key 필드가 없습니다. 왼쪽 칸에 key, 오른쪽 칸에 비밀 키를 넣으세요.")
        key, codes = str(msg["key"]).strip().lower(), find_codes(str(msg.get("code", "")))
        if not hmac.compare_digest(key.encode(errors="replace"), self.server.key.encode()):
            return self.refuse(403, f"비밀 키가 다릅니다. ({len(key)}글자가 왔고, 맞는 키는 {len(self.server.key)}글자입니다)")
        if self.server.on_hello:  # 설정 시험 중
            self.server.on_hello(self.client_address[0], codes)
        elif time.monotonic() > self.server.until:
            return self.refuse(403, "로그인 중이 아닙니다.")
        elif len(codes) != 1:
            size = len(str(msg.get("code", "")).strip())
            return self.refuse(400, f"code에서 6자리 번호를 찾지 못했습니다. (내용 {size}글자, 6자리 숫자 {len(codes)}개)")
        else:
            self.server.note("단축어에서 번호를 받았습니다.")
            self.server.found.put(codes.pop())
        self.reply(200)

    def log_message(self, *args):
        pass


def open_receiver():
    """단축어 설정을 마쳤고 주소가 그대로일 때만 연다. 아니면 None."""
    saved = load()
    if not saved.get("ip"):
        return None
    try:
        ip = local_ip()
        if ip != saved["ip"]:
            print(f"노트북 주소가 {ip}로 바뀌어 '휴대폰과 연결'로 읽습니다. "
                  "학교 와이파이라면 shortcut-setup.bat을 실행해 단축어 주소를 고치세요.", flush=True)
            return None
        LOG.unlink(missing_ok=True)
        receiver = Receiver(ip, saved["key"])
        receiver.note("단축어 번호를 기다립니다.")
        return receiver
    except OSError as e:
        print(f"단축어 번호를 받을 수 없어 '휴대폰과 연결'로 읽습니다. ({e})", flush=True)
        return None


def setup():
    sys.stdout.reconfigure(errors="replace")
    saved = load()
    if not saved:
        saved = {"key": "".join(secrets.choice(LETTERS) for _ in range(12))}
        SETTINGS.write_text(json.dumps(saved), encoding="utf-8")
    try:
        ip = local_ip()
    except OSError:
        sys.exit("네트워크에 연결돼 있지 않습니다. 학교 와이파이를 연결한 뒤 다시 실행하세요.")
    done = threading.Event()

    def hello(client, codes):
        if client == ip:
            print("이 노트북에서 보낸 것이라 시험 결과가 아닙니다.", flush=True)
            return
        # 아이폰에서 실제로 도착한 주소만 저장한다. 저장해야 본 프로그램이 단축어를 쓴다.
        SETTINGS.write_text(json.dumps({**saved, "ip": ip}), encoding="utf-8")
        got = f"번호도 도착했습니다. (끝 두 자리 {min(codes)[-2:]})" if len(codes) == 1 else \
            "번호는 비어 있습니다. ▶로 직접 실행했다면 정상입니다."
        print(f"[{time.strftime('%H:%M:%S')}] 성공: 주소와 비밀 키가 맞습니다. {got}", flush=True)
        done.set()

    try:
        server = Receiver(ip, saved["key"], on_hello=hello)
    except OSError as e:
        sys.exit(f"시작하지 못했습니다. 켜져 있는 인증번호 프로그램이나 시험 창을 닫고 다시 실행하세요.\n({e})")
    print(f"""
=== 아이폰 단축어 설정 (학교 와이파이에서 실행) ===

URL        http://{ip}:{PORT}/otp
비밀 키    {saved['key']}

"URL 콘텐츠 가져오기" 동작에 URL을 넣고, 방법은 POST, 본문은 JSON으로 고릅니다.
JSON에는 텍스트 필드 두 개를 넣습니다.
  key  : 위의 비밀 키
  code : 메시지에서 찾은 일치 항목

다 만들었으면 아이폰에서 단축어의 ▶를 눌러 보세요. 여기에 결과가 나옵니다.
비밀 키는 다른 사람에게 보여 주지 마세요. 15분 뒤 자동으로 끝납니다. (Ctrl+C: 종료)
""", flush=True)
    try:
        end = time.monotonic() + 900
        while time.monotonic() < end:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    server.shutdown()
    print("설정을 마쳤습니다. 다음 로그인부터 단축어로 번호를 받습니다." if done.is_set()
          else "아이폰에서 도착한 것이 없습니다. 지금은 기존 방식이 그대로 쓰입니다.")


if __name__ == "__main__":
    setup()
