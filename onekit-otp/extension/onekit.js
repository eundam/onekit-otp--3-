// 학교 사이트에서 마지막으로 누른 시각만 기록한다. 직후 열린 PASS 창에서 자동 시작하는 데 쓴다.
addEventListener("pointerdown", (e) => {
  if (e.isTrusted) chrome.storage.local.set({ schoolClick: Date.now() });
}, true);

// 2차 인증의 "본인명의 휴대전화"를 누르면 PC 프로그램을 미리 켠다.
addEventListener("click", (e) => {
  if (!e.isTrusted) return;
  let el = e.target;
  for (let i = 0; el && i < 6; i++, el = el.parentElement) {
    if ((el.innerText || el.value || "").replace(/\s+/g, "") === "본인명의휴대전화") {
      chrome.storage.local.set({ passClick: Date.now() });  // PASS 창이 버튼 없이 바로 시작하게 한다
      chrome.runtime.sendMessage({ type: "start-otp", login: true }).catch(() => {});  // 실패하면 PASS 인증번호 화면에서 다시 시도한다
      return;
    }
  }
}, true);
