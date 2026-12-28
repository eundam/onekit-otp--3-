// 학교 사이트에서 마지막으로 누른 시각만 기록한다. 직후 열린 PASS 창에서 자동 시작하는 데 쓴다.
addEventListener("pointerdown", (e) => {
  if (e.isTrusted) chrome.storage.local.set({ schoolClick: Date.now() });
}, true);
