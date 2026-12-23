import { getJSON, postJSON } from "../api.js";
const { ref, onMounted } = window.Vue;
// First-run checklist (packaged app). Each step self-checks and, where it can,
// performs itself (save adb path, read distinct id / token, extract game data).
// Start stays locked until every step passes.
export default {
 setup(){
  const s=ref({steps:[],ready:false,packaged:false});
  const running=ref(null); const msg=ref("");
  async function load(){ s.value=(await getJSON("/api/setup"))||s.value; }
  async function run(name){
   running.value=name; msg.value="";
   const r=await postJSON("/api/setup/run",{step:name});
   if(r&&r.error) msg.value=r.error;
   await load(); running.value=null;
   return r&&r.ok;
  }
  async function runAll(){
   for(const st of s.value.steps){ if(!(await run(st.name))) break; }
  }
  async function override(name){
   if(!confirm("Bản game khác bản app hỗ trợ có thể làm agent gửi lệnh sai. Vẫn tiếp tục?")) return;
   await postJSON("/api/setup/override",{step:name}); await load();
  }
  onMounted(load);
  return { s, running, msg, run, runAll, override };
 },
 template:`<section class="pn"><h2>Thiết lập lần đầu</h2>
  <p class="warn" style="margin:6px 0 8px">Dùng bot có thể vi phạm điều khoản game và dẫn tới khóa tài khoản, bạn tự chịu rủi ro. Mỗi tài khoản chỉ có một phiên: khi agent chạy, game trong giả lập sẽ bị đăng xuất.</p>
  <p class="mu" style="margin-bottom:8px">Mở LDPlayer (đã bật root và ADB), đăng nhập game trước, rồi chạy từng bước theo thứ tự. Hướng dẫn chi tiết ở README đi kèm.</p>
  <div v-for="(st,i) in s.steps" :key="st.name" class="li row apart" style="padding:8px 0"><span style="flex:1 1 220px;overflow-wrap:anywhere">{{ i+1 }}. {{ st.title }}<br><span class="mu">{{ st.detail }}</span>
    <template v-if="st.hint && st.ran"><br><span class="warn">{{ st.hint }}</span> <span class="mu">(README: {{ st.doc.split("#")[1] }})</span></template></span>
   <span class="row" style="gap:10px"><span :class="st.ok?'good':st.ran?'bad':'mu'">{{ st.ok ? "Đạt" : st.ran ? "Lỗi" : "Chưa chạy" }}</span>
    <button class="sm" :disabled="!!running" @click="run(st.name)">{{ running===st.name ? "Đang chạy…" : st.ok ? "Chạy lại" : "Chạy" }}</button>
    <button v-if="st.overridable && st.ran" class="sm" :disabled="!!running" @click="override(st.name)">Bỏ qua</button></span></div>
  <div class="row end" style="padding-top:14px"><button :disabled="!!running" @click="runAll">Chạy tất cả các bước</button>
   <span v-if="msg" class="bad">{{ msg }}</span><span v-else-if="s.ready" class="good">Sẵn sàng, bấm Bật ở góc trên.</span><span v-else-if="s.packaged" class="mu">Nút Bật bị khóa tới khi mọi bước đạt.</span></div></section>`
};
