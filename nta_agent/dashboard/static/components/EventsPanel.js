import { getJSON, usePolling, hms } from "../api.js";
const { ref } = window.Vue;
function fmt(d){ return d==null? "" : (typeof d==="object" ? (d.reason||d.rationale||JSON.stringify(d)) : String(d)); }
// end-of-run error roll-up: one readable line (counts per ecode/kind), not the raw JSON + tracebacks
function errSummary(d){
 if(!d || !d.total) return "tổng kết phiên chạy · không có lỗi";
 const top=(o)=>Object.entries(o||{}).sort((a,b)=>b[1]-a[1]).slice(0,4)
  .map(([k,n])=>`${k.replace(/:$/,"")} ×${n}`).join(", ");
 return `tổng kết phiên chạy · ${d.total} lỗi`+(top(d.by_ecode)?` — mã lỗi: ${top(d.by_ecode)}`:"")
  +` — loại: ${top(d.by_kind)} (chi tiết + traceback: sổ lỗi errors.jsonl)`;
}
function gameUpdate(e){
 const d=e.detail||{};
 if(e.kind==="game_updated") return `đã cập nhật dữ liệu game lên ${d.scripts_version||"bản mới"} — agent khởi động lại trên dữ liệu mới`;
 return d.ok ? `cập nhật dữ liệu game: ${d.detail||"xong"}` : `chưa cập nhật được dữ liệu game: ${d.detail||"lỗi"}`;
}
function line(e){
 if(e.kind==="error_summary") return errSummary(e.detail);
 if(e.kind==="game_update" || e.kind==="game_updated") return gameUpdate(e);
 if(e.kind==="occupy_refused"){ const d=e.detail||{}, why={"500081":"quá số đội ô nhận được","500080":"có đội đang ở Thao Trường"}[d.ecode]||("mã "+d.ecode);
  return `máy chủ từ chối chiếm ô (${(d.target_xy||[]).join(",")}): ${why} — ${(d.armies||[]).length} đội`; }
 if(e.kind==="login_security_required") return "máy chủ từ chối đăng nhập: xác minh đăng nhập thất bại (500114)";
 return e.kind==="tick"
  ? ("tick "+e.i+" · "+((e.fired||[]).join(", ")||"—"))
  : (e.kind+(e.detail?(" · "+fmt(e.detail)):""));
}
export default {
 setup(){ const evs=ref([]);
  usePolling(async ()=>{ evs.value=((await getJSON("/api/events?n=50"))||[]).slice().reverse(); },2000);
  return { evs, hms, line }; },
 template:`<div class="card full"><h2>Sự kiện gần đây</h2>
  <ul class="feed"><li v-for="(e,i) in evs" :key="i"><span class="muted">{{ hms(e.ts) }}</span> {{ line(e) }}</li>
   <li v-if="!evs.length" class="muted">—</li></ul></div>`
};
