import { getJSON, usePolling } from "../api.js";
import { live, alive, landOf } from "../live.js";
import { num, dur, xy, list, clocks, doing, troops, eventLine, QUIET } from "../words.js";
import DecisionsPanel from "./DecisionsPanel.js";
const { ref, computed } = window.Vue;
const SMALL=[["iron","sắt"],["exp_book","sách kinh nghiệm"],["gold","vàng"],["fixator","máy cố định"],["up_scroll","quyển trục"],["stamina","thể lực"]];
const FREE=[["gold","Vàng miễn phí"],["token","Token chiến"],["newbie","Gói tân thủ"]];
const DAY=[["guide","Nhiệm vụ hướng dẫn"],["today","Nhiệm vụ hôm nay"],["other","Nhiệm vụ khác"]];   // by kind of state.tasks
export default {
 components:{ DecisionsPanel }, emits:["go"],
 setup(){
  const events=ref([]), free=ref({next:{},today:{}}), rejected=ref([]);
  usePolling(async ()=>{ const e=await getJSON("/api/events?n=8&skip="+[...QUIET].join(",")); if(Array.isArray(e)) events.value=e; },4000);
  usePolling(async ()=>{ const f=await getJSON("/api/free-rewards"); if(f) free.value=f;
   const r=await getJSON("/api/build/rejections"); if(Array.isArray(r)) rejected.value=r; },10000);
  const S=computed(()=>live.state||{}), R=computed(()=>S.value.resources||{});
  const stocks=computed(()=>[["cereal","Lương",S.value.granary_cap],["timber","Gỗ",S.value.warehouse_cap],["stone","Đá",S.value.warehouse_cap]].map(([k,name,cap])=>{
   const have=R.value[k]||0, rate=(S.value.production||{})[k]||0, full=cap>0 && have>=cap;
   return { name, have:num(have), cap: cap ? num(cap) : "?", pct:(cap ? Math.min(100,have/cap*100) : 0)+"%", full,
    note: full ? "Đã đầy, sản xuất thêm "+num(rate)+" mỗi giờ sẽ mất" : rate>0 && cap ? "Thêm "+num(rate)+" mỗi giờ, đầy sau "+dur((cap-have)/rate*3600) : "" }; }));
  const fullNames=computed(()=>stocks.value.filter(s=>s.full).map(s=>s.name.toLowerCase()));
  const rally=computed(()=>live.act&&live.act.rally), rallyLv=computed(()=>{ const r=rally.value, l=r&&landOf(r.xy[0],r.xy[1]); return l ? l.lv : 0; });
  const rows=computed(()=>live.armies.map(a=>({ uid:a.uid, name:a.name||a.uid, troops:troops(a), ...doing(a, alive()?live.act:null, live.now, rallyLv.value, S.value.map_width) })));
  const n=(s)=>live.armies.filter(a=>Number(a.state)===s).length;
  const head=computed(()=>{
   const r=rally.value, go=n(1), hit=n(2);
   if(!alive()) return ["Agent đang dừng", "Số liệu dưới đây là của lần chạy trước."];
   if(live.status.engine==="PAUSED") return ["Agent đang tạm dừng", "Agent vẫn đọc dữ liệu nhưng không ra lệnh nào."];
   if(r && r.members.length){ const here=r.members.filter(m=>m.arrived).map(m=>m.name), late=r.members.filter(m=>!m.arrived).map(m=>m.name);
    return [(r.fighting ? r.members.filter(m=>m.fighting).length : r.members.length)+(r.fighting ? " đội đang đánh ô " : " đội đang hội quân đánh ô ")+(rallyLv.value?"cấp "+rallyLv.value+" ":"")+"tại "+xy(r.xy),
     [here.length ? list(here)+(r.fighting ? " đang ở trong trận" : " đã tới") : "", late.length ? list(late)+" chưa tới" : ""].filter(Boolean).join(", ")+"."]; }
   if(hit) return [hit+" đội đang đánh", go ? go+" đội khác đang hành quân." : ""];
   if(go) return [go+" đội đang hành quân", ""];
   return live.armies.length ? ["Các đội đang rảnh", "Agent chọn ô mới sau mỗi lượt quét."] : ["Chưa có dữ liệu đội quân", ""]; });
  const recent=computed(()=>events.value.slice().reverse().map(e=>({t:clocks(e.ts), text:eventLine(e)[1]})));
  const threat=computed(()=>((live.intel||{}).threats||{}).summary||{});
  const defend=computed(()=>!!((live.profile||{}).occupy||{}).defend_border);
  const queue=computed(()=>(S.value.build_queue||[]).map(b=>({ name:((live.profile||{}).names||{})[b.id]||"Công trình "+b.id, lv:b.lv,
   left:b.endAt ? b.endAt/1000-live.now : (b.surplusTime||0)/1000 })));
  const rewards=computed(()=>{ const nx=free.value.next||{}, w=(free.value.today||{}).wheel;
   return [["Vòng quay hôm nay",(w??"?")+" trên 10"],...FREE.map(([k,t])=>[t, !nx[k] ? "chưa rõ" : nx[k]<=live.now ? "tới lượt nhận" : "sau "+dur(nx[k]-live.now)]),
    ...DAY.flatMap(([k,name])=>{ const all=(S.value.tasks||[]).filter(t=>t.kind===k), full=all.filter(t=>t.done&&t.wait_until>live.now), wait=all.filter(t=>t.done&&!full.includes(t)), go=all.length-wait.length-full.length;
     return all.length ? [[name, [wait.length ? wait.length+" chờ nhận"+(wait.find(t=>t.why) ? " ("+wait.find(t=>t.why).why+")" : "") : "", full.length ? full.length+" đợi kho có chỗ, nhận muộn nhất sau "+dur(Math.min(...full.map(t=>t.wait_until))-live.now) : "", go ? go+" đang làm" : ""].filter(Boolean).join(", "), all.map(t=>t.text).filter(Boolean).join("; ")]] : []; })]; });
  const RES={cereal:"Lương",timber:"Gỗ",stone:"Đá"};
  // [{res, lv, n}] -> one line a resource: "Gỗ  2 ô cấp 5, 3 ô cấp 4"
  const byRes=(ks)=>{ const g={}; (ks||[]).forEach(k=>{ const r=RES[k.res]||"Khác"; (g[r]=g[r]||[]).push(k.n+" ô cấp "+k.lv); });
   return Object.entries(g).map(([name,x])=>({name,text:x.join(", ")})); };
  const kinds=computed(()=>byRes(S.value.chest_saving&&S.value.chest_saving.kinds)), hard=computed(()=>byRes(S.value.chest_saving&&S.value.chest_saving.hard_kinds));
  const hardN=computed(()=>((S.value.chest_saving&&S.value.chest_saving.hard_kinds)||[]).reduce((t,k)=>t+k.n,0));
  const saving=computed(()=>{ const c=S.value.chest_saving; return alive() && c && (c.cells||c.poor) ? c : null; });
  const justRejected=computed(()=>rejected.value.filter(r=>live.now-r.ts<3600).length);
  return { live, num, dur, R, SMALL, stocks, fullNames, rows, n, head, recent, threat, defend, queue, S, rewards, justRejected, saving, kinds, hard, hardN };
 },
 template:`<div class="col big">
  <div class="col" style="gap:6px"><h1>{{ head[0] }}</h1><p v-if="head[1]" class="mu lead">{{ head[1] }}</p></div>
  <section aria-label="Tài nguyên" class="stocks">
   <div v-for="r in stocks" :key="r.name" class="col" style="gap:6px"><div class="row apart" style="gap:4px"><span>{{ r.name }}</span>
     <span><b style="font-size:18px">{{ r.have }}</b> <span class="mu">/ {{ r.cap }}</span></span></div>
    <div class="bar" :class="{full:r.full}"><i :style="{width:r.pct}"></i></div><span class="mu">{{ r.note }}</span></div>
   <div class="small"><div v-for="[k,t] in SMALL" :key="k"><b>{{ num(R[k]) }}</b> <span class="mu">{{ t }}</span></div></div></section>
  <div class="split">
   <div class="col big wide">
    <section class="pn"><div class="row apart" style="margin-bottom:8px"><h2>Các đội đang làm gì</h2>
      <span class="mu">{{ n(1) }} đang hành quân, {{ n(2) }} đang đánh, trên {{ rows.length }} đội</span></div>
     <div v-for="a in rows" :key="a.uid" class="li" style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:baseline">
      <b style="flex:0 0 72px">{{ a.name }}</b><span class="mu" style="flex:0 1 230px">{{ a.troops }}</span>
      <span style="flex:1 1 250px"><span style="font-weight:500" :class="a.tone">{{ a.text }}</span><template v-if="a.why"><br><span class="mu">{{ a.why }}</span></template></span>
      <span>{{ a.left }}</span></div>
     <p v-if="!rows.length" class="mu li">Chưa có đội nào.</p></section>
    <section class="pn"><div class="row apart" style="margin-bottom:8px"><h2>Vừa xảy ra</h2><button class="sm" @click="$emit('go','log')">Xem nhật ký</button></div>
     <div v-for="(e,i) in recent" :key="i" class="li" style="display:flex;gap:16px;overflow-wrap:anywhere"><span class="mu" style="flex:0 0 64px">{{ e.t }}</span><span style="min-width:0">{{ e.text }}</span></div>
     <p v-if="!recent.length" class="mu li">Chưa có sự kiện nào.</p></section></div>
   <div class="col big side">
    <DecisionsPanel/>
    <section class="pn col" style="gap:12px"><h2>Cần để ý</h2>
     <div v-if="fullNames.length"><b class="warn">Kho {{ fullNames.join(" và kho ") }} đã đầy</b><br><span class="mu">Sản xuất thêm sẽ mất cho tới khi dùng bớt.</span></div>
     <div v-if="saving && saving.poor"><b>Ưu tiên ô giàu tài nguyên</b><br><span class="mu">Còn {{ saving.stamina }} thể lực, các ô giàu đánh được cần {{ saving.rich_need }}. Tạm ngưng {{ saving.poor }} ô cấp 1–2, lâu nhất {{ dur(saving.poor_left_s) }} nữa.</span></div>
     <div v-if="saving && saving.cells"><b v-if="saving.cells>hardN">Đang để dành {{ saving.cells-hardN }} ô giàu tài nguyên</b><b v-else>Chưa có ô giàu nào cần để dành</b>
      <ul v-if="kinds.length" class="kinds"><li v-for="k in kinds" :key="k.name"><b>{{ k.name }}</b><span>{{ k.text }}</span></li></ul>
      <p class="mu">Còn {{ saving.stamina }} thể lực, đánh bây giờ không được rương.<template v-if="saving.need">{{ ' ' }}Các ô này cần {{ saving.need }} thể lực, agent đánh khi thể lực hồi ({{ saving.refill }} mỗi ngày).</template><template v-if="saving.free">{{ ' '+saving.free }} ô giàu khác vượt quá số thể lực đó nên vẫn được đánh ngay.</template></p>
      <template v-if="hardN"><p style="margin-top:8px">Thêm {{ hardN }} ô giàu agent chưa đánh sạch được:</p><ul class="kinds"><li v-for="k in hard" :key="k.name"><b>{{ k.name }}</b><span>{{ k.text }}</span></li></ul></template></div>
     <div v-if="threat.count"><b class="bad">{{ threat.inside_count ? threat.inside_count+" điểm địch đã lọt vào trong đất mình" : threat.count+" điểm địch chạm biên" }}</b><br>
      <span class="mu">{{ threat.count }} điểm chạm biên, gần thành nhất {{ threat.nearest_dist }} ô. Giữ biên đang {{ defend ? "bật" : "tắt" }}.</span></div>
     <div v-if="justRejected"><b class="warn">Game từ chối xây {{ justRejected }} lần trong 1 giờ qua</b><br><span class="mu">Xem lý do ở trang Xây dựng.</span></div>
     <p v-if="!fullNames.length && !threat.count && !justRejected && !saving" class="mu">Không có gì bất thường.</p>
     <div class="row"><button @click="$emit('go','territory')">Xem bản đồ</button><button @click="$emit('go','advice')">Xem khuyến nghị</button></div></section>
    <section class="pn"><h2 style="margin-bottom:8px">Đang xây ({{ queue.length }}/{{ S.build_queue_slots||0 }})</h2>
     <div v-for="(b,i) in queue" :key="i" class="li"><b>{{ b.name }} lên cấp {{ b.lv }}</b><br><span class="mu">{{ b.left>0 ? "Còn "+dur(b.left) : "Sắp xong" }}</span></div>
     <div v-if="queue.length<(S.build_queue_slots||0)" class="li mu">Còn trống {{ S.build_queue_slots-queue.length }} chỗ trong hàng đợi</div></section>
    <section class="pn"><h2 style="margin-bottom:8px">Phần thưởng và nhiệm vụ</h2>
     <div v-for="r in rewards" :key="r[0]" class="li row apart" style="padding:8px 0"><span>{{ r[0] }}<span v-if="r[2]" class="mu" style="display:block">{{ r[2] }}</span></span><span class="mu">{{ r[1] }}</span></div>
     <p class="mu end" style="padding-top:10px">Agent tự nhận các phần thưởng này.</p></section></div></div></div>`
};
