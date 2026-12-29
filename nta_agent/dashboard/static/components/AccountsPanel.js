import { postJSON } from "../api.js";
import { account, showAccount, withAccount } from "../account.js";
import { live, refresh } from "../live.js";
const { ref, computed, watch } = window.Vue;
// The accounts of this PC: each is one Android profile of LDPlayer with its own copy of the game.
export default {
 setup(){
  const msg=ref(""), ok=ref(true), name=ref(""), file=ref(null);
  const rows=computed(()=>(live.accounts&&live.accounts.accounts)||[]), job=computed(()=>(live.accounts&&live.accounts.job)||{});
  const found=computed(()=>(live.accounts&&live.accounts.found)||[]);
  const me=computed(()=>rows.value.find(r=>r.id===account)||{}), working=computed(()=>job.value.state==="running");
  const say=(t,good)=>{ msg.value=t; ok.value=!!good; };
  watch(()=>job.value.state, (s,was)=>{ if(was!=="running") return;
   if(s==="error") say(job.value.error,false);
   else if(job.value.kind==="open") say("Đã mở game trong LDPlayer.",true);
   else say(found.value.length ? "Tìm thấy "+found.value.length+" tài khoản chưa thêm." : "Không có tài khoản nào mới.",true); });
  async function order(what,body,done){
   say("",true); let r=await postJSON("/api/accounts/"+what,body||{});
   if(r && r.confirm){ if(!confirm(r.error+" Vẫn tiếp tục?")) return null;
    r=await postJSON("/api/accounts/"+what,{...body,force:true}); }
   if(!r || !r.ok) say((r&&r.error)||"Không gửi được yêu cầu",false); else if(done) say(done,true);
   refresh.accounts(); return r && r.ok ? r : null; }
  const scan=()=>order("scan",{},"Đang xem trong LDPlayer, có thể mất vài phút nếu LDPlayer đang tắt…");
  const open=()=>order("open",{},"Đang mở game, có thể mất vài phút nếu LDPlayer đang tắt…");
  async function add(f){ const r=await order("add",{android_user:f.android_user},"Đã thêm. Agent của tài khoản này đang tắt, bật lần đầu xong sẽ hiện tên trong game và UID."); return r; }
  async function rename(){ if(await order("rename",{name:name.value},"Đã đổi tên.")) name.value=""; }
  const unname=()=>order("rename",{name:""},"Đã dùng lại tên trong game.");
  async function remove(){ if(!confirm("Gỡ "+me.value.name+" khỏi danh sách? Dữ liệu vẫn được giữ, thêm lại là có.")) return;
   if(await order("remove",{})) showAccount("main"); }
  async function save(){      // through fetch: a link would leave the page when something is wrong
   try{ const r=await fetch(withAccount("/api/accounts/export")); if(!r.ok) throw 0;
    const a=document.createElement("a"), u=URL.createObjectURL(await r.blob());
    a.href=u; a.download="NTA-"+(me.value.name||account).replace(/[^\p{L}\p{N}]+/gu,"-")+".zip"; a.click(); setTimeout(()=>URL.revokeObjectURL(u),5000);
    say("Đã tải file dữ liệu về.",true); }catch(e){ say("Không xuất được dữ liệu.",false); } }
  function pick(ev){ const f=ev.target.files[0]; ev.target.value=""; if(!f) return;
   if(f.size>2e6){ say("File quá lớn, không phải file dữ liệu của NTA Agent.",false); return; }
   if(!confirm("Nhập "+f.name+" vào "+me.value.name+"? Các lựa chọn hiện tại của tài khoản này sẽ bị thay (bản cũ được sao lưu).")) return;
   const rd=new FileReader(); rd.onload=()=>order("import",{data:String(rd.result).split(",")[1]||""},"Đã nhập dữ liệu vào "+me.value.name+".").then(r=>{ if(r) refresh.profile(); });
   rd.readAsDataURL(f); }
  return { live, rows, job, found, me, working, msg, ok, name, file, scan, open, add, rename, unname, remove, save, pick, account, showAccount };
 },
 template:`<section class="pn col"><h2>Tài khoản</h2>
  <p v-if="rows.length<2" class="mu">Muốn chạy thêm tài khoản: tạo thêm một hồ sơ trong LDPlayer có cài game và đăng nhập, rồi bấm Tìm tài khoản.</p>
  <div v-for="r in rows" :key="r.id" class="li row apart keep"><span style="min-width:0"><b>{{ r.name }}</b><br><span class="mu">{{ r.uid ? "UID "+r.uid : "UID hiện sau lần bật agent đầu tiên" }}, {{ r.android_user ? "hồ sơ "+(r.profile||r.android_user)+" trong LDPlayer" : "hồ sơ chính trong LDPlayer" }}</span></span>
   <span v-if="r.id===account" class="mu" style="flex:none">Đang xem</span><button v-else class="sm" style="flex:none" @click="showAccount(r.id)">Xem</button></div>
  <div class="row tight"><button :disabled="working" @click="open">Mở game của {{ me.name }}</button><button :disabled="working" @click="scan">Tìm tài khoản</button></div>
  <p v-if="msg" role="status" :class="ok?'good':'bad'">{{ msg }}</p>
  <div v-for="f in found" :key="f.android_user" class="li row apart"><span><b>Hồ sơ {{ f.name }}</b><br><span class="mu">{{ f.logged_in ? "Đã đăng nhập game" : "Chưa đăng nhập game, hãy mở game trong hồ sơ này và đăng nhập trước" }}</span></span>
   <button class="sm" :disabled="!f.logged_in" @click="add(f)">Thêm</button></div>
  <form class="li row tight" @submit.prevent="rename"><label class="row" style="flex:1 1 180px"><span class="mu">Đổi tên</span><input type="text" maxlength="30" :placeholder="me.name" v-model="name" style="flex:1;min-width:0"></label><button class="sm" :disabled="!name.trim()">Lưu tên</button><button v-if="me.custom" type="button" class="sm" @click="unname">Dùng tên trong game</button></form>
  <div class="li col" style="gap:8px"><div class="row tight"><button @click="save">Xuất dữ liệu</button><button @click="file.click()">Nhập dữ liệu</button><input ref="file" type="file" accept=".zip" hidden @change="pick"></div>
   <p class="mu">Gồm thứ tự xây, cách đánh, đội hình, mục tiêu rèn và những gì agent đã ghi nhớ. Không có mã đăng nhập hay tin nhắn. Dùng khi chuyển tài khoản sang máy khác.</p></div>
  <div v-if="account!=='main'" class="li"><button class="sm no" @click="remove">Gỡ khỏi danh sách</button></div></section>`
};
