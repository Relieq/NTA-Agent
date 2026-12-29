import { postJSON } from "../api.js";
import { live, alive, refresh } from "../live.js";
import { cell, dur } from "../words.js";
import HeroCard from "./HeroCard.js";
const { ref, computed } = window.Vue;
const KIND={1:"Lính Thương",2:"Lính Khiên",3:"Lính Cung",4:"Lính Kỵ"};
const EMPTY=0, FREE=1, IN_ARMY=2, DEAD=3, PRISON=4;
// The Tướng Điện: which hero stands in which slot, which soldier plays it. Both choices are the
// player's alone, each asked twice.
export default {
 components:{ HeroCard },
 setup(){
  const kind=ref(0), sure=ref(null), open=ref(null), army=ref(""), pawn=ref(""), said=ref(""), bad=ref(false);
  const V=computed(()=>live.heroes||{});
  const slots=computed(()=>V.value.slots||[]);
  const free=computed(()=>slots.value.find(s=>s.open&&s.state===EMPTY));   // slots are equal: the first empty one
  const kindOf=(h)=>Math.floor(h.pawn_id/100)%10;
  const kinds=computed(()=>[...new Set((V.value.choices||[]).map(kindOf))].filter(k=>KIND[k]).sort());
  const choices=computed(()=>(V.value.choices||[]).filter(h=>!kind.value||kindOf(h)===kind.value));
  const armyName=(u)=>{ const a=live.armies.find(a=>String(a.uid)===String(u)); return a ? a.name||a.uid : "một đội"; };
  function status(s){
   if(s.state===IN_ARMY) return "Đang hóa thân, ở "+armyName(s.army_uid);
   const left=s.until ? s.until-live.now : 0;
   if(s.state===DEAD) return left>0 ? "Đã tử trận, "+dur(left)+" nữa mới hóa thân lại được" : "Sắp hóa thân lại được";
   if(s.state===PRISON) return left>0 ? "Đang bị giam, còn "+dur(left) : "Sắp được thả";
   return s.back ? "Đã hồi, chọn lại người lính hóa thân" : "Sẵn sàng, chọn người lính hóa thân"; }
  const armiesOf=(s)=>(V.value.soldiers||{})[s.hero.id]||[];
  const picked=(s)=>armiesOf(s).find(a=>a.army_uid===army.value&&!a.why);
  const pawnOf=(s)=>{ const a=picked(s); return a&&a.pawns.find(p=>p.uid===pawn.value); };
  function toggle(s){ open.value= open.value===s.hero.id ? null : s.hero.id; sure.value=null; army.value=pawn.value=""; }
  function pickArmy(s){ sure.value=null; const a=picked(s); pawn.value= a ? a.pawns[0].uid : ""; }
  async function send(url,body,ok){ const r=await postJSON(url,body); bad.value=!(r&&r.ok); sure.value=null;
   said.value= bad.value ? ((r&&r.error)||"Không gửi được lệnh") : ok; if(!bad.value) open.value=null; window.scrollTo(0,0);
   refresh.heroes(); setTimeout(()=>{ said.value=""; },9000); }
  const worship=(h)=>send("/api/heroes/worship",{slot:free.value.slot,hero_id:h.id},"Đã gửi, "+h.name+" sẽ vào Tướng Điện trong vài giây.");
  const avatar=(s)=>send("/api/heroes/avatar",{hero_id:s.hero.id,army_uid:army.value,pawn_uid:pawn.value},"Đã gửi, lính sẽ hóa thân thành "+s.hero.name+" trong vài giây.");
  return { V, slots, free, kind, kinds, KIND, choices, sure, open, army, pawn, said, bad, FREE, EMPTY, alive, cell,
   status, armiesOf, picked, pawnOf, toggle, pickArmy, worship, avatar };
 },
 template:`<div class="col big"><h1>Tướng</h1>
  <p v-if="said" :role="bad?'alert':'status'" class="note">{{ said }}</p>
  <section><h2 style="margin-bottom:4px">Tướng Điện</h2>
   <p v-if="!slots.length" class="mu">Chưa có dữ liệu. Agent phải đang chạy.</p>
   <p v-else-if="!V.hall_lv" class="mu">Chưa xây Tướng Điện. Xây xong mới chọn được tướng.</p>
   <p v-else class="mu">Cấp {{ V.hall_lv }}. Tướng đã chọn sẽ ở lại vị trí đó tới hết trận.</p>
   <div v-if="slots.length" class="heroes"><div v-for="s in slots" :key="s.slot" class="pn">
    <template v-if="s.hero"><HeroCard :h="s.hero"><p class="end" style="margin-top:12px" :class="{good:s.state===FREE}">{{ status(s) }}</p>
     <button v-if="s.state===FREE" style="margin-top:8px" @click="toggle(s)" :aria-expanded="open===s.hero.id">{{ open===s.hero.id ? "Đóng" : "Chọn lính hóa thân" }}</button>
     <div v-if="s.state===FREE&&open===s.hero.id" class="col" style="gap:8px;margin-top:12px">
      <p v-if="!armiesOf(s).length" class="warn">Chưa có đội nào có {{ s.hero.pawn_name }}. Chiêu mộ loại lính này trước.</p>
      <template v-else><label>Đội<br><select v-model="army" @change="pickArmy(s)" style="width:100%"><option value="" disabled>Chọn đội</option>
        <option v-for="a in armiesOf(s)" :key="a.army_uid" :value="a.army_uid" :disabled="!!a.why">{{ a.army }}, {{ a.why || a.pawns.length+" lính hợp, tại "+cell(a.index) }}</option></select></label>
       <label v-if="picked(s)">Người lính<br><select v-model="pawn" @change="sure=null" style="width:100%"><option v-for="p in picked(s).pawns" :key="p.uid" :value="p.uid">Cấp {{ p.lv }}{{ p.equip ? ", đeo "+p.equip : "" }}</option></select></label>
       <button v-if="sure!=='a'" class="go" :disabled="!pawnOf(s)||!alive()" @click="sure='a'">Hóa thân thành {{ s.hero.name }}</button>
       <template v-else-if="pawnOf(s)"><p class="warn">Cho {{ s.hero.pawn_name }} cấp {{ pawnOf(s).lv }} ở {{ picked(s).army }} hóa thân thành {{ s.hero.name }}? Mỗi đội chỉ có một tướng, và tướng này không chuyển sang người lính khác được khi còn sống.</p>
        <div class="row tight"><button class="go" @click="avatar(s)">Xác nhận hóa thân</button><button @click="sure=null">Thôi</button></div></template>
       <p v-if="!alive()" class="mu">Bật agent để gửi lệnh.</p></template></div></HeroCard></template>
    <template v-else><h3>Vị trí {{ s.slot+1 }}</h3><p class="mu" style="margin-top:4px">{{ s.open ? "Còn trống, chọn tướng ở danh sách bên dưới." : "Mở khi Tướng Điện lên cấp "+s.need_lv+"." }}</p></template></div></div></section>
  <section v-if="V.hall_lv"><h2 style="margin-bottom:4px">{{ free ? "Chọn tướng cho vị trí "+(free.slot+1) : "Tướng khác" }}</h2>
   <p class="mu">{{ free ? "Tướng cùng loại với lính bạn chiêu mộ được thì chọn được, kể cả khi bức họa chưa tu sửa." : "Các vị trí đã mở đều có tướng, đây là danh sách để xem trước." }}</p>
   <div class="row tight" style="margin-top:12px" role="group" aria-label="Lọc theo binh chủng"><button class="sm" :class="{sel:!kind}" @click="kind=0">Tất cả</button><button v-for="k in kinds" :key="k" class="sm" :class="{sel:kind===k}" @click="kind=k">{{ KIND[k] }}</button></div>
   <p v-if="!choices.length" class="mu" style="margin-top:12px">Không có tướng nào.</p>
   <div class="heroes"><div v-for="h in choices" :key="h.id" class="pn"><HeroCard :h="h">
     <p v-if="h.why" class="mu end" style="margin-top:12px">{{ h.why }}, chưa chọn được</p>
     <template v-else-if="free"><button v-if="sure!==h.id" style="margin-top:12px" :disabled="!alive()" @click="sure=h.id">Chọn {{ h.name }}</button>
      <template v-else><p class="warn" style="margin:12px 0 8px">Đặt {{ h.name }} vào vị trí {{ free.slot+1 }}? Chọn rồi thì không đổi lại được.{{ h.level ? "" : " Bức họa này chưa tu sửa nên tướng yếu hơn hẳn." }}</p>
       <div class="row tight"><button class="go" @click="worship(h)">Xác nhận chọn</button><button @click="sure=null">Thôi</button></div></template></template></HeroCard></div></div></section></div>`
};
