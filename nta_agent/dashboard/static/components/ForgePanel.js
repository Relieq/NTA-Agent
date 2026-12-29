import { getJSON, postJSON, usePolling } from "../api.js";
import { dur, resName } from "../words.js";
import { forgePlan, goalLines } from "../forgeplan.js";
const { ref, computed } = window.Vue;
// Recast (rèn lại) panel, compact: one summary row per equip (click to edit), a
// filter bar (group + search, remembered), and an editor listing only the WISHED
// effects (+ add one). Minimums form a wish list: the agent stops once every random
// line (2 on an exclusive, 1 on a common) is any wished effect meeting its minimums.
// Exclusive: effects come from THIS match's pool; a met wished line is locked, then
// each recast of the other line costs fixators (own per-item budget).
const FKEY = "nta.forge.filter";
const GROUPS = [["all","Tất cả"],["active","Đang rèn"],["met","Đã đạt"],["none","Chưa đặt"],
                ["excl","Chuyên dụng"],["common","Thường"]];
function loadFilter(){ try{ return JSON.parse(localStorage.getItem(FKEY))||{g:"all",q:""}; }catch(e){ return {g:"all",q:""}; } }
export default {
 setup(){
  const v=ref({equips:[],busy:null,iron:0,fixator:0,smelting:null});
  const edit=ref({});   // uid -> {budget, fixator_budget, wish:[type], mins:{"<type>.value"|"<type>.odds": string}}
  const open=ref({});   // uid -> expanded
  const msg=ref("");
  const help=ref(false);
  const filter=ref(loadFilter());
  const saveFilter=()=>{ try{ localStorage.setItem(FKEY, JSON.stringify(filter.value)); }catch(e){} };
  usePolling(async ()=>{ v.value=(await getJSON("/api/forge"))||{equips:[],busy:null,iron:0,fixator:0,smelting:null}; },3000);
  const typeOf=(k)=> Number(String(k).split(".")[0]);
  function draft(e){
   if(!edit.value[e.uid]){
    const saved=(e.target&&e.target.mins)||{};
    const mins={}; Object.keys(saved).forEach(k=>{ mins[k]=String(saved[k]); });
    const wish=[...new Set(Object.keys(saved).map(typeOf))];
    edit.value={...edit.value,[e.uid]:{budget: e.target ? e.target.budget : (e.iron_cost||1)*(e.recast_limit ? Math.max(e.recast_limit-e.recast_count,0) : 10),
     recasts: (e.target&&e.target.recasts)||e.recast_limit||0,
     fixator_budget: e.target ? (e.target.fixator_budget||0) : 0, wish, mins, add:""}};
   }
   return edit.value[e.uid];
  }
  const poss=(e,t)=> (e.possible||[]).find(p=>p.type===t)||{type:t,label:"hiệu ứng #"+t,value_range:[],odds_range:[]};
  const wished=(e)=> draft(e).wish.map(t=>poss(e,t));
  const addable=(e)=> (e.possible||[]).filter(p=>!draft(e).wish.includes(p.type));
  function addWish(e){
   const d=draft(e); const t=Number(d.add); d.add="";
   if(t && !d.wish.includes(t)) d.wish.push(t);
  }
  function dropWish(e,t){
   const d=draft(e); d.wish=d.wish.filter(x=>x!==t);
   delete d.mins[t+".value"]; delete d.mins[t+".odds"];
  }
  // outside the rollable range [lo,hi] of that number (blank = don't care)
  const outOf=(x,rng)=> x!=="" && x!=null && rng && rng.length===2 && (Number(x)<rng[0] || Number(x)>rng[1]);
  const bad=(e)=> wished(e).filter(p=>{
   const m=draft(e).mins;
   return outOf(m[p.type+".value"],p.value_range) || (p.odds_range.length && outOf(m[p.type+".odds"],p.odds_range));
  }).map(p=>p.label);
  // a wish with no number set would never count as met -> must set at least one
  const empty=(e)=> wished(e).filter(p=>{ const m=draft(e).mins;
   return !(m[p.type+".value"]||"")&&!(m[p.type+".odds"]||""); }).map(p=>p.label);
  // equips the game limits to N recasts (+1% each time): the goal is a count, not stats
  const badCount=(e)=>{ const n=Number(draft(e).recasts); return !Number.isInteger(n) || n<1 || n>e.recast_limit; };
  const say=(t)=>{ msg.value=t; setTimeout(()=>{ msg.value=""; },4500); };
  async function save(e){
   const d=draft(e);
   if(e.recast_limit){
    if(badCount(e)) return say("Số lần rèn phải từ 1 đến "+e.recast_limit);
    const r=await postJSON("/api/forge/target",{uid:e.uid,budget:Number(d.budget),recasts:Number(d.recasts)});
    return say((r&&r.ok)? "Đã lưu số lần rèn cho "+e.name : ((r&&r.error)||"Lỗi"));
   }
   if(bad(e).length) return say("Mức nằm ngoài khoảng roll được: "+bad(e).join(", "));
   if(empty(e).length) return say("Đặt ít nhất một mức cho: "+empty(e).join(", "));
   const mins={}; d.wish.forEach(t=>{ ["value","odds"].forEach(s=>{ const x=d.mins[t+"."+s]; if(x!==""&&x!=null) mins[t+"."+s]=x; }); });
   const r=await postJSON("/api/forge/target",{uid:e.uid,budget:Number(d.budget),fixator_budget:Number(d.fixator_budget||0),mins});
   say((r&&r.ok)? "Đã lưu tiêu chí cho "+e.name : ((r&&r.error)||"Lỗi"));
  }
  async function remove(e){
   await postJSON("/api/forge/target",{uid:e.uid,remove:true});
   const n={...edit.value}; delete n[e.uid]; edit.value=n;
  }
  const missed=(e,key)=> (e.unmet||[]).includes(key);
  const need=(e)=> goalLines(e, draft(e).wish.length);
  const plan=(e)=> (e.recast_limit || bad(e).length || (e.exclusive && !e.pool_known)) ? null : forgePlan(e, draft(e));
  const status=(e)=>{
   if(!e.target) return {k:"none", t:"Chưa đặt mục tiêu", c:"mu"};
   if(e.met) return {k:"met", t:"Đã đạt", c:"good"};
   if(v.value.busy && v.value.busy_craft) return {k:"active", t:"Chờ món mới chế tạo xong", c:"warn"};
   if(v.value.recast_held) return {k:"active", t:"Nhường tài nguyên cho món mới", c:"warn"};
   if(e.exclusive && !e.pool_known) return {k:"active", t:"Chưa biết danh sách hiệu ứng trận này", c:"warn"};
   if(e.blocked) return {k:"active", t:"Bị chặn: "+e.blocked, c:"bad"};
   if(v.value.smelting) return {k:"active", t:"Chờ dung luyện xong", c:"warn"};
   if(e.fixator_per_recast && (e.target.fixator_budget||0) < e.fixator_per_recast)
    return {k:"active", t:"Hết ngân sách máy cố định", c:"bad"};
   if(!e.next_free && e.target.budget < e.iron_cost) return {k:"active", t:"Hết ngân sách sắt", c:"bad"};
   return {k:"active", t:"Đang rèn"+(e.next_free ? ", lần tới miễn phí" : ""), c:"good"};
  };
  const curText=(e,p)=>!p.current ? "Hiện chưa có" : "Hiện: "+[p.value_range.length ? p.current.value+p.suffix : "", p.odds_range.length ? p.current.odds+"%" : ""].filter(Boolean).join(", ")+(smelted(e,p.type) ? " (dung luyện)" : "");
  // what the smithy is busy with, and what new items wait for
  const news=computed(()=>{ const x=v.value, out=[];
   if(x.busy&&x.busy_craft) out.push("Đang chế tạo món mới "+(x.busy_name||"")+(x.busy.surplusTime ? ", còn "+dur(x.busy.surplusTime/1000) : "")+". Vòng rèn lại chờ món này xong vì game chỉ rèn một món một lúc.");
   else if(x.busy) out.push("Tiệm Rèn đang rèn lại một món.");
   if(x.smelting) out.push("Tiệm Rèn đang dung luyện.");
   (x.craft_waiting||[]).forEach(w=>out.push("Chờ chế tạo "+w.name+", thiếu "+Object.entries(w.missing||{}).map(([k,n])=>n+" "+resName(k)).join(", ")+(w.yield_builds ? ". Đang tạm dừng xây dựng để dành tài nguyên cho món này." : ".")));
   if(x.recast_held) out.push("Vòng rèn lại tạm dừng để nhường tài nguyên cho món mới."); return out; });
  const smelted=(e,t)=> (e.effects||[]).some(x=>x.type===t && x.smelted);
  const randomLines=(e)=> (e.effects||[]).filter(x=>!x.smelted);
  const smeltLines=(e)=> (e.effects||[]).filter(x=>x.smelted);
  const shown=computed(()=>{
   const g=filter.value.g, q=(filter.value.q||"").trim().toLowerCase();
   return (v.value.equips||[]).filter(e=>{
    const k=status(e).k;
    if(g==="active"&&k!=="active") return false;
    if(g==="met"&&k!=="met") return false;
    if(g==="none"&&k!=="none") return false;
    if(g==="excl"&&!e.exclusive) return false;
    if(g==="common"&&e.exclusive) return false;
    if(!q) return true;
    const hay=[e.name,e.pawn_name||"",...(e.effects||[]).map(x=>x.text),...(e.possible||[]).map(p=>p.label)].join(" ").toLowerCase();
    return hay.includes(q);
   });
  });
  const count=(g)=> (v.value.equips||[]).filter(e=>{ const k=status(e).k;
   return g==="all"||(g==="excl"?e.exclusive:g==="common"?!e.exclusive:k===g); }).length;
  const toggle=(e)=>{ open.value={...open.value,[e.uid]:!open.value[e.uid]}; };
  return { v, news, badCount, curText, draft, save, remove, status, missed, msg, outOf, bad, smelted, help, filter, saveFilter,
           GROUPS, shown, count, open, toggle, wished, addable, addWish, dropWish, randomLines, smeltLines, need, plan };
 },
 template:`<section class="pn"><div class="row apart"><h2>Rèn lại trang bị</h2><button class="sm" @click="help=!help" :aria-expanded="help">Agent rèn lại thế nào?</button></div>
  <p v-if="help" class="mu" style="margin-top:10px">Chọn các hiệu ứng mong muốn và mức tối thiểu. Agent dừng khi mọi dòng ngẫu nhiên của món (2 dòng với món chuyên dụng, 1 dòng với món thường) đều nằm trong danh sách và đạt mức. Món tăng 1% mỗi lần rèn và bị game giới hạn số lần (Giáp Minh Quang, Đao Bách Tích) thì đặt số lần rèn thay cho chỉ số. Dòng dung luyện cố định nên không tính. Với món chuyên dụng, dòng đạt mức đầu tiên được khóa, sau đó mỗi lần rèn dòng còn lại tốn máy cố định trong ngân sách của món. Không khôi phục được chỉ số cũ.</p>
  <div v-for="t in news" :key="t" class="note" style="margin:14px 0 0">{{ t }}</div>
  <div class="row tight" style="margin-top:14px"><button v-for="g in GROUPS" :key="g[0]" class="sm" :class="{sel:filter.g===g[0]}" :aria-pressed="filter.g===g[0]" @click="filter.g=g[0];saveFilter()">{{ g[1] }} ({{ count(g[0]) }})</button>
   <input type="text" v-model="filter.q" @input="saveFilter()" placeholder="Tìm tên hoặc hiệu ứng" aria-label="Tìm trang bị" style="flex:1 1 180px;min-height:36px"></div>
  <p v-if="msg" role="status" :class="msg.startsWith('Đã')?'good':'bad'" style="margin-top:12px">{{ msg }}</p>
  <div style="margin-top:14px"><p v-if="!v.equips.length" class="mu li">Chưa có trang bị nào, cần mở khóa và chế tạo trước.</p><p v-else-if="!shown.length" class="mu li">Không có món nào khớp bộ lọc.</p>
   <div v-for="e in shown" :key="e.uid" class="li">
    <div class="row apart" style="align-items:flex-start"><div style="flex:1 1 300px"><b>{{ e.name }}</b> <span v-if="e.exclusive" class="tag">Chuyên dụng, {{ e.pawn_name||e.pawn_id }}</span> <span style="font-size:14px" :class="status(e).c">{{ status(e).t }}</span>
      <div v-for="(x,i) in randomLines(e)" :key="'r'+i" style="margin-top:4px">{{ x.text }}<span v-if="e.lock_effect===x.type" class="mu"> (đã khóa)</span></div>
      <div v-for="(x,i) in smeltLines(e)" :key="'s'+i" class="mu" style="margin-top:4px">{{ x.text }} (dung luyện)</div></div>
     <div style="text-align:right"><button class="sm" @click="toggle(e)" :aria-expanded="!!open[e.uid]">{{ open[e.uid] ? "Đóng" : e.target ? "Sửa mục tiêu" : "Đặt mục tiêu" }}</button>
      <div v-if="e.target" class="mu">còn {{ e.target.budget }} sắt<template v-if="e.exclusive">, {{ e.target.fixator_budget||0 }} máy cố định</template></div></div></div>
    <div v-if="open[e.uid]" class="inset col" style="margin-top:12px">
     <template v-if="e.recast_limit"><p><b>Số lần rèn</b><br><span class="mu">Mỗi lần rèn cộng 1% vào một trong hai chỉ số, không bao giờ giảm. Agent dừng khi đủ số lần hoặc hết ngân sách.</span></p>
      <div class="row end" style="padding-top:12px"><span class="mu" style="flex:0 0 180px">Đã rèn {{ e.recast_count }}/{{ e.recast_limit }} lần</span>
       <label class="row" style="gap:6px">Rèn tới lần thứ <input type="number" min="1" :max="e.recast_limit" v-model="draft(e).recasts" :class="{off:badCount(e)}" style="width:104px;min-height:40px"></label></div></template>
     <template v-else><p><b>Dòng chỉ số mong muốn</b><br><span class="mu">Dừng khi đủ {{ need(e) }} dòng ngẫu nhiên nằm trong danh sách và đạt mức.<template v-if="e.exclusive && !e.pool_known"> Chưa lấy được danh sách hiệu ứng của trận này, agent tự lấy khi chạy.</template></span></p>
     <div v-for="p in wished(e)" :key="p.type" class="end" style="padding-top:12px"><div>{{ p.label }}</div>
      <div class="row" style="margin-top:8px"><span class="mu" style="flex:0 0 180px">{{ curText(e,p) }}</span>
       <label v-if="p.value_range.length" class="row" style="gap:6px">Giá trị từ <input type="number" :min="p.value_range[0]" :max="p.value_range[1]" :placeholder="p.value_range.join('–')" v-model="draft(e).mins[p.type+'.value']" :class="{off:outOf(draft(e).mins[p.type+'.value'],p.value_range)}" style="width:104px;min-height:40px">{{ p.suffix }}<span v-if="missed(e,p.type+'.value')" class="bad">chưa đạt</span></label>
       <label v-if="p.odds_range.length" class="row" style="gap:6px">Tỉ lệ từ <input type="number" :min="p.odds_range[0]" :max="p.odds_range[1]" :placeholder="p.odds_range.join('–')" v-model="draft(e).mins[p.type+'.odds']" :class="{off:outOf(draft(e).mins[p.type+'.odds'],p.odds_range)}" style="width:104px;min-height:40px">%<span v-if="missed(e,p.type+'.odds')" class="bad">chưa đạt</span></label>
       <button class="sm" @click="dropWish(e,p.type)" :aria-label="'Bỏ '+p.label">Bỏ dòng này</button></div>
      <p class="mu" style="margin-top:4px" :class="{bad:bad(e).includes(p.label)}">Rèn ra được<template v-if="p.value_range.length"> giá trị {{ p.value_range.join(" đến ") }}{{ p.suffix }}</template><template v-if="p.odds_range.length">{{ p.value_range.length ? "," : "" }} tỉ lệ {{ p.odds_range.join(" đến ") }}%</template>.</p></div>
     <label v-if="addable(e).length" class="col" style="gap:6px">Thêm hiệu ứng mong muốn<select v-model="draft(e).add" @change="addWish(e)" style="width:100%"><option value="">Chọn hiệu ứng</option><option v-for="p in addable(e)" :key="p.type" :value="String(p.type)">{{ p.label }}</option></select></label></template>
     <div class="row end" style="padding-top:14px;gap:12px 20px"><label class="row tight">Ngân sách <input type="number" min="0" v-model="draft(e).budget" style="width:88px"> sắt</label>
      <label v-if="e.exclusive" class="row tight"><input type="number" min="0" v-model="draft(e).fixator_budget" style="width:80px"> máy cố định</label>
      <span class="mu">{{ e.next_free ? "Lần tới miễn phí" : "Mỗi lần "+(e.iron_cost||"?")+" sắt" }}<template v-if="e.exclusive && e.fixator_per_recast"> và {{ e.fixator_per_recast }} máy cố định</template></span></div>
     <p v-if="plan(e)" role="status" class="note" :class="{bad:plan(e).kind==='blocked'||plan(e).times===0}">{{ plan(e).text }}</p>
     <div class="row"><button class="go" @click="save(e)" :disabled="e.recast_limit ? badCount(e) : (bad(e).length>0 || !draft(e).wish.length)">{{ e.target ? "Cập nhật mục tiêu" : "Rèn lại món này" }}</button><button v-if="e.target" @click="remove(e)">Bỏ mục tiêu này</button></div></div></div></div></section>`
};
