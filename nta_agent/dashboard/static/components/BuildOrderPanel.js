import { getJSON, postJSON } from "../api.js";
import { live } from "../live.js";
const { ref, computed, onMounted } = window.Vue;
export default {
 setup(){
  const rows=ref([]);   // [{id, name, skip}]
  const names=ref({}); const msg=ref(""); const dragId=ref(null);
  async function load(){
   const p=await getJSON("/api/profile"); if(!p){ setTimeout(load,2000); return; }
   names.value=p.names||{};
   const b=p.build||{order:[],skip:[]};
   const skip=new Set((b.skip||[]).map(Number));
   const cat=(p.catalogue||[]).map(c=>c.id);
   const order=(b.order||[]).map(Number).filter(i=>cat.includes(i));
   const ids=order.concat(cat.filter(i=>!order.includes(i)));
   rows.value=ids.map(id=>({id, name:(names.value[id]||("#"+id)), skip:skip.has(id)}));
  }
  onMounted(load);
  const level=(id)=>{ const l=((live.state||{}).builds||[]).filter(b=>b.id===id).map(b=>b.lv); return l.length ? "cấp "+l.join(", ") : "chưa xây"; };
  // a storage that stands is no longer part of the order (it grows by its own rule): not listed,
  // but kept in `rows` so saving does not lose its place or its tick
  const own=(id)=>(id===2002||id===2003) && ((live.state||{}).builds||[]).some(b=>b.id===id);
  const shown=computed(()=>rows.value.filter(r=>!own(r.id)));
  const idxOf=id=>rows.value.findIndex(r=>r.id===id);
  function move(id,dir){ const next=shown.value[shown.value.findIndex(r=>r.id===id)+dir];
   if(!next) return;
   const i=idxOf(id), j=idxOf(next.id);
   const a=[...rows.value]; [a[i],a[j]]=[a[j],a[i]]; rows.value=a; }
  function onDragStart(id){ dragId.value=id; }
  function onDragOver(id,ev){ ev.preventDefault();
   if(dragId.value==null||dragId.value===id) return;
   const from=idxOf(dragId.value), to=idxOf(id);
   const a=[...rows.value]; const [m]=a.splice(from,1); a.splice(to,0,m); rows.value=a; }
  function onDragEnd(){ dragId.value=null; }
  async function save(){
   msg.value="Đang lưu…";
   const order=rows.value.map(r=>r.id);
   const skip=rows.value.filter(r=>r.skip).map(r=>r.id);
   const o=await postJSON("/api/profile",{order,skip});
   msg.value=(o&&o.ok)?"Đã lưu.":((o&&o.error)||"Không lưu được");
   load();
  }
  return { rows, shown, msg, dragId, move, onDragStart, onDragOver, onDragEnd, save, level };
 },
 template:`<section class="pn"><h2>Thứ tự xây</h2><p class="mu" style="margin:4px 0 8px">Kéo thả hoặc bấm mũi tên để đổi ưu tiên. Agent chỉ tự nâng công trình được đánh dấu, từ trên xuống; công trình bỏ dấu thì agent bỏ qua. Kho và Kho Lương đã xây không nằm ở đây: agent chỉ nâng khi cần, xem khung "Tự nâng kho khi sắp lãng phí".</p>
  <div v-for="(r,i) in shown" :key="r.id" draggable="true" class="li row keep grab" :class="{drag:dragId===r.id}" style="padding:5px 0"
   @dragstart="onDragStart(r.id)" @dragover="onDragOver(r.id,$event)" @dragend="onDragEnd">
   <input type="checkbox" :checked="!r.skip" @change="r.skip=!$event.target.checked" :aria-label="'Tự nâng '+r.name">
   <span style="flex:1;min-width:0" :class="{mu:r.skip}">{{ r.name }} <span class="mu">{{ level(r.id) }}</span></span>
   <button class="sm" :disabled="!i" @click="move(r.id,-1)" :aria-label="'Đưa '+r.name+' lên'"><svg width="14" height="14" aria-hidden="true"><path d="M2 9l5-5 5 5" fill="none" stroke="currentColor" stroke-width="2"/></svg></button>
   <button class="sm" :disabled="i===shown.length-1" @click="move(r.id,1)" :aria-label="'Đưa '+r.name+' xuống'"><svg width="14" height="14" aria-hidden="true"><path d="M2 5l5 5 5-5" fill="none" stroke="currentColor" stroke-width="2"/></svg></button></div>
  <div class="row end"><button class="go" :disabled="!rows.length" @click="save">Lưu thứ tự xây</button><span role="status" class="mu">{{ msg }}</span></div></section>`
};
