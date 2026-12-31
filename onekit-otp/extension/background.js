// onekit에서 "본인명의 휴대전화"를 누르면 PC 프로그램(onekit_otp.py)을 켠다. PASS 인증번호 화면에서도 한 번 더 확인한다.
// 이미 켜져 있으면 새로 켜진 쪽이 바로 끝난다.
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg?.type !== "start-otp") return;
  chrome.runtime.sendNativeMessage("com.onekit.otp", { cmd: "start", login: !!msg.login, since: msg.since ?? null })
    .then((r) => reply(!!r?.ok), () => reply(false));
  return true;  // 응답을 나중에 보낸다
});

// 확장을 설치하거나 새로고침한 뒤, 이미 열려 있던 onekit 탭에서도 F5 없이 동작하게 한다.
chrome.runtime.onInstalled.addListener(async () => {
  for (const tab of await chrome.tabs.query({ url: ["https://kumoh.ac.kr/*", "https://*.kumoh.ac.kr/*"] })) {
    chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ["onekit.js"] }).catch(() => {});
  }
});
