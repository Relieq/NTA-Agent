import { live, alive } from "../live.js";
import { useErrand, spill } from "../errand.js";
import { sentAt } from "../talkview.js";
import { dur, num } from "../words.js";
const { ref, computed } = window.Vue;
const NEW=0, READ=2;
// The game's mailbox. Opening a letter marks it read, as in the game; claiming and deleting are asked.
export default {
 setup(){
  const cur=ref(""), sure=ref(""), {busy,said,bad,order}=useErrand("mail");
  const V=computed(()=>live.mail||{}), mails=computed(()=>V.value.mails||[]);
  const m=computed(()=>mails.value.find(x=>x.uid===cur.value));
  const read=computed(()=>mails.value.filter(x=>x.state===READ));
  const left=computed(()=>m.value ? m.value.items.filter(i=>!i.claimed) : []);
  const hero=computed(()=>left.value.some(i=>i.in_game)), claimable=computed(()=>left.value.some(i=>!i.in_game));
  const lost=computed(()=>{ const sum={}; left.value.forEach(i=>(i.type===18?[1,2,3]:[i.type]).forEach(t=>{ sum[t]=(sum[t]||0)+i.count; }));
   return [[1,"lương"],[2,"gỗ"],[3,"đá"]].map(([t,n])=>[spill(t,sum[t]||0),n]).filter(x=>x[0]>0).map(([n,w])=>num(n)+" "+w).join(", "); });
  function open(x){ cur.value=x.uid; sure.value=""; if(x.state===NEW&&alive()&&!busy.value) order("read",{uid:x.uid}); }
  function claim(){ if(lost.value&&sure.value!=="claim"){ sure.value="claim"; return; } sure.value=""; order("claim",{uid:cur.value},"Đã nhận quà trong thư."); }
  async function del(){ sure.value=""; const r=await order("delete",{uid:cur.value},"Đã xóa thư."); if(r.ok) cur.value=""; }
  async function clear(){ sure.value=""; const r=await order("delete_read",{uids:read.value.map(x=>x.uid)},"Đã xóa các thư đã đọc."); if(r.ok&&!m.value) cur.value=""; }
  const note=(x)=> x.state===NEW ? "Chưa đọc" : x.state===READ ? "" : "Còn quà";
  return { V, live, mails, m, read, left, hero, claimable, lost, cur, sure, busy, said, bad, open, claim, del, clear, note, order, alive, sentAt, dur, num, READ };
 },
 template:`<div class="col big"><div class="row apart"><h1>Hộp thư</h1><button :disabled="!alive()||!!busy" @click="order('refresh')">{{ busy==="refresh" ? "Đang tải…" : "Tải lại" }}</button></div>
  <p v-if="said" :role="bad?'alert':'status'" class="note">{{ said }}</p>
  <div class="split"><section class="pn col" style="flex:1 1 280px;max-width:420px">
    <p v-if="!mails.length" class="mu">{{ live.mail&&live.mail.mails ? "Hộp thư trống." : "Chưa có dữ liệu. Agent phải đang chạy." }}</p>
    <div><button v-for="x in mails" :key="x.uid" class="talkrow" :class="{sel:x.uid===cur}" :aria-current="x.uid===cur?'true':null" @click="open(x)">
      <span class="cut"><b>{{ x.title }}</b><span class="mu cut" style="display:block">{{ x.from }}, {{ sentAt(x.at,live.now) }}</span></span><span v-if="note(x)" class="tag">{{ note(x) }}</span></button></div>
    <template v-if="read.length"><button v-if="sure!=='clear'" :disabled="!alive()||!!busy" @click="sure='clear'">Xóa {{ read.length }} thư đã đọc</button>
     <template v-else><p class="warn">Xóa hẳn {{ read.length }} thư đã đọc? Không lấy lại được.</p><div class="row tight"><button class="no" @click="clear">Xác nhận xóa</button><button @click="sure=''">Thôi</button></div></template></template></section>
   <section class="pn col wide"><p v-if="!m" class="mu">Chọn một lá thư để đọc.</p>
    <template v-else><div><h2>{{ m.title }}</h2><p class="mu">{{ m.from }}, {{ sentAt(m.at,live.now) }}<template v-if="m.expires>live.now">, tự xóa sau {{ dur(m.expires-live.now) }}</template></p></div>
     <p style="white-space:pre-wrap;overflow-wrap:anywhere">{{ m.text }}</p>
     <div v-if="m.items.length"><h3 style="margin-bottom:8px">Quà trong thư</h3><div v-for="(i,n) in m.items" :key="n" class="li row apart keep"><span><b>{{ num(i.count) }}</b> {{ i.name }}</span><span class="mu">{{ i.claimed ? "Đã nhận" : i.in_game ? "Nhận trong game" : "" }}</span></div></div>
     <p v-if="hero" class="mu">Quà chọn tướng phải mở game để chọn, dashboard không nhận thay.</p>
     <p v-if="claimable&&V.captured" class="warn">Thành chính đang bị chiếm, nhận bây giờ có thể mất tài nguyên.</p>
     <p v-if="claimable&&lost" class="warn">Kho không đủ chỗ, nhận bây giờ sẽ mất {{ lost }}.</p>
     <div class="row tight"><button v-if="claimable" class="go" :disabled="!alive()||!!busy" @click="claim">{{ busy==="claim" ? "Đang nhận…" : sure==="claim" ? "Vẫn nhận" : "Nhận quà" }}</button>
      <button v-if="sure==='claim'" @click="sure=''">Thôi</button>
      <template v-if="m.state===READ||!m.items.length"><button v-if="sure!=='del'" :disabled="!alive()||!!busy" @click="sure='del'">Xóa thư</button>
       <template v-else><span class="warn">Xóa hẳn thư này?</span><button class="no" @click="del">Xác nhận xóa</button><button @click="sure=''">Thôi</button></template></template></div>
     <p v-if="!alive()" class="mu">Bật agent để nhận quà hoặc xóa thư.</p></template></section></div></div>`
};
