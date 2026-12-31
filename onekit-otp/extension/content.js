// PASS(nice.checkplus.co.kr) 문자 인증 화면의 반복 입력을 대신한다.
// 보안문자는 읽거나 풀지 않고, 사용자가 직접 입력할 때까지 기다린다.
(async () => {
  const cfg = await chrome.storage.local.get(["carrier", "name", "birth", "gender", "phone", "schoolClick", "passClick"]);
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
  const message = document.createElement("span");
  bar.append(message);
  const say = (t) => { if (message.textContent !== t) message.textContent = t; };
  document.body.append(bar);
  if (!ready) return say("확장 프로그램 아이콘을 눌러 내 정보를 먼저 저장하세요.");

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
  // 눌러도 화면이 그대로면 4초 뒤에 한 번만 더 누른다
  const tries = {};
  function press(key, e) {
    const t = tries[key] ||= { count: 0, at: 0 };
    if (!e || t.count >= 2 || Date.now() - t.at < 4000) return false;
    t.count++;
    t.at = Date.now();
    e.click();
    return true;
  }
  const label = (e) => squash(e.innerText || e.value || e.ariaLabel || e.title || e.querySelector("img")?.alt);
  function button(pattern) {
    const hits = [...document.querySelectorAll("a,button,[role=button],input[type=button],input[type=submit]")].filter((e) =>
      !bar.contains(e) && visible(e) && !e.disabled && e.ariaDisabled !== "true" && pattern.test(label(e)));
    return hits.at(-1);
  }
  function confirmButton() { return button(/^확인$/) || button(/^(다음|계속|다음으로|입력완료)$/); }

  // 인증 방법 중 문자(SMS). "~로 인증하기"는 고르는 항목이 아니라 진행 버튼이라 따로 찾는다
  const SMS = /^(문자(메시지)?(\(SMS\))?|SMS)(로)?(본인)?(인증|확인)?$/i;
  const SMS_GO = /^(문자(메시지)?(\(SMS\))?|SMS)(로)?(본인)?(인증|확인)하기$/i;
  function smsOption() {
    // 실제 PASS 화면: 제목과 설명이 함께 든 카드 버튼(mobileCertMethodCheck). 누르면 바로 다음 화면으로 간다
    const card = [...document.querySelectorAll("button")].find((e) =>
      !bar.contains(e) && visible(e) && /^문자(\(SMS\))?인증(?!하기)/.test(label(e)));
    if (card) return card;
    const hits = [...document.querySelectorAll("a,button,label,[role=tab],[role=radio],[role=button],li,div,span,p,strong")]
      .filter((e) => !bar.contains(e) && visible(e) && SMS.test(label(e)));
    return hits.find((e) => e.matches("a,button,label,[role]")) || hits.at(-1)?.closest("a,button,label,li,[role]") || hits.at(-1);
  }
  function isChosen(e) {
    const radio = e.control || e.querySelector("input[type=radio]");
    if (radio) return radio.checked;
    return [e, e.closest("li")].some((x) => x && (x.ariaSelected === "true" || x.ariaChecked === "true" || x.ariaPressed === "true"
      || /(^|[\s_-])(on|active|selected|checked|current)($|[\s_-])/i.test(x.className)));
  }

  // 같은 화면에서 멈춰 있으면 화면 구조를 복사할 수 있게 한다. 입력한 값은 넣지 않는다.
  let screen = "", since = 0;
  function offerCopy(text) {
    if (text !== screen) { screen = text; since = Date.now(); return; }
    if (Date.now() - since < 6000 || bar.querySelector("button")) return;
    const b = document.createElement("button");
    b.textContent = "화면 구조 복사";
    b.style.marginLeft = "10px";
    b.onclick = () => navigator.clipboard.writeText([...document.querySelectorAll("a,button,label,input,[role]")]
      .filter((e) => !bar.contains(e) && visible(e))
      .map((e) => `${e.tagName} id=${e.id} class=${e.className} type=${e.type || ""} name=${e.name || ""} role=${e.role || ""} hint=${e.placeholder || ""} max=${e.maxLength ?? ""} disabled=${!!e.disabled} text=${e.tagName === "INPUT" ? "" : squash(e.innerText).slice(0, 30)}`)
      .join("\n")).then(() => { b.textContent = "복사했습니다"; });
    bar.append(b);
  }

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
    input.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true }));
    for (const type of ["input", "change"]) input.dispatchEvent(new Event(type, { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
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

    const sms = inputs.length ? null : smsOption(), smsGo = inputs.length ? null : button(SMS_GO);
    if (/인증(방법|방식|수단)을?선택/.test(text) || sms || smsGo) {
      // 문자를 고르지 못한 채 넘어가면 PASS 앱 인증으로 진행되므로 여기서 멈춘다
      if (!sms && !smsGo) return say('"문자(SMS) 인증"을 찾지 못했습니다. 직접 골라 주세요.');
      if (sms && !isChosen(sms) && press("sms", sms)) return;
      if (sms && Date.now() - (tries.sms?.at || 0) < 500) return;  // 화면이 바뀌기를 기다린다
      const agree = [...document.querySelectorAll("label,a,button,span,p,div")].filter((e) =>
        visible(e) && /^(\[?\(?필수\)?\]?)?본인확인(서비스)?이용(약관)?(전체)?동의(\(필수\))?$/.test(squash(e.innerText)));
      const target = agree.find((e) => e.tagName === "LABEL") || agree.at(-1);
      const box = target?.control || target?.closest("li,div")?.querySelector("input[type=checkbox]");
      if (!box?.checked && clickOnce("agree", target)) return;
      return void press("method-next", smsGo || button(/^(다음|확인|인증하기)$/));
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
      const next = confirmButton();
      if (!next) return say("다음 버튼을 찾지 못했습니다. 직접 눌러 주세요.");
      press("next" + kinds.join(), next);
    } else if (inputs.length) {
      say("이 화면은 자동으로 채우지 못했습니다. 직접 입력해 주세요.");
    }
  }

  function start() {
    say("자동 입력 중입니다.");
    setInterval(() => { try { step(); offerCopy(pageText()); } catch (e) { say("자동 입력 오류: " + e.message); } }, 400);
  }

  // "본인명의 휴대전화"를 누른 지 10분 안이면 바로 시작한다.
  // 다른 사이트의 본인확인에는 멋대로 동의하지 않도록, 그 외에는 버튼을 눌러야 시작한다.
  const KEY = "onekit-helper-on";
  const within = (time, ms) => Date.now() - (time || 0) < ms;
  if (within(cfg.passClick, 600000) || within(cfg.schoolClick, 60000)) sessionStorage.setItem(KEY, "1");
  if (!sessionStorage.getItem(KEY)) {
    const b = document.createElement("button");
    b.textContent = "자동 입력 시작 (필수 동의 포함)";
    const begin = () => {
      if (!b.isConnected) return;
      sessionStorage.setItem(KEY, "1");
      b.remove();
      start();
    };
    b.onclick = begin;
    // 누른 기록이 창보다 늦게 저장된 경우
    chrome.storage.onChanged.addListener((c) => { if (within(c.passClick?.newValue, 600000)) begin(); });
    bar.append(b);
    return;
  }
  start();
})();
