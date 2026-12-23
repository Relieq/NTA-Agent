import { getJSON, postJSON, usePolling } from "../api.js";
const { ref } = window.Vue;
// Dung luyện (smelting) — the PLAYER decides: pick an exclusive equip (main) and the
// common equips to smelt into it (1 per open slot), look at the preview, confirm.
// The agent only sends that confirmed command; it never smelts/restores by itself.
export default {
 setup(){
  const v=ref({mains:[],slots:0,need_lv:[14,20],smithy_lv:0,fixator:0,smelting:null,forging:null});
  const pick=ref({});      // main uid -> [vice id | "" per slot]
  const prev=ref({});      // main uid -> preview reply
  const msg=ref({});       // main uid -> {t, ok}
  usePolling(async ()=>{ const r=await getJSON("/api/smelt"); if(r) v.value={...v.value,...r}; },4000);
  function sel(m){
   if(!pick.value[m.uid]) pick.value={...pick.value,[m.uid]:Array.from({length:Math.max(v.value.slots,0)},()=>"")};
   const a=pick.value[m.uid];
   while(a.length<v.value.slots) a.push("");
   return a;
  }
  const chosen=(m)=> sel(m).filter(x=>x!=="").map(Number);
  const say=(m,t,ok)=>{ msg.value={...msg.value,[m.uid]:{t,ok}}; setTimeout(()=>{ const n={...msg.value}; delete n[m.uid]; msg.value=n; },6000); };
  const clearPrev=(m)=>{ const n={...prev.value}; delete n[m.uid]; prev.value=n; };
  async function preview(m){
   const r=await postJSON("/api/smelt/preview",{main_uid:m.uid,vice_ids:chosen(m)});
   if(r&&r.ok) prev.value={...prev.value,[m.uid]:r}; else say(m,(r&&r.error)||"Lỗi",false);
  }
  async function confirmSmelt(m){
   const r=await postJSON("/api/smelt/command",{action:"smelt",main_uid:m.uid,vice_ids:chosen(m)});
   if(r&&r.ok){ clearPrev(m); say(m,"Đã gửi lệnh dung luyện, agent thực hiện ở lượt tới",true); }
   else say(m,(r&&r.error)||"Lỗi",false);
  }
  async function restore(m){
   if(!window.confirm("Khôi phục "+m.name+" về trước khi dung luyện? Các hiệu ứng dung luyện sẽ mất.")) return;
   const r=await postJSON("/api/smelt/command",{action:"restore_smelt",main_uid:m.uid});
   say(m, r&&r.ok ? "Đã gửi lệnh khôi phục" : ((r&&r.error)||"Lỗi"), !!(r&&r.ok));
  }
  const busy=()=> v.value.smelting ? "đang dung luyện" : (v.value.forging ? "đang rèn" : "");
  const candName=(m,id)=> ((m.candidates||[]).find(c=>c.id===id)||{}).name || ("#"+id);
  return { v, sel, chosen, preview, confirmSmelt, restore, prev, msg, busy, candName, clearPrev };
 },
 template:`<section class="pn"><h2>Dung luyện</h2>
  <p class="mu" style="margin:4px 0 8px">Bạn tự quyết: chọn món phụ, xem trước, rồi xác nhận. Món chính giữ mọi thuộc tính, thêm hiệu ứng và một nửa chỉ số của món phụ; mỗi món phụ tốn 1 máy cố định.
   Tiệm Rèn cấp {{ v.smithy_lv }} mở {{ v.slots }} trên 2 ô<template v-if="v.slots<2"> (cần cấp {{ v.need_lv[v.slots] }} để mở ô {{ v.slots+1 }})</template>. Đang có {{ v.fixator }} máy cố định.<span v-if="busy()" class="warn"> Tiệm Rèn {{ busy() }}.</span></p>
  <p v-if="!v.mains.length" class="mu li">Chưa có trang bị chuyên dụng nào.</p>
  <div v-for="m in v.mains" :key="m.uid" class="li col" style="gap:10px"><div><b>{{ m.name }}</b> <span class="tag">{{ m.pawn_name }}</span>
    <div v-for="(e,i) in m.effects" :key="i" style="margin-top:4px">{{ e.text }} <span v-if="e.smelted" class="mu">(dung luyện từ {{ candName(m,e.from) }}<template v-if="m.pool.includes(e.type)">, mỗi lần rèn tốn thêm 1 máy cố định</template>)</span></div></div>
   <template v-if="v.slots"><label v-for="(x,i) in sel(m)" :key="i" class="col" style="gap:6px">Món phụ cho ô {{ i+1 }}
     <select v-model="sel(m)[i]" @change="clearPrev(m)" style="width:100%"><option value="">Để trống</option>
      <option v-for="c in m.candidates" :key="c.uid" :value="String(c.id)" :disabled="sel(m).some((y,j)=>j!==i && y===String(c.id))">{{ c.name }}: {{ c.effects.map(e=>e.text).join("; ") }}{{ c.in_pool ? " (làm rèn lại tốn thêm máy cố định)" : "" }}</option></select></label>
    <div class="row tight"><button @click="preview(m)" :disabled="!chosen(m).length">Xem trước</button><button v-if="m.smelted_from.length" @click="restore(m)" :disabled="!!busy()">Khôi phục trước dung luyện</button></div></template>
   <div v-if="prev[m.uid]" class="inset col" style="gap:10px"><div><b>Sau khi dung luyện</b> <span class="mu">(thay các hiệu ứng dung luyện cũ)</span>
     <div v-for="(a,i) in prev[m.uid].added" :key="i">Thêm {{ a.text }}<span v-if="a.in_pool" class="warn"> (mỗi lần rèn lại tốn thêm 1 máy cố định)</span></div>
     <div v-if="prev[m.uid].stats.hp">Máu thêm {{ prev[m.uid].stats.hp }}</div><div v-if="prev[m.uid].stats.attack">Công thêm {{ prev[m.uid].stats.attack }}</div>
     <span class="mu">Tốn ngay {{ prev[m.uid].fixator_cost }} máy cố định. Mỗi lần rèn lại sau đó tốn {{ prev[m.uid].fixator_per_recast }}.</span></div>
    <p v-if="prev[m.uid].unchanged" class="warn">Giống hệt dung luyện hiện tại, không đổi gì.</p>
    <div class="row tight"><button class="go" @click="confirmSmelt(m)" :disabled="!!busy() || prev[m.uid].unchanged">Xác nhận dung luyện</button><button @click="clearPrev(m)">Hủy</button></div></div>
   <span v-if="msg[m.uid]" role="status" :class="msg[m.uid].ok?'good':'bad'">{{ msg[m.uid].t }}</span></div></section>`
};
