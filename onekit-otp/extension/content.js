// PASS(nice.checkplus.co.kr) 문자 인증 화면의 반복 입력을 대신한다.
// 보안문자는 읽거나 풀지 않고, 사용자가 직접 입력할 때까지 기다린다.
(async () => {
  const cfg = await chrome.storage.local.get(["carrier", "name", "birth", "gender", "phone", "schoolClick"]);
  const ready = cfg.carrier && cfg.name && cfg.birth && cfg.gender && cfg.phone;
  const squash = (s) => (s || "").replace(/\s+/g, "");
  const visible = (e) => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
  };

  const done = new Set();  // 이 화면에서 이미 한 동작
  let launched = true;  // PC 프로그램을 켜는 데 성공했는지

  // 안내 막대
  const bar = document.createElement("div");
  bar.id = "onekit-helper";
  bar.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:2147483647;background:#111;color:#fff;font:14px sans-serif;padding:10px;text-align:center";
  const say = (t) => { if (bar.textContent !== t) bar.textContent = t; };
  document.body.append(bar);
  if (!ready) return say("확장 프로그램 아이콘을 눌러 내 정보를 먼저 저장하세요.");

  // 학교 사이트를 누른 지 1분 안에 열린 창이면 바로, 그 외에는 버튼을 눌러야 시작
  const KEY = "onekit-helper-on";
  if (Date.now() - (cfg.schoolClick || 0) < 60000) sessionStorage.setItem(KEY, "1");
  if (!sessionStorage.getItem(KEY)) {
    const b = document.createElement("button");
    b.textContent = "자동 입력 시작 (필수 동의 포함)";
    b.onclick = () => { sessionStorage.setItem(KEY, "1"); start(); };
    bar.append(b);
    return;
  }
  start();

  function pageText() {
    return squash(document.body.innerText.replace(bar.innerText, ""));
  }

  // 글자가 정확히 일치하는 가장 안쪽 요소를 누른다
  function find(text, selector = "a,button,label,li,div,span,p,strong,input[type=button],input[type=submit]") {
    const hits = [...document.querySelectorAll(selector)].filter((e) =>
      !bar.contains(e) && visible(e) && squash(e.innerText || e.value) === squash(text));
    return hits.find((e) => /^(A|BUTTON|INPUT|LABEL)$/.test(e.tagName)) || hits.at(-1);
  }
  function clickOnce(key, e) {
    if (!e || done.has(key)) return false;
    done.add(key);
    e.click();
    return true;
  }
  function confirmButton() { return find("확인", "a,button,input[type=button],input[type=submit]"); }

  function kind(input) {
    const label = input.labels?.[0]?.innerText || "";
    const s = [input.id, input.name, input.placeholder, input.title, input.ariaLabel, label].join(" ").toLowerCase();
    if (/보안문자|captcha|secur/.test(s)) return "captcha";
    if (/인증번호|otp|auth|cert/.test(s)) return "code";
    if (input.maxLength === 1 || /성별|gender|뒷자리|뒤.?자리/.test(s)) return "gender";
    if (/생년월일|birth|주민|jumin|mynum/.test(s)) return "birth";
    if (/휴대폰|휴대전화|전화|mobile|phone/.test(s)) return "phone";
    if (/이름|성명|name/.test(s)) return "name";
    return null;
  }
  function setValue(input, value) {
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, value);
    for (const type of ["input", "keyup", "change"]) input.dispatchEvent(new Event(type, { bubbles: true }));
  }

  function step() {
    const text = pageText();
    const inputs = [...document.querySelectorAll("input")].filter((e) =>
      visible(e) && !e.disabled && !e.readOnly && /^(text|tel|number|password)$/.test(e.type));

    // 문자로 받은 인증번호: PC 프로그램이 입력하면 확인을 누른다
    if (/인증번호6자리를?입력/.test(text)) {
      document.title = "PASS 본인확인 - 인증번호 입력 대기";
      if (!done.has("launch")) {
        done.add("launch");
        chrome.runtime.sendMessage({ type: "start-otp", since: cfg.schoolClick }).then((ok) => { launched = ok; }, () => { launched = false; });
      }
      const code = inputs.find((e) => kind(e) === "code") || inputs[0];
      if (!code) return;
      if (/^\d{6}$/.test(code.value)) return void clickOnce("code" + code.value, confirmButton());
      if (document.activeElement !== code) code.focus();
      return say(launched
        ? "문자를 기다리는 중입니다. (직접 입력해도 됩니다)"
        : "프로그램을 자동으로 켜지 못했습니다. run.bat을 켜거나 직접 입력하세요. (autostart-on.bat을 한 번 실행하면 자동으로 켜집니다)");
    }
    document.title = "PASS 본인확인";

    if (text.includes("통신사를선택")) return void clickOnce("carrier", find(cfg.carrier));

    if (text.includes("인증방법을선택")) {
      const sms = [...document.querySelectorAll("a,button,label,li")].filter((e) =>
        visible(e) && squash(e.innerText).startsWith("문자(SMS)인증")).at(-1) || find("문자(SMS) 인증");
      if (clickOnce("sms", sms)) return;
      const agree = [...document.querySelectorAll("label,a,button,span,p,div")].filter((e) =>
        visible(e) && /^본인확인이용동의(\(필수\))?$/.test(squash(e.innerText)));
      const target = agree.find((e) => e.tagName === "LABEL") || agree.at(-1);
      const box = target?.control || target?.closest("li,div")?.querySelector("input[type=checkbox]");
      if (!box?.checked && clickOnce("agree", target)) return;
      const next = [...document.querySelectorAll("a,button")].find((e) =>
        visible(e) && /^(다음|확인|문자(\(SMS\))?(로)?인증하기|인증하기)$/.test(squash(e.innerText)));
      return void clickOnce("method-next", next);
    }

    // 이름, 생년월일, 전화번호, 보안문자
    const kinds = inputs.map(kind);
    if (inputs.length === 1 && !kinds[0]) {  // 칸에 단서가 없으면 화면 제목으로 판단
      kinds[0] = /이름을입력/.test(text) ? "name" : /(휴대폰|휴대전화|전화)번호를입력/.test(text) ? "phone" : null;
    }
    let filled = false;
    inputs.forEach((e, i) => {
      if (["name", "birth", "gender", "phone"].includes(kinds[i]) && !e.value && !done.has("fill" + kinds[i])) {
        done.add("fill" + kinds[i]);
        setValue(e, cfg[kinds[i]]);
        filled = true;
      }
    });
    if (filled) return;
    const captcha = inputs[kinds.indexOf("captcha")];
    if (captcha) {
      if (/^\d{6}$/.test(captcha.value)) return void clickOnce("captcha" + captcha.value, confirmButton());
      if (!done.has("captcha-focus")) { done.add("captcha-focus"); captcha.focus(); }
      return say("보안문자 6자리를 직접 입력하세요. 나머지는 자동으로 진행됩니다.");
    }
    if (inputs.length && inputs.every((e, i) => kinds[i] && e.value)) {
      clickOnce("next" + kinds.join(), confirmButton());
    } else if (inputs.length) {
      say("이 화면은 자동으로 채우지 못했습니다. 직접 입력해 주세요.");
    }
  }

  function start() {
    say("자동 입력 중입니다.");
    setInterval(() => { try { step(); } catch (e) { say("자동 입력 오류: " + e.message); } }, 400);
  }
})();
