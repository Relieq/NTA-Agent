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
 if(e.kind==="route"){ const d=e.detail||{}, xy=(p)=>"("+(p||[]).join(",")+")";
  return `${(d.armies||[]).join(", ")} ${d.attack?"đi đánh":"đi tới"} ${xy(d.dest_xy)} theo tuyến nhanh: dừng ở `
   +(d.stops_xy||[]).map(xy).join(" → "); }
 if(e.kind==="route_dropped"){ const d=e.detail||{}, why={army_gone:"đội không còn",too_old:"quá lâu",moved_elsewhere:"đội đã được điều đi nơi khác"}[d.why]||d.why;
  return `bỏ tuyến tới (${(d.dest_xy||[]).join(",")}): ${why}`; }
 if(e.kind==="route_leg_failed"){ const d=e.detail||{};
  return `chặng tới (${(d.to_xy||[]).join(",")}) bị từ chối (mã ${d.ecode||"?"})`+(d.first?" — đi thẳng tới đích":" — bỏ tuyến, các luật sẽ tính lại"); }
 if(e.kind==="route_dropped" && (e.detail||{}).why==="already_ours") return `bỏ tuyến tới (${(e.detail.dest_xy||[]).join(",")}): ô đã thành của ta`;
 if(e.kind==="group_strike"){ const d=e.detail||{};
  return `hội quân: ô (${(d.xy||[]).join(",")}) cấp ${d.lv} chỉ cả nhóm mới đánh sạch — gom ${(d.armies||[]).join(", ")} lại đánh chung`; }
 if(e.kind==="level_trip"){ const d=e.detail||{};
   return `nâng cấp: ${d.army} về thành nâng ${d.pawns} lính (~${d.stay_min} phút, đường về ~${d.march_min} phút); các đội khác đánh tiếp`; }
 if(e.kind==="level_trip_wait"){ const d=e.detail||{};
   if(d.ecode) return `nâng cấp: chuyến về nâng bị từ chối (ecode ${d.ecode})`;
   return `nâng cấp: ${d.army} ở thành chờ ${(d.short||[]).map(k=>`${k} (cần ${(d.need||{})[k]}, có ${(d.have||{})[k]})`).join(", ")}`; }
 if(e.kind==="level_trip_done"){ const d=e.detail||{};
   return `nâng cấp: ${d.army} xong chuyến (${d.leveled} lính, ${d.why}); quay lại nhóm`; }
 if(e.kind==="group_strike_done") return `hội quân: ô (${((e.detail||{}).xy||[]).join(",")}) xong`;
 if(e.kind==="group_strike_drop") return `hội quân: thôi ô (${((e.detail||{}).xy||[]).join(",")}) — ${(e.detail||{}).why||""}`;
 if(e.kind==="group_strike_attack"){ const d=e.detail||{};
  return `hội quân: cả nhóm đánh ô (${(d.target%600)},${Math.floor(d.target/600)}) — ${(d.order||[]).join(" → ")}, tổn thất dự tính ${d.loss_percent}%`; }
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
