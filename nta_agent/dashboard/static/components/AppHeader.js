import { postJSON } from "../api.js";
import { live, alive, refresh } from "../live.js";
import { account, showAccount, TROUBLE } from "../account.js";
import { agoText, busyText, clock } from "../words.js";
const { ref, computed } = window.Vue;
const NAME={RUNNING:"Đang chạy",PAUSED:"Tạm dừng",STOPPED:"Đã dừng",CRASHED:"Dừng vì lỗi"};
const COLOR={RUNNING:"var(--ok)",PAUSED:"var(--warn)",STOPPED:"var(--muted)",CRASHED:"var(--danger)"};
// Theme: Windows decides until the player picks one with the button.
const media=window.matchMedia("(prefers-color-scheme: dark)");
function saved(){ try{ return localStorage.getItem("nta.theme"); }catch(e){ return null; } }
export default {
 props:{ tabs:Array, active:String }, emits:["select"],
 setup(){
  const busy=ref(false), err=ref(""), open=ref(false), bye=ref(""), dark=ref(false);
  const paint=()=>{ const t=saved(); dark.value= t ? t==="dark" : media.matches;
   document.documentElement.classList.toggle("dark", dark.value); };
  paint(); media.addEventListener("change", paint);
  function flip(){ try{ localStorage.setItem("nta.theme", dark.value?"light":"dark"); }catch(e){} paint(); }
  async function act(name){ busy.value=true; err.value="";
   const s=await postJSON("/api/agent/"+name,{}); if(s && s.engine) live.status=s; busy.value=false;
   if(!s || s.error){ err.value=(s&&s.error)||"Không gửi được lệnh"; setTimeout(()=>{ err.value=""; },8000); }
   refresh.status(); }
  async function app(name){   // quit / restart the whole app (#81)
   const q= name==="quit" ? "Thoát NTA Agent? Agent"+all()+" sẽ dừng và trang này tắt hẳn."
    : "Khởi động lại NTA Agent? Agent"+all()+" sẽ dừng, ứng dụng mở lại và đọc lại biến môi trường.";
   if(!window.confirm(q)) return;
   await postJSON("/api/app/"+name,{});
   bye.value= name==="quit" ? "Đã thoát, có thể đóng trang này." : "Đang khởi động lại…";
   if(name==="restart") setTimeout(function wait(){ fetch("/api/app").then(r=>r.ok?location.reload():0)
    .catch(()=>setTimeout(wait,1000)); },2500); }
  const accounts=computed(()=>(live.accounts&&live.accounts.accounts)||[]);
  // a long name gives way, the UID never does
  const short=(n,max)=>{ const c=[...n]; return c.length>max ? c.slice(0,max-1).join("").trim()+"…" : n; };
  const label=(a)=>short(a.name,18)+(a.uid ? " (UID "+a.uid+")" : "");
  const all=()=>accounts.value.length>1 ? " của mọi tài khoản" : "";
  // what is wrong with the accounts that are not on the screen
  const others=computed(()=>accounts.value.filter(a=>a.id!==account && a.trouble));
  const engine=computed(()=>live.status.engine||"STOPPED");
  const fresh=computed(()=>{ const at=live.state&&live.state.updated_at; if(!at) return "Chưa có dữ liệu";
   return alive() ? "Dữ liệu "+agoText(live.now-at) : "Dữ liệu lúc "+clock(at); });
  const doing=computed(()=>live.status.engine==="RUNNING" ? busyText(live.act&&live.act.busy, live.now) : "");
  const link=computed(()=>{ const h=live.health; if(!h || !alive()) return "";
   return h.degraded ? "Mất kết nối, đang thử lại" : "Kết nối tốt"+(h.recover_count ? ", đã phục hồi "+h.recover_count+" lần" : ""); });
  return { live, alive, busy, err, open, bye, dark, flip, act, app, engine, fresh, doing, link, NAME, COLOR, account, showAccount, accounts, short, label, all, others, TROUBLE };
 },
 template:`<header class="top">
  <div class="wrap topbar row apart" :class="{full:active==='territory', open}">
   <div class="row now"><span class="brand">NTA Agent</span>
    <select v-if="accounts.length>1" aria-label="Tài khoản" :value="account" @change="showAccount($event.target.value)" class="acc" :title="(accounts.find(a=>a.id===account)||{}).name"><option v-for="a in accounts" :key="a.id" :value="a.id">{{ label(a) }}{{ a.id===account ? "" : ", "+(NAME[a.engine]||a.engine).toLowerCase() }}</option></select>
    <b v-else-if="accounts.length" :title="accounts[0].name" style="white-space:nowrap">{{ label(accounts[0]) }}</b>
    <button v-for="a in others" :key="'t'+a.id" class="sm bad cut" :title="a.name+': '+(TROUBLE[a.trouble]||'cần xem')" @click="showAccount(a.id)">{{ short(a.name,12) }}: cần xem</button>
    <div class="stat"><div class="cut" :title="doing"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="5" :fill="COLOR[engine]"/></svg><b style="margin:0 10px 0 6px">{{ NAME[engine]||engine }}</b>{{ doing }}</div>
     <div class="mu cut" :title="fresh+(link ? '. '+link : '')"><span v-if="link" :class="{warn:live.health.degraded}">{{ link }}. </span>{{ fresh }}</div></div></div>
   <div class="row tight keys">
    <span v-if="bye" class="warn">{{ bye }}</span><span v-if="err" role="alert" class="bad">{{ err }}</span>
    <button class="go" :disabled="busy||alive()" @click="act('start')">Bật</button>
    <button v-if="engine!=='PAUSED'" :disabled="busy||!alive()" @click="act('pause')">Tạm dừng</button>
    <button v-else :disabled="busy" @click="act('resume')">Chạy tiếp</button>
    <button :disabled="busy||!alive()" @click="act('stop')">Dừng</button>
    <button @click="flip">{{ dark ? "Nền sáng" : "Nền tối" }}</button>
    <button @click="open=!open" :aria-expanded="open">Ứng dụng</button></div>
   <div v-if="open" class="row tight" style="flex:1 0 100%;justify-content:flex-end">
    <span class="mu">Cả hai việc này đều dừng agent{{ all() }}.</span>
    <button :disabled="busy" @click="app('restart')">Khởi động lại ứng dụng</button>
    <button class="no" :disabled="busy" @click="app('quit')">Thoát hẳn</button></div></div>
  <nav aria-label="Các mục" class="wrap sb" :class="{full:active==='territory'}"><div class="tabs" style="margin-left:-12px">
   <button v-for="t in tabs" :key="t.id" class="tab" :class="{on:t.id===active}" :aria-current="t.id===active?'page':null"
    @click="$emit('select',t.id)">{{ t.label }}<span v-if="(t.id==='talk'||t.id==='mail')&&live[t.id]&&live[t.id].unread" class="tag" style="margin-left:6px" :aria-label="live[t.id].unread+(t.id==='mail'?' thư chưa xong':' tin chưa đọc')">{{ live[t.id].unread }}</span></button></div></nav></header>`
};
