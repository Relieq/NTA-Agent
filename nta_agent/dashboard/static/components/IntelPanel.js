import { getJSON, postJSON, usePolling, useHidden } from "../api.js";
import { live } from "../live.js";
import { cell, clock, dur, num, resName } from "../words.js";
const { ref, computed } = window.Vue;
const TYPE={defense:"Phòng thủ", fort:"Cứ Điểm", economy:"Kinh tế", farm:"Farm"};
const KIND={battle_loss:"Tổn thất trận", res_depletion:"Cạn tài nguyên", stuck_goal:"Mục tiêu kẹt"};
const ORDER={tank_first:"đội đỡ đòn vào trước", dps_first:"đội sát thương vào trước"};
const RULE={leveling:"nâng cấp lính", forge:"rèn", recruit:"chiêu mộ", build:"xây dựng", occupy:"chiếm ô"};
const DIR={"Bắc Tây":"Tây Bắc","Bắc Đông":"Đông Bắc","Nam Tây":"Tây Nam","Nam Đông":"Đông Nam"};
// Advice for the player to act on: recommendations, threats, and what was learned from failures.
export default {
 emits:["go"],
 setup(){
  const fails=ref([]), lessons=ref([]), hid=useHidden("intel");   // hidden notices come back after a week
  usePolling(async ()=>{ const f=await getJSON("/api/failures"); if(f) fails.value=f.failures||[];
   const l=await getJSON("/api/lessons"); if(l) lessons.value=l.lessons||[]; },4000);
  const r=computed(()=>live.intel||{}), th=computed(()=>(r.value.threats&&r.value.threats.summary)||{});
  const recs=computed(()=>[...(r.value.recommendations||[]).map(x=>({key:x.type+"|"+x.text, tag:TYPE[x.type]||x.type, text:x.text, why:x.why})),
   ...(r.value.brain_advice||[]).map(x=>({key:"brain|"+x.text, tag:r.value.brain_auto ? "Bộ não" : "Đội hình", text:x.text, why:x.why}))].filter(x=>!hid.isHidden(x.key)));
  const warns=computed(()=>((r.value.economy&&r.value.economy.warnings)||[]).filter(w=>!hid.isHidden("eco|"+w)));
  const fill=computed(()=>Object.entries((r.value.economy&&r.value.economy.forecasts_hours)||{}).map(([k,h])=>resName(k)+" đầy sau "+dur(h*3600)));
  const spares=computed(()=>{ const s=r.value.spares, k="spares:"+((s&&s.armies)||[]).join(",");
   return s && s.status==="stuck" && !hid.isHidden(k) ? {...s, key:k} : null; });
  const act=async (op,id)=>{ const o=await postJSON("/api/lessons/"+op,{id}); if(o) lessons.value=o.lessons||[]; };
  const shown=computed(()=>lessons.value.filter(l=>l.status!=="retired"));
  const about=(l)=>{ const m=(l.trigger&&l.trigger.match)||{}, t=Object.entries(m).map(([k,v])=>k==="resource" ? resName(v) : k==="monster_id" ? "quái mã "+v
   : k==="goal" ? (v==="composition" ? "đội hình" : v) : k+" "+v).join(", "); return (KIND[l.trigger&&l.trigger.kind]||(l.trigger&&l.trigger.kind)||"Khác")+(t ? ": "+t : ""); };
  const fix=(x)=>!x ? "" : x.advice || (x.lever_edits ? "Đổi cấu hình: "+JSON.stringify(x.lever_edits) : "");
  const why=(e)=>{ const c=e.context||{}, o=c.counterfactual;
   return [c.self_dead ? "Mất "+c.self_dead+" lính"+(c.cell!=null ? " tại "+cell(c.cell) : "") : c.cell!=null ? "Ô "+cell(c.cell) : "", c.resource ? "Thiếu "+resName(c.resource) : "", c.aoe ? "quái có chiêu diện rộng" : "",
    c.rule ? "khi "+(RULE[c.rule]||"chạy "+c.rule) : "", !o ? "" : o.best_order==="auto" ? "đổi thứ tự đội cũng không cứu được lính nào" : "thứ tự tốt hơn: "+(ORDER[o.best_order]||o.best_order)+", chỉ mất "+o.self_dead+" lính"].filter(Boolean).join(", "); };
  return { r, th, recs, warns, fill, spares, hid, act, shown, about, fix, why, fails, KIND, DIR, clock, num };
 },
 template:`<div class="col big"><div class="col" style="gap:6px"><h1>Cố vấn</h1><p class="mu lead">{{ th.count||0 }} mối đe dọa, {{ recs.length }} khuyến nghị đang hiện.</p></div>
 <div class="split">
  <div class="col big wide">
   <section class="pn"><h2 style="margin-bottom:8px">Khuyến nghị</h2>
    <div v-for="x in recs" :key="x.key" class="li row keep apart"><span><span class="tag">{{ x.tag }}</span> <b>{{ x.text }}</b><template v-if="x.why"><br><span class="mu">{{ x.why }}</span></template></span><button class="sm" @click="hid.hide(x.key)">Ẩn</button></div>
    <p v-if="!recs.length" class="mu li">Chưa có khuyến nghị.</p>
    <div v-if="hid.hiddenCount()" class="li row"><span class="mu">Đã ẩn {{ hid.hiddenCount() }} thông báo.</span><button class="sm" @click="hid.showAll()">Hiện lại</button></div></section>
   <section v-if="r.brain_auto" class="pn"><h2 style="margin-bottom:8px">Bài học đã rút ra</h2>
    <div v-for="l in shown" :key="l.id" class="li"><div class="row apart"><b>{{ about(l) }}</b><span class="mu">{{ l.pinned ? "đã ghim, " : "" }}gặp {{ l.times_seen }} lần</span></div>{{ l.diagnosis }}
     <template v-if="fix(l.resolution)"><br><span class="mu" style="overflow-wrap:anywhere">{{ fix(l.resolution) }}</span></template><template v-if="l.validated_by"><br><span class="good">Đã kiểm chứng: {{ l.validated_by }}</span></template>
     <div class="row tight" style="margin-top:8px"><button class="sm" @click="act('pin',l.id)">{{ l.pinned ? "Bỏ ghim" : "Ghim" }}</button><button class="sm" @click="act('retire',l.id)">Bỏ bài học</button></div></div>
    <p v-if="!shown.length" class="mu li">Chưa có bài học.</p></section></div>
  <div class="col big side">
   <section class="pn col" style="gap:10px"><h2>Biên giới</h2>
    <template v-if="th.count"><p class="bad"><b>{{ th.count }} điểm địch chạm biên<template v-if="th.inside_count">, {{ th.inside_count }} đã lọt vào trong</template></b></p>
     <p><template v-if="(th.directions||[]).length">Hướng: {{ th.directions.map(d=>DIR[d]||d).join(", ") }}. </template>Điểm gần nhất cách thành {{ th.nearest_dist }} ô. {{ th.has_enemy_city ? "Có thành địch." : "Không có thành địch." }}</p></template>
    <p v-else class="good">Biên giới an toàn.</p>
    <p class="mu">Còn {{ num((r.opportunities||{}).open_frontier) }} ô biên trống để mở rộng. Có {{ num((r.opportunities||{}).enemy_nearby) }} ô địch quanh vùng.</p>
    <div><button @click="$emit('go','territory')">Xem trên bản đồ</button></div></section>
   <section class="pn col" style="gap:10px"><h2>Kinh tế</h2>
    <div v-for="w in warns" :key="w" class="row keep apart"><span class="warn">{{ w }}</span><button class="sm" @click="hid.hide('eco|'+w)">Ẩn</button></div>
    <p v-if="fill.length">Dự báo: {{ fill.join(", ") }}.</p><p v-if="!warns.length && !fill.length" class="mu">Không có cảnh báo.</p></section>
   <section class="pn col" style="gap:10px"><h2>Đội lẻ</h2>
    <template v-if="spares"><div class="row keep apart" style="align-items:flex-start"><p class="warn">{{ (spares.armies||[]).join(", ") }} gộp lại vẫn không đánh sạch được ô biên nào, theo mọi thứ tự.</p><button class="sm" @click="hid.hide(spares.key)">Ẩn</button></div>
     <p class="mu">Thành phần: {{ Object.entries(spares.composition||{}).map(([k,n])=>n+" "+k).join(", ") }}.</p><div><button @click="$emit('go','chat')">Nhờ bộ não chỉnh đội hình</button></div></template>
    <template v-else><p>Chưa có cảnh báo nào.</p><p class="mu">Khi gộp lại cũng không đánh sạch được ô nào, cảnh báo và thành phần đội sẽ hiện ở đây.</p></template></section>
   <section class="pn"><h2 style="margin-bottom:8px">Thất bại gần đây</h2>
    <div class="sb" style="max-height:560px;overflow-y:auto"><div v-for="(e,i) in fails" :key="e.id||i" class="li row keep" style="align-items:flex-start"><span class="mu" style="flex:0 0 44px">{{ clock(e.ts) }}</span><span><b>{{ KIND[e.kind]||e.kind }}</b><br><span class="mu">{{ why(e) }}</span></span></div></div>
    <p v-if="!fails.length" class="mu li">Chưa có sự cố nào.</p></section></div></div></div>`
};
