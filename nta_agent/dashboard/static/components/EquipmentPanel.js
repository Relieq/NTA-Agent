import { getJSON, postJSON, usePolling } from "../api.js";
const { ref } = window.Vue;
export default {
 setup(){
  const ps=ref([]), open=ref(null); const sending=ref({});
  usePolling(async ()=>{ ps.value=(await getJSON("/api/equipment"))||[]; },2000);
  async function equip(p, o){
   const key=p.pawn_id+":"+o.uid; sending.value={...sending.value,[key]:true};
   await postJSON("/api/command",{action:"equip",pawn_id:p.pawn_id,equip_uid:o.uid,
    skin_id:p.skin_id,attack_speed:p.attack_speed});
  }
  return { ps, open, equip, sending };
 },
 template:`<section class="pn"><h2 style="margin-bottom:8px">Trang bị cho từng loại lính</h2>
  <p v-if="!ps.length" class="mu li">Chưa có dữ liệu.</p>
  <div v-for="p in ps" :key="p.pawn_id" class="li"><div class="row apart keep"><span><b>{{ p.pawn_name }}</b><br><span class="mu">Đang đeo: {{ p.current_equip_name||"chưa có" }}</span></span>
    <button class="sm" @click="open=open===p.pawn_id?null:p.pawn_id" :aria-expanded="open===p.pawn_id">{{ open===p.pawn_id ? "Đóng" : "Đổi ("+(p.options||[]).length+")" }}</button></div>
   <template v-if="open===p.pawn_id"><p v-if="p.current_equip_desc" class="mu" style="margin-top:8px">{{ p.current_equip_desc }}</p>
    <div v-for="o in (p.options||[])" :key="o.uid" style="margin-top:12px"><button class="sm" :class="{sel:o.uid===p.current_equip_uid}" :disabled="o.uid===p.current_equip_uid||sending[p.pawn_id+':'+o.uid]" @click="equip(p,o)">{{ sending[p.pawn_id+":"+o.uid] ? "Đã gửi…" : o.name }}</button>
     <span class="mu" style="margin-left:8px">{{ [o.uid===p.current_equip_uid ? "đang đeo" : "", o.exclusive ? "chuyên dụng" : ""].filter(Boolean).join(", ") }}</span>
     <template v-if="(o.lines||[]).length"><div v-for="(l,i) in o.lines" :key="i" class="mu" style="margin-top:4px">{{ l.text }}{{ l.locked ? " (đã khóa)" : "" }}{{ l.smelted ? " (dung luyện)" : "" }}</div></template>
     <div v-else-if="o.desc" class="mu" style="margin-top:4px">{{ o.desc }}</div></div>
    <p v-if="!(p.options||[]).length" class="mu">Không có trang bị phù hợp.</p></template></div></section>`
};
