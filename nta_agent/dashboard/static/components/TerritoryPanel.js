import { getJSON, postJSON } from "../api.js";
import { keyOf } from "../account.js";
import { live, landOf, alive, refresh } from "../live.js";
import { TerrMap, MW, near4 } from "../map.js";
import { cell, xy, dur, num, list, doing, whyCell } from "../words.js";
import { offer, tooLow, counts, waiting, stoppable, cityName } from "../cityview.js";
import MapLegend from "./MapLegend.js";
const { ref, reactive, computed, watch, onMounted, onUnmounted } = window.Vue;
const DIG_STATE={previewing:"Đang tính đường", preview:"Xem trước, chờ bạn xác nhận", active:"Đang dig",
 waiting:"Đang chờ, có ô chưa đánh nổi", done:"Hoàn tất", failed:"Không dig được", cancelled:"Đã hủy"};
const DIG_REASON={no_path:"Không có đường: bị chặn, hoặc mọi lối đều sát địch.",
 blocked_by_hard:"Mọi lối đều qua ô nhóm chưa thắng nổi trong giới hạn tổn thất. Agent chờ hồi máu hoặc mạnh lên rồi thử lại.",
 target_unsafe:"Ô đích đã có chủ hoặc sát địch.", target_lost:"Đích bị chiếm và quanh đó không còn ô an toàn.",
 owned:"Ô này đã là của bạn.", path_taken:"Có ô trên đường đã bị người khác chiếm. Vẽ lại đoạn đó rồi xác nhận lại.",
 disconnected:"Đường vẽ không còn chạm đất của bạn. Hãy vẽ lại."};
const ERR_WHY={terrain:"là địa hình không đi được", not_connected:"không nối liền với đất của bạn hoặc ô trước",
 taken:"là đất của người khác", enemy_near:"quá gần địch"};
const DRAFT_STATE={evaluated:"Đã đánh giá, sửa tiếp hoặc xác nhận", forts_proposed:"Bấm ô trên đường để thêm hoặc bỏ Cứ Điểm", failed:"Không đánh giá được"};
const RES_NAME={3:"Nông Trại",4:"Xưởng Cưa",5:"Mỏ Đá"};
const LAYERS=[["zone","Vùng 6 ô"],["hull","Bao lãnh địa"],["army","Quân"],["go","Hành quân"],["lv","Cấp ô"],["edge","Biên giới"],["site","Gợi ý Cứ Điểm"]];
const read=(k,d)=>{ try{ return JSON.parse(localStorage.getItem(k)) ?? d; }catch(e){ return d; } };
const keep=(k,v)=>{ try{ localStorage.setItem(k, JSON.stringify(v)); }catch(e){} };
const cap=(t)=>t ? t[0].toUpperCase()+t.slice(1) : t;

export default {
 components:{ MapLegend },
 setup(){
  const canvas=ref(null), sel=ref(null), legend=ref(!!read("nta.map.legend",false)), said=ref("");
  const layers=reactive({zone:true,hull:true,army:true,go:true,lv:true,edge:true,site:true,...read("nta.map.layers",{})});
  const dig=ref({state:"idle"}), digMsg=ref("");
  // the path the PLAYER draws (cell indices, in order) and whether it changed since it was evaluated
  const drawing=ref(false), route=ref([]), routeDirty=ref(false), fortSel=ref([]), hint=ref("");
  // What past evaluations learned about cells. Kept when the drawing is cleared or cancelled,
  // so the player can redraw with them in view; cleared only on request.
  const marks=ref(read(keyOf("nta.digMarks"),{})||{}); let lastEval=0;
  const b0=Number(read("nta.digBuffer",2)); const digBuffer=ref(b0>=0&&b0<=6 ? b0 : 2);
  const kinds=new Map(), gain=new Map();   // gain: cells a fort may stand on -> rich cells it would serve
  const map=new TerrMap({ layers, get sel(){ return sel.value; }, get route(){ return route.value; }, get marks(){ return marks.value; },
   get draftForts(){ const d=dig.value.draft; return d && d.state==="forts_proposed" && !routeDirty.value ? fortSel.value : []; },
   get dig(){ return ["preview","active","waiting","previewing"].includes(dig.value.state) ? dig.value : null; },
   now:()=>Date.now()/1000 }, landOf, tip);
  const kindOf=(i)=>kinds.get(i)||"trống";
  const landText=(i)=>{ const l=landOf(i%MW,Math.floor(i/MW)); return !l ? "" : l.block ? "địa hình không đi được" : l.lv ? "ô "+l.kind+" cấp "+l.lv : ""; };
  function markText(i){ const m=marks.value[i]; if(!m) return "";
   return m.k==="hard" ? "chưa đánh nổi"+(m.loss!=null ? ", tổn thất khoảng "+Math.round(m.loss)+"%" : "") : (ERR_WHY[m.why]||m.why); }
  function tip(i){ const t=map.d.troops[i];
   return [cell(i)+" "+kindOf(i), landText(i), t ? t.armies.length+" đội, "+t.pawns+" lính" : "", markText(i)].filter(Boolean).join(", "); }

  function feed(){
   const s=live.state, f=live.forts; if(!s||!f) return;
   const troops={}; live.armies.forEach(a=>{ const i=a.index|0; if(!i) return;
    const t=troops[i]||(troops[i]={x:i%MW,y:Math.floor(i/MW),armies:[],pawns:0,state:0}), n=(a.pawns||[]).length;
    t.armies.push({uid:a.uid,name:a.name||"?",pawns:n,state:Number(a.state)||0,label:a.state_label||""}); t.pawns+=n;
    t.state= t.state===2||Number(a.state)===2 ? 2 : Math.max(t.state, Number(a.state)===1 ? 1 : 0); });
   const act=alive() ? live.act : null;
   const nameOf=(u)=>(live.armies.find(a=>String(a.uid)===String(u))||{}).name||"?";
   const marches=Object.entries((act&&act.marches)||{}).map(([uid,m])=>{ const l=m.ends_at-live.now+(m.later_s||0);
    return {...m, uid, name:nameOf(uid), left:l>0 ? dur(l) : ""}; });
   const d={ main:s.main_city_index||0, own:f.owned_cells||[], enemy:f.enemy_cells||[], enemyCities:f.enemy_cities||[],
    ally:f.ally_cells||[], allyCities:f.ally_cities||[], frontier:f.frontier||[], sites:f.recommendations||[], forts:f.forts||[],
    res:(f.own_buildings||[]).filter(b=>b[2]>=3&&b[2]<=5),   // farms/mills/quarries, not forts
    sitesRes:f.res_sites||[],
    building:[...(f.building||[]),...(f.res_building||[])], pending:[...(f.pending||[]),...(f.res_pending||[])], troops, marches, rally:act&&act.rally };
   gain.clear(); (f.fort_zone||[]).forEach(([x,y],n)=>gain.set(y*MW+x, (f.fort_rich||[])[n]||0));
   kinds.clear(); const put=(x,y,t)=>{ const k=y*MW+x; if(!kinds.has(k)) kinds.set(k,t); };
   const mx=d.main%MW, my=Math.floor(d.main/MW); [[mx,my],[mx+1,my],[mx,my+1],[mx+1,my+1]].forEach(([x,y])=>put(x,y,"thành chính"));
   d.forts.forEach(([x,y])=>put(x,y,"Cứ Điểm")); d.res.forEach(([x,y,t])=>put(x,y,RES_NAME[t]));
   d.building.forEach(b=>put(b.x,b.y,cityName(b.id)+" đang xây")); d.pending.forEach(b=>put(b.x,b.y,cityName(b.id)+" chờ xây"));
   d.own.forEach(([x,y])=>put(x,y,"đã chiếm")); d.enemy.forEach(([x,y])=>put(x,y,"địch")); d.ally.forEach(([x,y])=>put(x,y,"đồng minh"));
   d.frontier.forEach(([x,y])=>put(x,y,"biên giới trống"));
   map.setData(d);
  }
  watch(()=>[live.state,live.forts,live.armies,live.act], feed);
  watch(()=>[live.now,live.land,sel.value,route.value,marks.value,fortSel.value,dig.value], ()=>map.paint());
  watch(layers, ()=>{ keep("nta.map.layers",{...layers}); map.paint(); });
  watch(legend, v=>keep("nta.map.legend",v));

  // ---- dig plan (agent side) ----------------------------------------------------
  function mergeEval(d){
   if(!d || !d.evaluated_at || d.evaluated_at===lastEval) return;
   lastEval=d.evaluated_at; const m={...marks.value}, ix=(p)=>p[1]*MW+p[0];
   (d.route||[]).forEach(i=>{ delete m[i]; });
   (d.errors||[]).forEach(e=>{ m[ix(e.xy)]={k:"err", why:e.why}; });
   (d.hard||[]).forEach((h,n)=>{ const l=(d.hard_loss||[])[n]; m[ix(h)]={k:"hard", loss:l==null?null:l}; });
   marks.value=m; keep(keyOf("nta.digMarks"),m); }
  function clearMarks(){ marks.value={}; keep(keyOf("nta.digMarks"),{}); }
  async function loadDig(){ const g=await getJSON("/api/dig"); if(!g) return; dig.value=g;
   if(g.draft){ mergeEval(g.draft);
    if(!route.value.length && !drawing.value) route.value=(g.draft.route||[]).slice();
    if(!g.pending) fortSel.value=(g.draft.fort_idx||[]).slice(); }
   else if(!g.pending && route.value.length && !drawing.value && !routeDirty.value) route.value=[]; }
  async function digCmd(op, body){ const r=await postJSON("/api/dig/"+op, body||{});
   if(r && r.ok){ dig.value=r; digMsg.value=""; } else digMsg.value=(r&&r.error)||"Không gửi được lệnh"; }
  const buffer=()=>{ const b=Math.max(0,Math.min(6,parseInt(digBuffer.value)||0)); keep("nta.digBuffer",b); return b; };
  function digHere(){ digCmd("request",{index:sel.value, buffer:buffer()}); sel.value=null; }
  function startDraw(){ drawing.value=true; sel.value=null; }
  function stopDraw(){ drawing.value=false; }
  function undoCell(){ route.value=route.value.slice(0,-1); routeDirty.value=true; }
  function clearRoute(){ route.value=[]; routeDirty.value=true; }
  async function evaluateRoute(){ if(!route.value.length) return;
   await digCmd("evaluate",{path:route.value, buffer:buffer()}); routeDirty.value=false; drawing.value=false; }
  function editSuggestion(){ route.value=(dig.value.path||[]).map(([x,y])=>y*MW+x); routeDirty.value=true; evaluateRoute(); }
  const confirmPath=()=>digCmd("confirm_path"), digConfirm=()=>digCmd("confirm"), digCancel=()=>digCmd("cancel"),
   digDismiss=()=>digCmd("dismiss"), digReplan=()=>digCmd("replan");
  async function cancelDraft(){   // drop the drawing and its plan, but KEEP the marks it produced
   await digCmd("cancel_draft"); route.value=[]; routeDirty.value=false; drawing.value=false; fortSel.value=[]; }

  // ---- drawing: hold the left button and drag; back over the previous cell erases it -----------
  let painting=false, last=null, panFrom=null, moved=0;
  const mine=(i)=>map.own.has(i)||map.ally.has(i);   // a cell touching an ally's land can be attacked too
  function begin(i){ const r=route.value, p=r.indexOf(i); hint.value="";
   if(p>=0){ if(p<r.length-1){ route.value=r.slice(0,p+1); routeDirty.value=true; } }      // cut and redraw from here
   else if(mine(i)){ if(r.length) return false; }
   else { if(!(r.length ? near4(i).includes(r[r.length-1]) : near4(i).some(mine))) return false; route.value=[...r,i]; routeDirty.value=true; }
   last=i; return true; }
  function drag(i){ let g=0; while(last!==i && g++<60){
   const lx=last%MW, ly=Math.floor(last/MW), dx=i%MW-lx, dy=Math.floor(i/MW)-ly;
   const n=Math.abs(dx)>=Math.abs(dy) ? last+Math.sign(dx) : last+Math.sign(dy)*MW, r=route.value;
   if(r.length>1 && n===r[r.length-2]){ route.value=r.slice(0,-1); routeDirty.value=true; }
   else if(!r.includes(n) && !mine(n) && r.length<300){ route.value=[...r,n]; routeDirty.value=true; }
   last=n; } }
  function onDown(e){ const q=map.at(e), c=map.cell(q); try{ e.currentTarget.setPointerCapture(e.pointerId); }catch(x){}
   if(drawing.value && e.button===0 && !e.shiftKey){
    if(c!=null && begin(c)) painting=true; else hint.value="Bắt đầu kéo từ đất của bạn, đất đồng minh, hoặc ô cuối của đường đang vẽ."; return; }
   panFrom=q; moved=0; }
  function onMove(e){ const q=map.at(e), c=map.cell(q); map.ptr=q;
   if(painting){ if(c!=null) drag(c); }
   else if(panFrom){ const a=q[0]-panFrom[0], b=q[1]-panFrom[1]; moved+=Math.abs(a)+Math.abs(b); panFrom=q; map.pan(a,b); }
   map.hover=c; map.paint(); }
  function onUp(e){ if(painting){ painting=false; return; }
   const c=map.cell(map.at(e)); if(panFrom && moved<4 && e.button===0 && c!=null){
    const d=dig.value.draft;
    if(d && d.state==="forts_proposed" && !drawing.value && (d.route||[]).includes(c)){
     fortSel.value= fortSel.value.includes(c) ? fortSel.value.filter(i=>i!==c) : [...fortSel.value,c]; digCmd("set_forts",{forts:fortSel.value}); }
    else sel.value=c; }
   panFrom=null; }
  function onLeave(){ map.hover=null; map.ptr=null; map.paint(); }

  // ---- side column --------------------------------------------------------------
  const F=computed(()=>live.forts||{});
  const sites=computed(()=>F.value.recommendations||[]);
  const min=(v)=>String(Math.round(v*10)/10).replace(".",",");
  const levels=(p)=>list(Object.entries(p.levels||{}).map(([l,n])=>n+" ô cấp "+l));
  function goSite(p){ layers.site=true; sel.value=p.index; map.center(p.x,p.y,20); }
  const act=computed(()=>alive() ? live.act : null);
  const rally=computed(()=>act.value&&act.value.rally);
  const rallyLand=computed(()=>rally.value ? landText(rally.value.xy[1]*MW+rally.value.xy[0]) : "");
  const rallyLv=computed(()=>{ const l=rally.value&&landOf(rally.value.xy[0],rally.value.xy[1]); return l ? l.lv : 0; });
  const mates=computed(()=>(rally.value ? rally.value.members : []).map(m=>{ const s=m.left_s==null ? null : m.left_s-(live.now-live.act.updated_at);
   return { uid:m.uid, name:m.name, here:m.arrived, text: m.fighting ? "Đang đánh" : m.arrived ? "Đã tới" : m.busy ? "Đang đánh ô khác" : s==null ? "Chưa xuất phát" : s>0 ? "Còn "+dur(s) : "Sắp tới" }; }));
  const teams=computed(()=>live.armies.map(a=>({ uid:a.uid, name:a.name||a.uid, index:a.index, ...doing(a, act.value, live.now, rallyLv.value) })));
  function goTeam(t){ const p=layers.go && map.tips[t.uid]; if(p) map.center((p[0]-map.ox)/map.scale-.5, MW-.5-(p[1]-map.oy)/map.scale, 26);
   else map.center(t.index%MW, Math.floor(t.index/MW), 26); }
  const goCell=(p)=>map.center(p[0],p[1],26);
  // steps to the 2x2 main city; within 6 armies are already fast
  const cityGap=(i)=>{ const m=(live.state||{}).main_city_index||0, d=(a,b)=>Math.max(b-a,0,a-b-1); return m ? d(i%MW,m%MW)+d(Math.floor(i/MW),Math.floor(m/MW)) : 99; };
  const pop=computed(()=>{ const i=sel.value; if(i==null) return null; void live.forts; void live.armies;
   const k=kindOf(i), l=landOf(i%MW,Math.floor(i/MW)), t=map.d.troops[i], r=rally.value, v=act.value && (act.value.cells||{})[i];
   let title="", why="";
   if(r && r.cell===i){ const late=r.members.filter(m=>!m.arrived).map(m=>m.name); title="Agent đang nhắm ô này";
    why="Phải "+r.members.length+" đội cùng đánh mới sạch. "+(late.length ? "Đang đợi "+list(late)+"." : "Các đội đã tới đủ."); }
   else if(k==="biên giới trống" && act.value){ title="Vì sao chưa đánh"; why=whyCell(v,l,((live.profile||{}).occupy||{}).max_loss); }
   return { at:cell(i), res:offer(F.value,i,MW,(live.state||{}).builds,nm), low:k==="đã chiếm" ? tooLow(l) : "", stop:stoppable(F.value,i), kind:[cap(k),landText(i)].filter(Boolean).join(", ")+".", armies:t ? t.armies : [], title, why, mark:markText(i),
    near:cityGap(i)<=6, fort:gain.has(i) && !stoppable(F.value,i), gain:gain.get(i), rank:sites.value.findIndex(s=>s.index===i)+1, site:sites.value.find(s=>s.index===i), capped:F.value.fort_cap>0 && F.value.fort_count>=F.value.fort_cap,
    dig:(k==="trống"||k==="biên giới trống") && !(l&&l.block) }; });
  async function buildFort(){ const i=sel.value, r=await postJSON("/api/forts/build",{index:i});
   said.value=(r&&r.ok) ? "Đã gửi lệnh xây Cứ Điểm tại "+cell(i)+"." : ((r&&r.error)||"Không gửi được lệnh"); sel.value=null; refresh.forts();
   setTimeout(()=>{ said.value=""; },6000); }
  // farm / sawmill / quarry, and stopping whatever is being built on the map
  const nm=(id)=>((live.profile||{}).names||{})[String(id)]||"Công trình "+id;
  const resCounts=computed(()=>counts(F.value)), sure=ref(null);
  watch(sel,()=>{ sure.value=null; });
  const waitText=(r)=>waiting(F.value,r,(live.state||{}).builds,nm);
  function say(t){ said.value=t; setTimeout(()=>{ if(said.value===t) said.value=""; },6000); refresh.forts(); }
  async function orderRes(o){ const i=sel.value, r=await postJSON("/api/city/build",{index:i});
   say(r&&r.ok ? o.name+" tại "+cell(i)+" đã vào hàng chờ." : ((r&&r.error)||"Không gửi được lệnh")); if(r&&r.ok) sel.value=null; }
  async function stopCity(){ const i=sel.value, r=await postJSON("/api/city/cancel",{index:i});
   say(r&&r.ok ? (r.sent ? "Đã gửi lệnh hủy xây tại " : "Đã bỏ khỏi hàng chờ: ")+cell(i)+"." : ((r&&r.error)||"Không gửi được lệnh")); if(r&&r.ok) sel.value=null; }
  const fortLeft=(b)=>{ const s=(b.surplus_s||0)-(live.now-(F.value.scanned_at||live.now)); return s>0 ? "còn "+dur(s) : "sắp xong"; };
  const draftErrors=computed(()=>(dig.value.draft&&dig.value.draft.errors)||[]);
  const markCount=computed(()=>Object.keys(marks.value).length);
  let timer=null;
  onMounted(()=>{ map.attach(canvas.value); feed(); loadDig(); timer=setInterval(loadDig,4000); });
  onUnmounted(()=>{ clearInterval(timer); map.detach(); });
  return { canvas, map, sel, layers, LAYERS, legend, said, dig, digMsg, drawing, route, routeDirty, hint, digBuffer, markCount, clearMarks,
   digHere, startDraw, stopDraw, undoCell, clearRoute, evaluateRoute, editSuggestion, confirmPath, digConfirm, digCancel, digDismiss,
   digReplan, cancelDraft, draftErrors, onDown, onMove, onUp, onLeave, F, rally, rallyLand, mates, teams, goTeam, goCell, pop, buildFort, resCounts, sure, waitText, orderRes, stopCity, cityName,
   fortLeft, sites, min, levels, goSite, DIG_STATE, DIG_REASON, ERR_WHY, DRAFT_STATE, xy, dur, num };
 },
 template:`<div class="col" style="gap:14px">
  <div class="row apart"><h1>Lãnh thổ</h1><div class="row tight"><button @click="map.zoom(1.25)">Phóng to</button><button @click="map.zoom(.8)">Thu nhỏ</button>
   <button @click="map.fit()">Vừa khung</button><button @click="map.home()">Về thành chính</button>
   <button v-if="!drawing" class="go" @click="startDraw">Vẽ đường dig</button><button v-else @click="stopDraw">Dừng vẽ</button></div></div>
  <div class="row" role="group" aria-label="Lớp hiển thị" style="gap:6px 18px"><b>Hiện</b>
   <label v-for="[k,t] in LAYERS" :key="k" class="row tight" style="min-height:36px"><input type="checkbox" v-model="layers[k]">{{ t }}</label></div>
  <div class="split" style="gap:16px">
   <div style="flex:999 1 640px;min-width:0">
    <canvas ref="canvas" class="terrmap" role="img" aria-label="Bản đồ lãnh thổ quanh thành chính" :style="{cursor:drawing?'crosshair':'grab'}"
     @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointerleave="onLeave" @contextmenu.prevent></canvas>
    <p class="mu" style="margin-top:8px">Kéo để di chuyển, cuộn để phóng to, bấm vào ô để xem và ra lệnh.</p>
    <section class="pn" style="padding:8px 20px;margin-top:12px"><button class="bare" @click="legend=!legend" :aria-expanded="legend"><b>{{ legend ? "Thu gọn chú giải" : "Mở chú giải" }}</b></button><MapLegend v-if="legend"/></section></div>
   <div class="col" style="flex:1 1 340px">
    <p v-if="said" role="status" class="note">{{ said }}</p>
    <section v-if="pop" class="pn act col" style="gap:8px"><div class="row apart keep"><h2>Ô {{ pop.at }}</h2><button class="sm" @click="sel=null">Đóng</button></div>
     <p>{{ pop.kind }}</p><span v-for="a in pop.armies" :key="a.uid">{{ a.name }}: {{ a.pawns }} lính, {{ a.label }}</span>
     <p v-if="pop.title"><b>{{ pop.title }}</b><br><span class="mu">{{ pop.why }}</span></p>
     <p v-if="pop.mark" class="mu">Lần đánh giá dig gần nhất: {{ pop.mark }}.</p>
     <template v-if="pop.fort">
      <p v-if="pop.site"><b>Gợi ý Cứ Điểm số {{ pop.rank }}, mở hướng {{ pop.site.side }}</b><br><span class="mu">Đưa {{ (pop.site.rich||[]).length }} ô giàu đang tô cam gần hơn trung bình {{ min(pop.site.nearer) }} ô: {{ levels(pop.site) }}. Cách thành hoặc Cứ Điểm gần nhất {{ pop.site.gap }} ô.</span></p>
      <p v-else-if="!pop.capped" class="mu">{{ pop.gain ? "Xây Cứ Điểm ở đây đưa "+pop.gain+" ô giàu gần hơn." : "Xây Cứ Điểm ở đây không đưa ô giàu nào gần hơn." }}</p>
      <p v-if="pop.near && !pop.capped" class="mu">Ô này trong vùng 6 ô quanh thành, nơi quân đã đi nhanh sẵn. Cứ Điểm ở đây chủ yếu để nối tuyến và hồi máu.</p>
      <p v-if="pop.capped" class="warn">Đã đủ số Cứ Điểm.</p><button v-else class="go" @click="buildFort">Xây Cứ Điểm ở đây</button></template>
     <p v-if="pop.low" class="mu">{{ pop.low }}</p>
     <template v-if="pop.res"><p><b>{{ pop.res.name }}</b><br><span class="mu">{{ pop.res.gain }}. Tốn {{ pop.res.cost }}. Đã dùng {{ pop.res.used }} trên {{ pop.res.cap }} suất.</span></p>
      <p v-if="pop.res.need.length && !pop.res.full" class="warn">Còn thiếu {{ pop.res.need.join(", ") }}. Vẫn đặt xây được, agent sẽ nâng trước.</p>
      <p v-if="pop.res.full" class="warn">Đã đủ số {{ pop.res.name }}.</p><button v-else @click="orderRes(pop.res)">Xây {{ pop.res.name }} ở đây</button></template>
     <template v-if="pop.stop"><button v-if="!pop.stop.running" @click="stopCity">Bỏ {{ pop.stop.name }} khỏi hàng chờ</button>
      <button v-else-if="!sure" class="no" @click="sure=true">Hủy xây {{ pop.stop.name }}</button>
      <template v-else><p class="warn">Hủy xây {{ pop.stop.name }}? Game không trả lại chi phí.</p><div class="row tight"><button class="no" @click="stopCity">Hủy xây</button><button @click="sure=null">Giữ lại</button></div></template></template>
     <template v-if="pop.dig"><button @click="digHere">Gợi ý đường tới đây</button>
      <label class="row tight">Cách địch ít nhất <input type="number" min="0" max="6" v-model="digBuffer" style="width:72px"> ô</label></template></section>
    <section v-if="drawing || route.length || dig.draft || markCount" class="pn act col digcard" style="gap:10px">
     <div class="row apart"><h2>Bản vẽ đường dig: {{ route.length }} ô</h2>
      <span class="mu">{{ dig.pending ? "Chờ agent xử lý" : routeDirty ? "Đã sửa, cần đánh giá lại" : dig.draft ? (DRAFT_STATE[dig.draft.state]||dig.draft.state) : "Chưa đánh giá" }}</span></div>
     <p v-if="drawing" class="mu">Giữ chuột trái và kéo qua từng ô, bắt đầu từ đất của bạn hoặc ô kề đất đồng minh. Kéo ngược để xóa. Nhấn vào ô giữa đường rồi kéo để vẽ lại từ đó. Giữ Shift hoặc chuột phải rồi kéo để di chuyển bản đồ.</p>
     <p v-if="hint" role="status" class="warn">{{ hint }}</p>
     <template v-if="dig.draft && !routeDirty && dig.draft.state!=='failed'">
      <p>{{ dig.draft.cells }} ô, ước tính {{ dur(dig.draft.total_s) }}<template v-if="dig.draft.stamina">, khoảng {{ dig.draft.stamina }} thể lực</template><template v-if="(dig.draft.forts||[]).length">, {{ dig.draft.forts.length }} Cứ Điểm</template>.<span v-if="dig.draft.rough" class="mu"> Ước lượng thô vì mô phỏng không sẵn sàng.</span></p>
      <p v-if="(dig.draft.group||[]).length" class="mu">Đánh giá theo thứ tự vào trận: {{ dig.draft.group.map(g=>g.name+" ("+g.pawns+" lính)").join(", ") }}. Đổi thứ tự ở trang Quân đội.</p>
      <p v-if="(dig.draft.hard||[]).length" class="warn">Chưa đánh nổi {{ dig.draft.hard.length }} ô: {{ dig.draft.hard.slice(0,6).map(xy).join(" ") }}<template v-if="dig.draft.hard.length>6"> và thêm nữa</template>.
       <template v-if="dig.draft.need_loss!=null"> Cho phép tổn thất từ {{ Math.ceil(dig.draft.need_loss) }}% thì đánh được, hiện đang là {{ dig.draft.max_loss||0 }}%.</template> Bạn vẫn có thể xác nhận: agent sẽ chờ ở ô đó, không đi đường khác.</p>
      <p v-if="draftErrors.length" class="bad">{{ draftErrors.slice(0,6).map(e=>xy(e.xy)+" "+(ERR_WHY[e.why]||e.why)).join(", ") }}<template v-if="draftErrors.length>6"> và {{ draftErrors.length-6 }} ô nữa</template>.</p>
      <p v-if="dig.draft.state==='forts_proposed' && !(dig.draft.forts||[]).length" class="mu">Không có Cứ Điểm nào: đường ngắn hoặc đã gần Cứ Điểm hay thành.</p></template>
     <div class="row tight"><label class="row tight">Cách địch ít nhất <input type="number" min="0" max="6" v-model="digBuffer" style="width:72px"> ô</label>
      <template v-if="drawing"><button :disabled="!route.length" @click="undoCell">Lùi 1 ô</button><button :disabled="!route.length" @click="clearRoute">Xóa đường</button></template>
      <button v-else-if="route.length || dig.draft" @click="startDraw">Chỉnh sửa đường</button>
      <button :class="{go:routeDirty||!dig.draft}" :disabled="!route.length||dig.pending" @click="evaluateRoute">Đánh giá đường</button>
      <button v-if="dig.draft && dig.draft.state==='evaluated' && !routeDirty && !draftErrors.length && dig.draft.cells && !dig.pending" class="go" @click="confirmPath">Xác nhận đường, đề xuất Cứ Điểm</button>
      <button v-if="dig.draft && dig.draft.state==='forts_proposed' && !routeDirty && !dig.pending" class="go" @click="digConfirm">Xác nhận kế hoạch dig</button>
      <button v-if="dig.draft || route.length" @click="cancelDraft">Hủy bản vẽ, giữ ký hiệu</button>
      <button v-if="markCount" @click="clearMarks">Xóa {{ markCount }} ký hiệu</button></div>
     <p v-if="digMsg" class="bad">{{ digMsg }}</p></section>
    <section v-if="dig.state && dig.state!=='idle'" class="pn act col digcard" style="gap:10px">
     <div><h2>Dig tới {{ xy(dig.target_xy) }}</h2><span class="mu">{{ DIG_STATE[dig.state]||dig.state }}<template v-if="dig.pending && !dig.cancel_pending">, chờ agent xử lý (agent phải đang chạy)</template></span></div>
     <p v-if="dig.cells!=null && ['preview','active','waiting'].includes(dig.state)">{{ dig.cells }} ô, ước tính {{ dur(dig.total_s) }}<template v-if="(dig.forts||[]).length">, {{ dig.forts.length }} Cứ Điểm dự kiến</template><template v-if="dig.stamina">, khoảng {{ dig.stamina }} thể lực</template>. <span class="mu">Chưa tính thời gian chờ thể lực và hồi máu.<template v-if="dig.rough"> Ước lượng thô vì mô phỏng không sẵn sàng.</template></span></p>
     <p v-if="(dig.retargets||[]).length" class="warn">Đích cũ bị chiếm, đã đổi sang ô gần nhất.</p>
     <p v-if="dig.reason && dig.reason!=='ok' && DIG_REASON[dig.reason]" class="warn">{{ DIG_REASON[dig.reason] }}<template v-if="dig.reason==='blocked_by_hard' && dig.need_loss!=null"> Cho phép tổn thất từ {{ Math.ceil(dig.need_loss) }}% (hiện {{ dig.max_loss||0 }}%) thì dig được ngay.</template></p>
     <div class="row tight"><button v-if="dig.state==='preview' && dig.cells && !dig.pending && ['ok','blocked_by_hard'].includes(dig.reason)" class="go" @click="digConfirm">Xác nhận dig</button>
      <button v-if="dig.state==='preview' && dig.cells && !dig.pending" @click="editSuggestion">Sửa đường này</button>
      <button v-if="['preview','active','waiting','failed'].includes(dig.state)" :disabled="dig.pending" @click="digReplan">{{ dig.mode==='drawn' ? "Đánh giá lại" : "Tìm đường khác" }}</button>
      <button v-if="['preview','previewing','active','waiting'].includes(dig.state)" @click="digCancel">Hủy mục tiêu</button>
      <button v-if="['done','cancelled','failed'].includes(dig.state)" :disabled="dig.pending" @click="digDismiss">Đóng</button></div></section>
    <section v-if="rally" class="pn"><button class="bare" @click="goCell(rally.xy)"><b style="font-size:17px">{{ rally.fighting ? "Đang đánh ô" : "Hội quân đánh ô" }} {{ xy(rally.xy) }}</b><br><span class="mu">{{ rallyLand ? rallyLand[0].toUpperCase()+rallyLand.slice(1)+". " : "" }}Bấm để xem trên bản đồ.</span></button>
     <div v-for="m in mates" :key="m.uid" class="li row apart" style="padding:7px 0"><span>{{ m.name }}</span><span :class="m.here?'good':'mu'">{{ m.text }}</span></div></section>
    <section class="pn"><h2 style="margin-bottom:6px">Các đội</h2>
     <button v-for="t in teams" :key="t.uid" class="bare li" @click="goTeam(t)" style="display:flex;gap:12px;border-top:1px solid var(--border);border-radius:0;padding:7px 0;align-items:baseline">
      <b style="flex:0 0 56px">{{ t.name }}</b><span style="flex:1;min-width:0;font-weight:400">{{ t.text }}</span><span class="mu">{{ t.left }}</span></button>
     <p v-if="!teams.length" class="mu">Chưa có đội nào.</p></section>
    <section class="pn"><div class="row apart" style="margin-bottom:8px"><h2>Cứ Điểm</h2><span class="mu">{{ F.fort_count||0 }} trên {{ F.fort_cap||"?" }}, {{ num(F.owned_count) }} ô đã chiếm</span></div>
     <div class="row tight"><button v-for="f in (F.forts||[])" :key="f.join()" class="sm" @click="goCell(f)">{{ xy(f) }}</button></div>
     <p v-if="(F.building||[]).length" style="margin-top:10px">Đang xây: {{ F.building.map(b=>xy([b.x,b.y])+" "+fortLeft(b)).join(", ") }}.</p>
     <p v-if="(F.pending||[]).length" style="margin-top:10px">Chờ xây: {{ F.pending.map(b=>xy([b.x,b.y])).join(", ") }}. <span class="mu">Ưu tiên hơn công trình khác, xây khi đủ tài nguyên.</span></p>
     <p v-if="F.fort_cap && F.fort_count>=F.fort_cap" class="mu" style="margin-top:10px">Đã đủ số Cứ Điểm.</p>
     <template v-else-if="sites.length"><h3 style="margin:14px 0 4px">Nên xây tiếp ở đâu</h3>
      <button v-for="(p,n) in sites" :key="p.index" class="bare li" @click="goSite(p)" style="display:flex;gap:12px;border-top:1px solid var(--border);border-radius:0;padding:7px 0;align-items:baseline">
       <b>{{ n+1 }}</b><b style="flex:0 0 84px;white-space:nowrap">{{ xy([p.x,p.y]) }}</b><span style="flex:1;min-width:0;font-weight:400">Hướng {{ p.side }}, {{ (p.rich||[]).length }} ô giàu gần hơn {{ min(p.nearer) }} ô</span></button>
      <p class="mu" style="margin-top:8px">Ô giàu là ô cấp 3 trở lên mà lãnh thổ có thể lan tới trong 6 lớp ô nữa. Mỗi hướng gợi ý một ô.</p></template>
     <p v-else class="mu" style="margin-top:10px">Chưa có hướng nào đủ đất giàu để đáng một Cứ Điểm mới. Bấm vào ô trống của bạn nếu vẫn muốn xây.</p></section>
    <section v-if="resCounts.length" class="pn"><h2 style="margin-bottom:4px">Công trình tài nguyên</h2>
     <div v-for="k in resCounts" :key="k.id" class="li row apart" style="padding:7px 0"><span>{{ k.name }}</span><span class="mu">{{ k.text }}</span></div>
     <button v-for="b in (F.res_building||[])" :key="b.index" class="bare li" @click="goCell([b.x,b.y]);sel=b.index" style="padding:7px 0">{{ cityName(b.id) }} {{ xy([b.x,b.y]) }}: <span class="mu">đang xây, {{ fortLeft(b) }}</span></button>
     <button v-for="b in (F.res_pending||[])" :key="b.index" class="bare li" @click="goCell([b.x,b.y]);sel=b.index" style="padding:7px 0">{{ cityName(b.id) }} {{ xy([b.x,b.y]) }}: <span class="mu">{{ waitText(b) }}</span></button>
     <p class="mu" style="margin-top:8px">Bấm ô ruộng, rừng hoặc đá từ cấp 2 của bạn để xây.</p></section>
   </div></div></div>`
};
