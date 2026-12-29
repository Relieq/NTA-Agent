import { getJSON, usePolling } from "../api.js";
import { live } from "../live.js";
import { cell, dur, agoText, num } from "../words.js";
import { storageView } from "../storageview.js";
const { ref, computed } = window.Vue;
export default {
 setup(){
  const rejected=ref([]);   // the server's refusals of the agent's builds (#82), so a silent stall is visible
  usePolling(async ()=>{ const r=await getJSON("/api/build/rejections"); if(Array.isArray(r)) rejected.value=r; },10000);
  const S=computed(()=>live.state||{}), nm=(id)=>((live.profile||{}).names||{})[String(id)]||"Công trình "+id;
  // absolute endAt ticks down; surplusTime is what the game last said
  const queue=computed(()=>(S.value.build_queue||[]).map(b=>({ name:nm(b.id), lv:b.lv, left:b.endAt ? b.endAt/1000-live.now : (b.surplusTime||0)/1000 })));
  const store=computed(()=>storageView(S.value.storage, live.now, { nm, num, dur }));
  return { live, S, queue, rejected, nm, cell, dur, agoText, store };
 },
 template:`<div class="col big">
  <section class="pn"><h2 style="margin-bottom:8px">Hàng đợi xây ({{ queue.length }}/{{ S.build_queue_slots||0 }})</h2>
   <div v-for="(b,i) in queue" :key="i" class="li"><b>{{ b.name }} lên cấp {{ b.lv }}</b><br><span class="mu">{{ b.left>0 ? "Còn "+dur(b.left) : "Sắp xong" }}</span></div>
   <div v-if="queue.length<(S.build_queue_slots||0)" class="li mu">Còn trống {{ S.build_queue_slots-queue.length }} chỗ</div>
   <p v-if="S.main_city_index" class="mu end" style="padding-top:12px">Thành chính tại {{ cell(S.main_city_index) }}</p></section>
  <section class="pn"><h2 style="margin-bottom:8px">Công trình đã có</h2>
   <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(min(200px,100%),1fr));gap:0 24px"><div v-for="b in (S.builds||[])" :key="b.uid" class="li row apart" style="padding:8px 0"><span>{{ nm(b.id) }}</span><span class="mu">cấp {{ b.lv }}</span></div></div>
   <p v-if="!(S.builds||[]).length" class="mu">Chưa có dữ liệu.</p></section>
  <section class="pn"><h2>Tự nâng kho khi sắp lãng phí</h2>
   <p class="mu" style="margin:4px 0 8px">Agent chỉ nâng kho khi mọi điều kiện dưới đây đều đạt, hoặc khi một công trình hay một lượt nâng lính tốn nhiều hơn sức chứa của kho.</p>
   <p v-if="!store" class="mu li">Chưa có số liệu. Agent phải đang chạy.</p>
   <template v-else><p class="li"><b :class="store.tone">{{ store.head }}</b><template v-if="store.note"><br><span class="mu">{{ store.note }}</span></template></p>
    <div v-for="s in store.stores" :key="s.id" class="li"><div class="row apart"><b>{{ s.title }}</b><span class="mu">{{ s.stock }}</span></div>
     <p class="mu" style="margin:4px 0">{{ s.forecast }}</p>
     <div v-for="c in s.checks" :key="c.text" class="row apart keep" style="padding:2px 0"><span>{{ c.text }}</span><span :class="c.ok?'good':'mu'" style="flex:none">{{ c.ok ? "Đạt" : "Chưa" }}</span></div></div>
    <p class="mu" style="padding-top:8px">{{ store.at }}</p></template></section>
  <section class="pn"><h2>Game từ chối gần đây</h2><p class="mu" style="margin:4px 0 8px">Agent tự đồng bộ lại công trình từ game sau mỗi lần bị từ chối.</p>
   <div v-for="(r,i) in rejected" :key="i" class="li row apart" style="padding:8px 0"><span>{{ r.kind==="construct" ? "Xây" : "Nâng" }} {{ r.name }}<template v-if="r.reason">: {{ r.reason }}</template></span><span class="mu">mã {{ r.ecode }}, {{ agoText(live.now-r.ts) }}</span></div>
   <p v-if="!rejected.length" class="mu li">Không có lần nào.</p></section></div>`
};
