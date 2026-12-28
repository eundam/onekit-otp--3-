const ids = ["carrier", "name", "birth", "gender", "phone"];
const el = (id) => document.getElementById(id);
chrome.storage.local.get(ids).then((v) => ids.forEach((id) => { if (v[id]) el(id).value = v[id]; }));
el("save").onclick = async () => {
  const v = Object.fromEntries(ids.map((id) => [id, el(id).value.trim()]));
  const ok = v.name && /^\d{6}$/.test(v.birth) && /^\d$/.test(v.gender) && /^01\d{8,9}$/.test(v.phone);
  if (ok) await chrome.storage.local.set(v);
  el("msg").textContent = ok ? "저장했습니다. 열려 있는 PASS 창은 새로 여세요." : "입력한 값을 확인해 주세요.";
};
