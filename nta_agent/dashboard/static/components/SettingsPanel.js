import { getJSON, postJSON } from "../api.js";
import { live } from "../live.js";
import SetupPanel from "./SetupPanel.js";
import AccountsPanel from "./AccountsPanel.js";
const { ref, onMounted } = window.Vue;
// User settings. Secrets are write-only: the server returns only a mask
// (sk-…abcd) and the field stays blank unless the user types a new value.
const DEFAULT_MODEL="gpt-4o-mini";   // llm.default_chat default
const BRAIN=[
 {key:"openai_api_key", label:"Khóa OpenAI", secret:true, help:"Dùng cho mục Ra lệnh. Tính phí theo tài khoản OpenAI của bạn."},
 {key:"brain_max_calls", label:"Giới hạn lượt gọi bộ não mỗi phiên", placeholder:"50"},
];
const LINK=[
 {key:"adb_path", label:"Đường dẫn adb.exe", placeholder:"tự dò LDPlayer"},
 {key:"adb_serial", label:"Thiết bị ADB", placeholder:"emulator-5554"},
 {key:"xxtea_key", label:"Khóa XXTEA", secret:true, help:"Để trống: ứng dụng tự tìm khóa trong bản game của bạn. Chỉ nhập nếu tự dò thất bại."},
 {key:"update_token", label:"GitHub token để cập nhật", secret:true, help:"Để trống. Chỉ cần nếu kho phát hành chuyển sang riêng tư."},
 {key:"game_version", label:"Phiên bản game khai báo (thử nghiệm)", placeholder:"mặc định của ứng dụng",
  help:"Số phiên bản agent gửi khi đăng nhập. Máy chủ chỉ nhận một khoảng phiên bản: quá thấp thì báo mã 500060, quá cao thì báo mã 500122. Dữ liệu của agent vẫn lấy từ bản game đã cài, nên khai lệch có thể đăng nhập được nhưng lệnh sau đó sai. Để trống để dùng số mặc định."},
];
const SWITCH=[
 {key:"keep_awake", label:"Giữ máy không ngủ", help:"Màn hình vẫn tự tắt được. Không chặn được việc gập nắp hoặc bấm nút nguồn. Có hiệu lực từ lần bật agent kế tiếp."},
 {key:"auto_emulator", label:"Tự bật giả lập khi cần token", help:"Agent tự mở LDPlayer, lấy token rồi tắt lại. Giả lập bạn đang dùng không bị đụng tới."},
];
const AUTO={key:"brain_auto", off:true, label:"Bộ não tự chạy", help:"Tự gọi OpenAI vài phút một lần khi agent chạy để viết khuyến nghị và rút bài học, tính phí riêng cho từng tài khoản. Tắt thì chỉ tốn phí khi bạn nhắn ở mục Ra lệnh. Có hiệu lực từ lần bật agent kế tiếp."};
const FIELDS=[AUTO,...BRAIN,{key:"openai_model"},...LINK,...SWITCH];
export default {
 components:{ SetupPanel, AccountsPanel }, props:{ setup:Boolean },
 setup(){
  const cur=ref({}); const draft=ref({}); const msg=ref(""); const ok=ref(true);
  const app=ref({}); const upd=ref(null);
  const models=ref([]); const modelsErr=ref(""); const custom=ref(false);
  const gu=ref(null);   // game data update (no emulator): cached check + apply progress
  let guTimer=null;
  async function loadGu(){ gu.value=await getJSON("/api/gameupdate");
   const run=gu.value&&gu.value.apply&&gu.value.apply.state==="running";
   if(run && !guTimer){ guTimer=setInterval(loadGu, 3000); }
   if(!run && guTimer){ clearInterval(guTimer); guTimer=null; } }
  async function checkGu(){ gu.value=await getJSON("/api/gameupdate?refresh=1"); }
  async function applyGu(){
   if(!confirm("Tải bản APK mới nhất từ trang tải game (~120 MB) và trích lại dữ liệu? Dữ liệu cũ được sao lưu. Không cần bật giả lập.")) return;
   const r=await postJSON("/api/gameupdate/apply",{});
   flash((r&&r.ok)?"Đang cập nhật dữ liệu game…":((r&&r.error)||"Lỗi"), !!(r&&r.ok));
   loadGu(); }
  async function loadModels(){
   const r=await getJSON("/api/settings/models");
   models.value=(r&&r.models)||[]; modelsErr.value=(r&&!r.ok&&r.error)||"";
  }
  // current value first if the account list lacks it (custom / older model)
  const modelOptions=()=>{
   const c=cur.value.openai_model; const cv=(c&&c.set&&c.value)||DEFAULT_MODEL;
   return models.value.includes(cv) ? models.value : [cv, ...models.value];
  };
  function pickModel(v){
   if(v==="__custom__"){ custom.value=true; draft.value.openai_model=""; }
   else { custom.value=false; draft.value.openai_model=v; }
  }
  async function load(){ cur.value=(await getJSON("/api/settings"))||{}; app.value=(await getJSON("/api/app"))||{};
   upd.value=await getJSON("/api/update/check"); loadModels(); loadGu(); }
  async function checkNow(){ upd.value=await getJSON("/api/update/check?force=1");
   flash(upd.value&&upd.value.update ? "Có bản mới "+upd.value.update.version : ((upd.value&&upd.value.error)||"Đang dùng bản mới nhất"), true); }
  async function rollback(){
   if(!confirm("Quay về phiên bản trước? Mọi agent sẽ dừng và ứng dụng khởi động lại.")) return;
   const r=await postJSON("/api/update/rollback",{});
   flash((r&&r.ok) ? "Đang quay về bản cũ… tải lại trang sau ~1 phút." : ((r&&r.error)||"Lỗi"), !!(r&&r.ok));
  }
  function flash(t,good){ msg.value=t; ok.value=good; setTimeout(()=>{msg.value="";},4000); }
  async function save(){
   const body={};
   for(const f of FIELDS){ const v=draft.value[f.key]; if(v!==undefined && v!=="") body[f.key]=v; }
   if(!Object.keys(body).length){ flash("Không có thay đổi",false); return; }
   const r=await postJSON("/api/settings",body);
   if(r&&r.ok){ draft.value={}; custom.value=false; cur.value=r.settings; flash("Đã lưu",true);
                if(body.openai_api_key) loadModels(); } else flash((r&&r.error)||"Lỗi",false);
  }
  // stored as "1" / "0"; never touched = on, except the brain running by itself
  const isOn=(k)=>{ const c=cur.value[k], v=draft.value[k] ?? (c&&c.set ? c.value : k===AUTO.key ? "0" : "1"); return !["0","false","off","no"].includes(String(v).toLowerCase()); };
  const flip=(k,on)=>{ draft.value={...draft.value,[k]:on ? "1" : "0"}; };
  const hint=(f)=>{ const c=cur.value[f.key]; return c&&c.set ? (f.secret ? "đã lưu: "+c.value : c.value) : f.placeholder||"chưa đặt"; };
  const changed=()=>FIELDS.some(f=>draft.value[f.key]);
  async function clear(key){
   const r=await postJSON("/api/settings",{[key]:""});
   if(r&&r.ok){ cur.value=r.settings; flash("Đã xoá",true); }
  }
  async function testKey(){
   msg.value="Đang kiểm tra…"; ok.value=true;
   const r=await postJSON("/api/settings/test-key",{});
   flash(r&&r.ok ? "Khóa hợp lệ" : ((r&&r.error)||"Lỗi"), !!(r&&r.ok));
  }
  onMounted(load);
  return { live, AUTO, BRAIN, LINK, SWITCH, isOn, flip, hint, changed, cur, draft, msg, ok, app, upd, save, clear, testKey, checkNow, rollback, gu, checkGu, applyGu,
           models, modelsErr, custom, loadModels, modelOptions, pickModel, DEFAULT_MODEL };
 },
 template:`<div class="two">
  <div class="col big">
   <section class="pn"><h2>Bộ não</h2><p class="mu" style="margin:4px 0 8px">Khóa được mã hóa bằng tài khoản Windows của bạn và không bao giờ hiện lại đầy đủ.</p>
    <label class="row li"><input type="checkbox" :checked="isOn(AUTO.key)" @change="flip(AUTO.key,$event.target.checked)"><span>{{ AUTO.label }}<br><span class="mu">{{ AUTO.help }}</span></span></label>
    <div v-for="f in BRAIN" :key="f.key" class="li"><label class="col" style="gap:6px"><b>{{ f.label }}</b><input :type="f.secret?'password':'text'" autocomplete="off" :placeholder="hint(f)" v-model="draft[f.key]"></label>
     <div class="row apart keep" style="margin-top:6px"><p class="mu">{{ f.help }}<span v-if="cur[f.key]&&cur[f.key].source==='env'" class="warn"> Đang lấy từ biến môi trường của Windows, nhập giá trị ở đây để thay.</span><template v-else-if="cur[f.key]&&cur[f.key].env_also"> Biến môi trường cũng có giá trị, nhưng ứng dụng dùng giá trị đã lưu ở đây.</template></p>
      <button v-if="cur[f.key]&&cur[f.key].set&&cur[f.key].source!=='env'" class="sm" @click="clear(f.key)">Xóa</button></div></div>
    <div class="li"><label class="col" style="gap:6px"><b>Mô hình</b><select :value="custom ? '__custom__' : (draft.openai_model || (cur.openai_model&&cur.openai_model.value) || DEFAULT_MODEL)" @change="pickModel($event.target.value)">
      <option v-for="m in modelOptions()" :key="m" :value="m">{{ m }}</option><option value="__custom__">Khác, tự nhập</option></select></label>
     <label v-if="custom" class="col" style="gap:6px;margin-top:10px"><span class="mu">Tên mô hình</span><input type="text" autocomplete="off" :placeholder="DEFAULT_MODEL" v-model="draft.openai_model"></label>
     <p v-if="modelsErr" class="warn" style="margin-top:6px">{{ modelsErr }}</p>
     <div class="row tight" style="margin-top:10px"><button class="sm" @click="loadModels">Tải lại danh sách mô hình</button><button class="sm" @click="testKey">Kiểm tra khóa OpenAI</button></div></div></section>
   <section class="pn"><h2 style="margin-bottom:8px">Kết nối và nâng cao</h2>
    <div v-for="f in LINK" :key="f.key" class="li"><label class="col" style="gap:6px"><b>{{ f.label }}</b><input :type="f.secret?'password':'text'" autocomplete="off" :placeholder="hint(f)" v-model="draft[f.key]"></label>
     <div class="row apart keep" style="margin-top:6px"><p class="mu">{{ f.help }}<span v-if="cur[f.key]&&cur[f.key].source==='env'" class="warn"> Đang lấy từ biến môi trường của Windows, nhập giá trị ở đây để thay.</span><template v-else-if="cur[f.key]&&cur[f.key].env_also"> Biến môi trường cũng có giá trị, nhưng ứng dụng dùng giá trị đã lưu ở đây.</template></p>
      <button v-if="cur[f.key]&&cur[f.key].set&&cur[f.key].source!=='env'" class="sm" @click="clear(f.key)">Xóa</button></div></div></section></div>
  <div class="col big">
   <AccountsPanel/>
   <section class="pn"><h2 style="margin-bottom:8px">Khi agent chạy</h2><label v-for="f in SWITCH" :key="f.key" class="row li"><input type="checkbox" :checked="isOn(f.key)" @change="flip(f.key,$event.target.checked)"><span>{{ f.label }}<br><span class="mu">{{ f.help }}</span></span></label></section>
   <section class="pn col" style="position:sticky;top:12px;z-index:1"><div class="row"><button class="go" :disabled="!changed()" @click="save">Lưu cài đặt</button><span v-if="msg" role="status" :class="ok?'good':'bad'">{{ msg }}</span><span v-else class="mu">{{ changed() ? "Có thay đổi chưa lưu." : "Ô để trống thì giữ giá trị cũ." }}</span></div></section>
   <section class="pn col"><h2>Dữ liệu game</h2>
    <p v-if="gu && gu.status">Đang dùng bản {{ gu.status.installed_scripts }}, trang tải có APK {{ (gu.status.published||{}).apk_version }}. <span v-if="gu.status.update_available" class="warn">Có bản mới: {{ gu.status.reason }}.</span><span v-else class="good">Đã mới nhất.</span></p>
    <p v-if="gu && gu.error" class="bad">{{ gu.error }}</p><p v-if="gu && gu.apply" class="mu">Lần cập nhật gần nhất: {{ gu.apply.detail||gu.apply.state }}</p>
    <div class="row tight"><button @click="checkGu">Kiểm tra bản game mới</button><button :disabled="gu && (gu.agent_running || (gu.apply && gu.apply.state==='running'))" @click="applyGu">{{ gu && gu.apply && gu.apply.state==="running" ? "Đang cập nhật…" : "Cập nhật dữ liệu game" }}</button></div>
    <p class="mu"><template v-if="gu && gu.agent_running">Dừng agent trước khi cập nhật. </template>Dữ liệu cũ được sao lưu, không cần bật giả lập.</p></section>
   <section class="pn col"><h2>Phiên bản ứng dụng</h2><p>{{ app.packaged ? "Đang dùng bản "+app.version+"." : "Đang chạy từ mã nguồn, không phải bản cài đặt." }}<br><span class="mu" style="overflow-wrap:anywhere">Dữ liệu: {{ app.data_dir }}</span></p>
    <div v-if="app.packaged" class="row tight"><button @click="checkNow">Kiểm tra cập nhật</button><button v-if="upd && upd.has_backup" @click="rollback">Quay về bản trước</button></div></section>
   <SetupPanel v-if="setup"/></div></div>`
};
