import { postJSON } from "../api.js";
import { live, alive, refresh } from "../live.js";
import { sections, sentAt, textWidth, MAX_LEN } from "../talkview.js";
const { ref, computed, watch, nextTick, onMounted } = window.Vue;
// Alliance, friends and private messages of the game. Only what the player sends here goes out.
export default {
 setup(){
  const cur=ref(""), text=ref(""), reply=ref(null), waiting=ref([]), err=ref(""), name=ref(""), adding=ref(null), box=ref(null);
  const V=computed(()=>live.talk||{channels:[]});
  const list=computed(()=>sections(V.value.channels));
  const chat=computed(()=>(V.value.channels||[]).find(c=>c.id===cur.value));
  const width=computed(()=>textWidth(text.value.trim()));
  const mine=computed(()=>waiting.value.filter(w=>w.channel===cur.value));
  const muted=computed(()=>(V.value.banned_until||0)>live.now&&chat.value&&chat.value.kind!=="friend");
  const why=computed(()=> !alive() ? "Bật agent để gửi tin." : muted.value ? "Tài khoản đang bị game cấm nói tới "+sentAt(V.value.banned_until,live.now)+"." : "");
  const down=()=>nextTick(()=>{ const b=box.value; if(b) b.scrollTop=b.scrollHeight; });
  const read=()=>{ if(chat.value) postJSON("/api/talk/read",{channel:cur.value}); };
  function open(id){ cur.value=id; reply.value=null; err.value=""; read(); down(); }
  // the agent answers each order in `results`; a message is shown greyed until then
  watch(V,(v)=>{ const res=Object.fromEntries((v.results||[]).map(r=>[r.id,r]));
   for(const w of waiting.value) if(res[w.id]&&!res[w.id].ok){ err.value="Không gửi được: "+res[w.id].error; if(w.channel===cur.value&&!text.value) text.value=w.text; }
   waiting.value=waiting.value.filter(w=>!res[w.id]);
   const a=adding.value&&res[adding.value]; if(a){ adding.value=null; if(a.ok){ name.value=""; open(a.channel); } else err.value="Không mở được PM: "+a.error; } });
  watch(()=>chat.value&&chat.value.msgs.length&&chat.value.msgs[chat.value.msgs.length-1].uid,()=>{ if(chat.value){ if(chat.value.unread) read(); down(); } });
  async function send(){
   const t=text.value.trim(); if(!t||why.value||width.value>MAX_LEN) return; err.value="";
   const r=await postJSON("/api/talk/send",{channel:cur.value,text:t,reply:reply.value?reply.value.uid:""});
   if(!(r&&r.ok)){ err.value=(r&&r.error)||"Không gửi được"; return; }
   waiting.value=[...waiting.value,{id:r.id,channel:cur.value,text:t}]; text.value=""; reply.value=null; down(); }
  async function add(){ if(!name.value.trim()) return; err.value="";
   const r=await postJSON("/api/talk/add",{name:name.value}); if(r&&r.ok) adding.value=r.id; else err.value=(r&&r.error)||"Không gửi được"; }
  async function alli(on){ err.value=""; const r=await postJSON("/api/talk/alliance",{on}); if(!(r&&r.ok)) err.value=(r&&r.error)||"Không đổi được"; await refresh.talk(); }
  function key(e){ if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){ e.preventDefault(); send(); } }
  onMounted(refresh.talk);
  return { V, live, cur, text, reply, mine, err, name, adding, box, list, chat, width, MAX_LEN, why, open, send, add, key, alli, alive, sentAt };
 },
 template:`<div class="split">
  <section class="pn col" style="flex:1 1 280px;max-width:420px">
   <div v-for="s in list" :key="s.kind"><div class="row apart keep" style="margin-bottom:6px"><h2>{{ s.title }}</h2><button v-if="s.kind==='alli'" class="sm" :aria-label="(V.alliance_on===false?'Bật':'Tắt')+' chat liên minh'" @click="alli(V.alliance_on===false)">{{ V.alliance_on===false ? "Bật" : "Tắt" }}</button></div>
    <button v-for="c in s.rows" :key="c.id" class="talkrow" :class="{sel:c.id===cur}" :aria-current="c.id===cur?'true':null" @click="open(c.id)">
     <span class="cut"><b>{{ c.name }}</b><span v-if="c.msgs.length" class="mu cut" style="display:block">{{ c.msgs[c.msgs.length-1].mine ? "Bạn: " : "" }}{{ c.msgs[c.msgs.length-1].text }}</span></span>
     <span v-if="c.unread" class="tag" :aria-label="c.unread+' tin chưa đọc'">{{ c.unread }}</span></button>
    <p v-if="!s.rows.length" class="mu">{{ s.kind==="alli"&&V.alliance_on===false ? "Đang tắt: agent bỏ qua tin liên minh. Bạn bè và PM vẫn hoạt động." : s.empty }}</p>
    <form v-if="s.kind==='pm'&&!V.guest" class="row tight keep" style="margin-top:8px" @submit.prevent="add"><input type="text" v-model="name" aria-label="Tên hoặc UID người muốn PM" placeholder="Tên hoặc UID" style="flex:1;min-width:0"><button :disabled="!alive()||!!adding||!name.trim()">{{ adding ? "Đang tìm…" : "Mở PM" }}</button></form>
    <p v-if="s.kind==='pm'&&V.guest" class="mu">Tài khoản khách không mở được PM mới.</p></div></section>
  <section class="pn col wide">
   <p v-if="err" role="alert" class="note">{{ err }}</p>
   <p v-if="!chat" class="mu">{{ (V.channels||[]).length ? "Chọn một cuộc trò chuyện." : "Chưa có dữ liệu. Agent phải đang chạy." }}</p>
   <template v-else><h2>{{ chat.name }}</h2>
    <div ref="box" class="talk" tabindex="0" :aria-label="'Tin nhắn với '+chat.name">
     <p v-if="!chat.msgs.length&&!mine.length" class="mu">{{ chat.kind==="friend"&&!chat.loaded&&alive() ? "Đang tải tin nhắn…" : "Chưa có tin nhắn nào." }}</p>
     <div v-for="m in chat.msgs" :key="m.uid" class="msg" :class="{mine:m.mine}"><div class="row apart keep mu"><span>{{ m.mine ? "Bạn" : m.name }}, {{ sentAt(m.at,live.now) }}</span><button v-if="!m.mine" class="link" @click="reply=m">Trả lời</button></div>
      <div v-if="m.reply" class="quote mu">{{ m.reply }}</div><div style="white-space:pre-wrap">{{ m.text }}</div></div>
     <div v-for="w in mine" :key="w.id" class="msg mine" style="opacity:.6"><span class="mu">Đang gửi…</span><div style="white-space:pre-wrap">{{ w.text }}</div></div></div>
    <p v-if="reply" class="row apart keep quote"><span class="mu cut">Trả lời {{ reply.name }}: {{ reply.text }}</span><button class="sm" @click="reply=null">Bỏ</button></p>
    <form class="row tight" @submit.prevent="send"><textarea v-model="text" @keydown="key" rows="2" :aria-label="'Nhắn tới '+chat.name" :placeholder="'Nhắn tới '+chat.name" style="flex:1 1 240px;min-width:0"></textarea>
     <button class="go" :disabled="!text.trim()||!!why||width>MAX_LEN">Gửi</button></form>
    <p class="mu" :class="{bad:width>MAX_LEN}">{{ why || (width>MAX_LEN ? "Quá dài "+(width-MAX_LEN)+" ký tự." : "Còn "+(MAX_LEN-width)+" ký tự. Game tính mỗi chữ có dấu là 2.") }}</p></template></section></div>`
};
