import { getJSON, postJSON, usePolling } from "../api.js";
const { ref } = window.Vue;
export default {
 setup(){
  const ds=ref([]); const gold=ref(0);
  usePolling(async ()=>{
   ds.value=(await getJSON("/api/decisions"))||[];
   const s=await getJSON("/api/state"); gold.value=(s&&s.ok&&s.resources&&s.resources.gold)||0;
  },2000);
  const sending=ref({});
  const skey=(d,o)=> d.track+":"+d.lv+":"+(o?o.ceri_id:"reroll");
  // The first reroll (reset_count 0) is free; later ones cost RESET_STUDY_SLOT_GOLD
  // (engine constant = 50 gold). Gold is the USER's currency (fixed: it used to read
  // player.gold = 0, which blocked every paid reroll).
  const REROLL_GOLD=50;
  const canReroll=(d)=> (d.reset_count||0)===0 || gold.value>=REROLL_GOLD;
  async function act(d, o){
   const key=skey(d,o);
   sending.value={...sending.value,[key]:true};
   const cmd=o? {action:"select",track:d.track,lv:d.lv,ceri_id:o.ceri_id}
             : {action:"reroll",track:d.track,lv:d.lv};
   await postJSON("/api/command", cmd);
  }
  const TRACK={pawn:"Binh chủng",equip:"Trang bị",policy:"Chính sách"};
  const tname=(t)=> TRACK[t]||t;
  return { ds, act, sending, skey, canReroll, tname, gold, REROLL_GOLD };
 },
 template:`<section class="pn col" style="gap:12px"><h2>Chờ bạn quyết định</h2>
  <p v-if="!ds.length" class="mu">Không có gì chờ bạn.</p>
  <div v-for="d in ds" :key="d.track+d.lv" class="col" style="gap:12px"><p>{{ tname(d.track) }}, cấp {{ d.lv }}. Chọn 1 trong {{ (d.options||[]).length }}:</p>
   <div v-for="o in (d.options||[])" :key="o.ceri_id" class="row keep" style="align-items:flex-start">
    <button :disabled="sending[skey(d,o)]" @click="act(d,o)" style="flex:0 0 136px">{{ sending[skey(d,o)] ? "Đã gửi…" : o.name }}</button>
    <span class="mu">{{ o.desc }}</span></div>
   <div class="row"><button :disabled="sending[skey(d,null)]||!canReroll(d)" @click="act(d,null)">{{ sending[skey(d,null)] ? "Đã gửi…" : "Đổi lựa chọn khác, "+(d.reset_count ? "tốn "+REROLL_GOLD+" vàng" : "miễn phí") }}</button>
    <span class="mu">Đang có {{ gold }} vàng</span></div></div></section>`
};
