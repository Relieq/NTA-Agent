import { getJSON, usePolling } from "../api.js";
import { clocks, eventLine, LOG_KINDS } from "../words.js";
const { ref, computed, watch } = window.Vue;
const TONE={"Cảnh báo":"warn","Lỗi":"bad"};
export default {
 setup(){
  const evs=ref([]), kind=ref("Tất cả"), ticks=ref(false);
  async function load(){ const e=await getJSON("/api/events?n=300"+(ticks.value ? "" : "&skip=tick")); if(Array.isArray(e)) evs.value=e.reverse(); }
  usePolling(load,3000); watch(ticks,load);
  const rows=computed(()=>evs.value.map((e,i)=>{ const [k,text]=eventLine(e); return {i, k, text, t:clocks(e.ts), tone:TONE[k]||"mu"}; })
   .filter(r=>kind.value==="Tất cả" || r.k===kind.value));
  return { rows, kind, ticks, KINDS:["Tất cả",...LOG_KINDS] };
 },
 template:`<div class="col" style="gap:20px"><h1>Nhật ký</h1>
  <div class="row tight"><button v-for="k in KINDS" :key="k" class="sm" :class="{sel:k===kind}" :aria-pressed="k===kind" @click="kind=k">{{ k }}</button>
   <label class="row tight" style="margin-left:8px;min-height:44px"><input type="checkbox" v-model="ticks">Hiện cả lượt chạy</label></div>
  <section class="pn"><div v-for="r in rows" :key="r.i" class="li log"><span class="mu" style="flex:0 0 64px">{{ r.t }}</span><span :class="r.tone" style="flex:0 0 84px;font-size:14px">{{ r.k }}</span><span style="flex:1 1 260px;min-width:0">{{ r.text }}</span></div>
   <p v-if="!rows.length" class="mu">Không có sự kiện nào trong 300 sự kiện gần nhất.</p></section></div>`
};
