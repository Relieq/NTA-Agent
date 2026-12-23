import { getJSON, postJSON, usePolling } from "../api.js";
import { live, refresh } from "../live.js";
import { cell, dur, troops, shortState } from "../words.js";
const { ref, computed, onMounted } = window.Vue;
// The armies in one table: what each is, which are the farm group (profile.army.group, in the order
// they enter a battle) and which are levelled. Leveling takes under-levelled pawns from the armies
// ticked here, either in place ("direct") or through a spare army ("buffer").
const PHASE={leveling:"đang nâng ở thành", travel:"đang tới ô kề", swap:"đang tráo lính", home:"đang về thành"};
const MAX=5;   // armies one cell can take
export default {
 setup(){
  const group=ref([]), pick=ref([]), lv=ref({enabled:false, max_leveling:1}), mode=ref("direct"), target=ref(3);
  const plan=ref({proposal:null, approved:false, buffers:{}}), open=ref(null);
  const dirty=ref({}), msg=ref(""), bad=ref(false), planMsg=ref(""), defendMsg=ref("");
  const ready=ref(false);
  const touch=(k)=>{ dirty.value={...dirty.value,[k]:true}; msg.value=""; };
  async function load(){
   const p=await getJSON("/api/profile"); if(!p||!await loadPlan(true)){ setTimeout(load,2000); return; } live.profile=p;
    group.value=((p.army||{}).group||[]).map(String); lv.value={...lv.value, ...(p.leveling||{})};
   if(!first.value) target.value=p.leveling&&p.leveling.target_lv||3; ready.value=true; }
  const first=ref(null);
  async function loadPlan(initial){
   const v=await getJSON("/api/leveling"); if(!v) return false; plan.value=v;
   if(!initial) return true; const g=(v.groups||[])[0];
   if(g){ pick.value=(g.armies||[]).map(String); mode.value=g.mode||"direct"; }
   first.value=(g&&g.target_lv)||null; target.value=first.value||3; return true; }
  onMounted(load); usePolling(()=>loadPlan(false),5000);
  const byUid=(u)=>live.armies.find(a=>String(a.uid)===String(u));
  const nameOf=(u)=>{ const a=byUid(u); return a ? a.name||a.uid : "Đội đã mất"; };
  // the farm group first and in its order, then everyone else; a lost army stays visible so it can be removed
  const rows=computed(()=>[...group.value.map(u=>byUid(u)||{uid:u,gone:true,pawns:[]}),
   ...live.armies.filter(a=>!group.value.includes(String(a.uid)))].map(a=>{ const u=String(a.uid), i=group.value.indexOf(u);
    return { u, a, i, farm:i>=0, name:nameOf(u), troops:a.gone ? "" : troops(a), state:a.gone ? "Không còn" : shortState(a), at:a.gone ? "" : cell(a.index),
     tone:a.gone||a.state===2 ? "bad" : a.state ? "good" : "" }; }));
  function flipFarm(u){ group.value= group.value.includes(u) ? group.value.filter(x=>x!==u) : [...group.value,u]; touch("farm"); }
  function move(i,d){ const j=i+d; if(j<0||j>=group.value.length) return; const g=group.value.slice(); [g[i],g[j]]=[g[j],g[i]]; group.value=g; touch("farm"); }
  const from=ref(-1);
  function onDrop(i){ const f=from.value; from.value=-1; if(f<0||i<0||f===i) return;
   const g=group.value.slice(), [x]=g.splice(f,1); g.splice(i,0,x); group.value=g; touch("farm"); }
  function flipPick(u){ pick.value= pick.value.includes(u) ? pick.value.filter(x=>x!==u) : [...pick.value,u]; touch("level"); }
  async function save(){
   const body={}, t=Number(target.value)||0; msg.value="";
   if(dirty.value.farm) body.army={group:group.value};
   if(dirty.value.level) body.leveling={enabled:!!lv.value.enabled, target_lv:t||Number(lv.value.target_lv)||0, max_leveling:Number(lv.value.max_leveling)||1,
    groups:pick.value.length ? [{armies:pick.value, mode:mode.value, target_lv:t}] : []};
   const r=await postJSON("/api/profile",body), ok=!!(r&&r.ok); bad.value=!ok;
   msg.value= ok ? "Đã lưu." : ((r&&r.error)||"Không lưu được");
   if(!ok) return; dirty.value={};
   // show what the server actually accepted (uids it does not know are dropped)
   const g=r.applied&&r.applied.army&&r.applied.army.group; if(Array.isArray(g)) group.value=g.map(String);
   refresh.profile(); }
  async function confirmPlan(){ const r=await postJSON("/api/leveling/confirm",{});
   planMsg.value=(r&&r.ok) ? "Đã xác nhận, agent bắt đầu sắp xếp đội dư." : ((r&&r.error)||"Không gửi được"); loadPlan(false); }
  const defend=computed(()=>!!((live.profile||{}).occupy||{}).defend_border);
  async function setDefend(ev){ const on=ev.target.checked; defendMsg.value="";
   const r=await postJSON("/api/profile",{occupy:{defend_border:on}});
   const ok=r && r.ok && r.applied && r.applied.occupy && "defend_border" in r.applied.occupy;
   defendMsg.value= ok ? (r.applied.occupy.defend_border ? "Đã bật." : "Đã tắt.") : "Không lưu được."; if(!ok) ev.target.checked=!on;
   await refresh.profile(); }
  const sum=(o)=>Object.values(o||{}).reduce((x,y)=>x+y,0);
  const anyDirty=computed(()=>Object.keys(dirty.value).length>0);
  return { live, ready, rows, group, pick, lv, mode, target, plan, open, msg, bad, planMsg, defend, defendMsg, setDefend, flipFarm, flipPick, move,
   from, onDrop, save, touch, confirmPlan, nameOf, byUid, sum, dur, anyDirty, PHASE, MAX };
 },
 template:`<div class="col big">
  <div class="col" style="gap:6px"><h1>Quân đội</h1><p class="mu lead">Bấm tên đội để xem từng lính. Nhóm farm tối đa {{ MAX }} đội; đội đứng đầu vào trận trước, đánh giá đường dig cũng theo thứ tự vào trận này.</p></div>
  <section class="pn"><div class="sb"><table style="min-width:900px">
    <thead><tr><th>Đội</th><th>Quân</th><th>Trạng thái</th><th>Vị trí</th><th>Tốc hành quân</th><th>Nhóm farm</th><th>Thứ tự vào trận</th><th>Nâng cấp</th></tr></thead>
    <tbody><tr v-for="r in rows" :key="r.u" :draggable="r.farm" :class="{grab:r.farm, drag:r.farm&&from===r.i}"
      @dragstart="from=r.i" @dragend="from=-1" @dragover.prevent @drop="onDrop(r.i)">
     <td><button class="sm" @click="open=open===r.u?null:r.u" :aria-expanded="open===r.u">{{ r.name }}</button></td>
     <td>{{ r.troops }}</td><td :class="r.tone">{{ r.state }}</td><td>{{ r.at }}</td><td>{{ r.a.march_speed }}</td>
     <td><input type="checkbox" :checked="r.farm" :disabled="!ready || (!r.farm && group.length>=MAX)" @change="flipFarm(r.u)" :aria-label="r.name+' trong nhóm farm'"></td>
     <td><div v-if="r.farm" class="row keep" style="gap:6px"><b style="width:18px">{{ r.i+1 }}</b>
      <button class="sm" :disabled="!r.i" @click="move(r.i,-1)" :aria-label="'Đưa '+r.name+' lên trước'"><svg width="14" height="14" aria-hidden="true"><path d="M2 9l5-5 5 5" fill="none" stroke="currentColor" stroke-width="2"/></svg></button>
      <button class="sm" :disabled="r.i===group.length-1" @click="move(r.i,1)" :aria-label="'Đưa '+r.name+' ra sau'"><svg width="14" height="14" aria-hidden="true"><path d="M2 5l5 5 5-5" fill="none" stroke="currentColor" stroke-width="2"/></svg></button></div></td>
     <td><input type="checkbox" :checked="pick.includes(r.u)" :disabled="!ready" @change="flipPick(r.u)" :aria-label="'Nâng cấp '+r.name"></td></tr></tbody></table></div>
   <p v-if="!rows.length" class="mu">Chưa có đội nào.</p>
   <div v-if="open && byUid(open)" class="end"><h3 style="margin-bottom:10px">Lính trong {{ nameOf(open) }}</h3>
    <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(min(290px,100%),1fr));gap:0 24px">
     <div v-for="(p,i) in byUid(open).pawns" :key="p.uid||i" class="li" style="padding:8px 0"><span class="mu">{{ i+1 }}.</span> {{ p.name }} <b>cấp {{ p.lv }}</b><template v-if="p.hero">, tướng</template><br><span class="mu">Tốc {{ p.attack_speed }}, {{ p.equip_name||"chưa có trang bị" }}</span></div>
     <p v-if="!byUid(open).pawns.length" class="mu">Đội trống.</p></div></div>
   <div v-if="anyDirty || msg" class="end row"><button v-if="anyDirty" class="go" @click="save">Lưu thay đổi</button>
    <span v-if="msg" role="status" :class="bad?'bad':'good'">{{ msg }}</span><span v-else class="mu">Agent chỉ dùng cấu hình mới sau khi bạn lưu.</span></div></section>
  <div class="two">
   <section class="pn col"><h2>Nâng cấp lính</h2>
    <label class="row"><input type="checkbox" v-model="lv.enabled" :disabled="!ready" @change="touch('level')">Tự động nâng cấp</label>
    <label class="row"><input type="radio" value="direct" :disabled="!ready" v-model="mode" @change="touch('level')"><span>Nâng trực tiếp khi đội ở thành. Đội bị giữ ở Thao Trường tới khi xong.</span></label>
    <label class="row"><input type="radio" value="buffer" :disabled="!ready" v-model="mode" @change="touch('level')"><span>Nâng bằng đội dư. Đội dư nâng ở thành rồi ra tráo lính cùng loại, đội chính vẫn đi farm.</span></label>
    <label class="row">Cấp mục tiêu <input type="number" min="1" :disabled="!ready" v-model="target" @input="touch('level')" style="width:88px"></label>
    <p class="mu">{{ pick.length ? "Nâng lính của "+pick.map(nameOf).join(", ")+"." : "Chưa chọn đội nào để nâng, đánh dấu ở cột Nâng cấp." }}</p>
    <div v-if="anyDirty" class="row"><button class="go" @click="save">Lưu thay đổi</button></div></section>
   <section v-if="mode==='buffer'" class="pn col" style="gap:10px"><h2>Đề xuất đội dư</h2>
    <p v-if="!plan.proposal" class="mu">Chưa có đề xuất. Lưu cấu hình và bật agent để tính.</p>
    <template v-else>
     <p v-for="b in plan.proposal.buffers" :key="b.name"><b>{{ b.name }}</b>: {{ b.base_uid ? "dùng lại "+nameOf(b.base_uid) : "tạo mới bằng chiêu mộ" }}<template v-if="(b.merge||[]).length">, dồn {{ b.merge.length }} lính từ {{ [...new Set(b.merge.map(m=>nameOf(m.from_uid)))].join(", ") }}</template><template v-if="sum(b.recruit)">, chiêu mộ thêm {{ sum(b.recruit) }} lính</template>.</p>
     <p class="mu">Cần {{ plan.proposal.books_needed }} sách, đang có {{ plan.proposal.books_have }}. Ước tính {{ dur(plan.proposal.time_s) }}.</p>
     <p v-if="(plan.proposal.dismiss||[]).length" class="bad">Sẽ giải tán {{ plan.proposal.dismiss.map(nameOf).join(", ") }}, mất toàn bộ lính của các đội này.</p>
     <p v-for="n in (plan.proposal.notes||[])" :key="n" class="warn">{{ n }}</p>
     <div class="row"><button v-if="!plan.approved" class="go" @click="confirmPlan">Xác nhận đề xuất</button><span v-else class="good">Đã xác nhận</span><span role="status" class="mu">{{ planMsg }}</span></div></template>
    <p v-for="(b,u) in plan.buffers" :key="u" class="mu">{{ b.name }} {{ PHASE[b.phase]||b.phase }}<template v-if="b.target">, tráo lính với {{ nameOf(b.target) }}</template>.</p></section>
   <section class="pn col"><h2>Giữ biên</h2>
    <label class="row"><input type="checkbox" :checked="defend" @change="setDefend"><span>Chiếm trước ô trống sát quân hoặc đất địch</span></label>
    <p class="mu">Khi bật, agent có thể mượn cả đội đang hội quân. Công tắc này có tác dụng ngay, không cần lưu. <span role="status" class="good">{{ defendMsg }}</span></p></section></div></div>`
};
