// Orders of the mailbox and the market: post, then wait for the agent's own answer.
import { postJSON } from "./api.js";
import { live, refresh } from "./live.js";
const { ref, watch, onUnmounted } = window.Vue;
export const ITEM = { 1: "lương", 2: "gỗ", 3: "đá", 7: "sách kinh nghiệm", 9: "sắt", 13: "quyển trục", 14: "máy cố định" };
const FIELD = { 1: "cereal", 2: "timber", 3: "stone", 7: "exp_book", 9: "iron", 13: "up_scroll", 14: "fixator" };
export const stock = (t) => Number(((live.state || {}).resources || {})[FIELD[t]] || 0);
// what storage would not hold of `count` more of `t` (books, iron, ... have no cap)
export function spill(t, count) { const s = live.state || {}, cap = t === 1 ? s.granary_cap : t === 2 || t === 3 ? s.warehouse_cap : 0;
 return cap ? Math.min(count, Math.max(0, stock(t) + count - cap)) : 0; }
export function useErrand(what) {
 const busy = ref(""), said = ref(""), bad = ref(false); let wait = null, timer = 0;
 const tell = (text, isBad) => { said.value = text; bad.value = isBad; };
 const settle = (r) => { clearTimeout(timer); const w = wait; wait = null; busy.value = ""; w(r); };
 const stop = watch(() => live[what], (v) => { const r = wait && ((v || {}).results || []).find((x) => x.id === wait.id); if (r) settle(r); });
 onUnmounted(() => { stop(); clearTimeout(timer); });
 // -> the agent's answer {ok, error, ...}; `ok` = the sentence shown when it worked
 async function order(action, body, ok) {
  if (busy.value) return { ok: false }; busy.value = action; tell("", false);
  const sent = await postJSON("/api/" + what + "/" + action, body || {});
  let r = sent;
  if (sent && sent.ok) r = await new Promise((done) => { wait = done; wait.id = sent.id;
   timer = setTimeout(() => settle({ ok: false, error: "agent chưa trả lời, xem lại sau ít phút trước khi thử lại" }), 130000); refresh[what](); });
  else busy.value = "";
  if (!(r && r.ok)) tell("Không làm được: " + ((r && r.error) || "không gửi được lệnh"), true); else if (ok) tell(ok, false);
  refresh[what](); return r || { ok: false };
 }
 return { busy, said, bad, order };
}
