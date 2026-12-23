import { getJSON, postJSON } from "../api.js";
import { live } from "../live.js";
const { ref, computed, nextTick, onMounted, onUnmounted } = window.Vue;
const SAMPLES=["Giải tán 2 lính thấp cấp của Đội 1","Đổi tên D1 thành Dự bị","Tạo 1 đội 9 lính song thương","Chuyển 2 lính từ CT sang D1"];
export default {
 setup(){
  const told=ref(null), log=ref([]), input=ref(""), busy=ref(false);
  const pending=ref(null);   // proposed renames awaiting the player's confirmation
  const strike=ref(null);    // proposed strike group awaiting confirmation
  const dismiss=ref(null);   // proposed dismissals awaiting confirmation (irreversible)
  const moves=ref(null);     // proposed pawn swaps/moves/reorders awaiting confirmation
  const box=ref(null);   // the conversation scrolls to its newest line
  function say(who,text){ log.value=[...log.value,{who,text}]; nextTick(()=>{ if(box.value) box.value.scrollTop=box.value.scrollHeight; }); }
  const tactics=computed(()=>told.value||live.profile||{});
  // what the CONFIRMED jobs did later (queue / dismissals): completions and, above all, failures
  let since=0, timer=null;
  async function pollNotices(){
   try{
    const r=await getJSON("/api/chat/notices?since="+since);
    if(r && r.items){ r.items.forEach(i=>say("Bộ não",i.text)); if(r.now) since=r.now; }
   }catch(e){}
  }
  onMounted(async()=>{ try{ const r=await getJSON("/api/chat/notices?since=1e12"); since=(r&&r.now)||Date.now()/1000; }catch(e){ since=Date.now()/1000; }
   timer=setInterval(pollNotices, 10000); });
  onUnmounted(()=>{ if(timer) clearInterval(timer); });
  async function send(){
   const msg=input.value.trim(); if(!msg) return;
   input.value=""; say("Bạn",msg); busy.value=true; pending.value=null; strike.value=null; dismiss.value=null; moves.value=null;
   const o=await postJSON("/api/chat",{message:msg});
   if(!o){ say("Bộ não","Lỗi mạng, chưa gửi được."); }
   else if(!o.ok){ say("Bộ não",(o.error||"lỗi")); }
   else{
    if(o.question) say("Bộ não",o.question);   // hỏi lại khi chưa chắc
    (o.notices||[]).forEach(n=>say("Bộ não",n));
    if(o.strike && (o.strike.targets||[]).length){
     strike.value=o.strike;                         // chờ Xác nhận
     say("Bộ não","Đề xuất tạo nhóm quân (xác nhận để thực hiện): "+o.strike.summary);
    }
    if((o.dismissals||[]).length){
     dismiss.value=o.dismissals;                    // chờ Xác nhận (không hoàn tác được)
     say("Bộ não","Đề xuất giải tán (không hoàn tác được, xác nhận để thực hiện):");
    }
    if((o.pawn_moves||[]).length){
     moves.value=o.pawn_moves;                      // chờ Xác nhận
     say("Bộ não","Đề xuất tráo/chuyển lính (xác nhận để thực hiện):");
    }
    if(o.needs_confirm && (o.renames||[]).length){
     pending.value=o.renames;                       // chờ Xác nhận
     say("Bộ não","Đề xuất đổi tên (xác nhận để thực hiện):");
    }
    if(o.rationale) say("Bộ não", o.rationale);
    if((o.applied_text||[]).length) say("Bộ não","Đã áp dụng: "+o.applied_text.join("; "));
    told.value={active:o.active,presets:o.presets,notes:o.notes}; }
   busy.value=false;
  }
  async function confirm(){
   busy.value=true;
   const o=await postJSON("/api/chat/confirm",{renames:pending.value.map(r=>({uid:r.uid,name:r.name}))});
   say("Bộ não", (o&&o.ok)? ("Đã xếp lệnh đổi tên "+(o.queued||[]).length+" đội, agent đổi khi đội rảnh (đội đang đánh/hành quân sẽ được đổi sau).")
                         : (((o&&o.error)||"lỗi")));
   pending.value=null; busy.value=false;
  }
  function cancel(){ pending.value=null; say("Bộ não","Đã hủy đổi tên."); }
  async function confirmStrike(){
   busy.value=true;
   const o=await postJSON("/api/chat/confirm",{strike_target:strike.value.targets});
   say("Bộ não", (o&&o.ok)? ("Đã giao mục tiêu gom quân: "+o.summary+". Agent sẽ dồn/chiêu mộ rồi đặt tên khi xong.")
                         : (((o&&o.error)||"lỗi")));
   strike.value=null; busy.value=false;
  }
  async function confirmDismiss(){
   const n=dismiss.value.reduce((s,d)=>s+d.count,0);
   if(!window.confirm("Giải tán "+n+" lính ở "+dismiss.value.length+" đội? Không hoàn tác được.")) return;
   busy.value=true;
   const o=await postJSON("/api/chat/confirm",{dismissals:dismiss.value.map(d=>({uid:d.uid,scope:d.scope,pawn_id:d.pawn_id,count:d.count}))});
   say("Bộ não", (o&&o.ok)? ("Đã xếp lệnh giải tán "+(o.queued||[]).length+" đội, agent thực hiện khi đội rảnh (đội đang đánh/hành quân sẽ chờ).")
                         : (((o&&o.error)||"lỗi")));
   dismiss.value=null; busy.value=false;
  }
  async function confirmMoves(){
   const conflict=moves.value.some(m=>(m.conflict||[]).length);
   if(conflict && !window.confirm("Việc này làm hỏng mục tiêu đội hình đang chạy, xác nhận sẽ hủy mục tiêu đó. Tiếp tục?")) return;
   busy.value=true;
   const o=await postJSON("/api/chat/confirm",{pawn_moves:moves.value.map(m=>m.spec)});
   say("Bộ não", (o&&o.ok)? ("Đã xếp lệnh cho "+(o.queued||[]).length+" thao tác, agent làm khi các đội rảnh và ở cùng ô."
                          +(o.cancelled_goal?" Đã hủy mục tiêu đội hình để composer không đổi ngược.":""))
                         : (((o&&o.error)||"lỗi")));
   moves.value=null; busy.value=false;
  }
  function cancelMoves(){ moves.value=null; say("Bộ não","Đã hủy tráo lính."); }
  function cancelDismiss(){ dismiss.value=null; say("Bộ não","Đã hủy giải tán."); }
  function cancelStrike(){ strike.value=null; say("Bộ não","Đã hủy tạo nhóm quân."); }
  return { tactics, box, SAMPLES, log, input, busy, send, pending, confirm, cancel, strike, confirmStrike, cancelStrike,
           dismiss, confirmDismiss, cancelDismiss, moves, confirmMoves, cancelMoves };
 },
 template:`<div class="split">
  <section class="pn col wide"><h2>Trò chuyện với bộ não</h2>
   <div ref="box" class="col" style="gap:10px;max-height:52vh;overflow:auto"><p v-if="!log.length" class="mu">Ra lệnh bằng lời. Việc nào thay đổi quân đều hiện ra để bạn xác nhận trước.</p>
    <div v-for="(m,i) in log" :key="i" :style="{maxWidth:'640px',alignSelf:m.who==='Bạn'?'flex-end':'flex-start',background:m.who==='Bạn'?'var(--soft)':'var(--bg)',borderRadius:'10px',padding:'12px 16px',overflowWrap:'anywhere'}"><span class="mu">{{ m.who }}</span><br>{{ m.text }}</div></div>
    <div v-if="strike" class="col" style="border:1px solid var(--accent);border-radius:10px;padding:16px;gap:10px"><b>Tạo nhóm quân</b><div v-for="(t,i) in strike.targets" :key="i">{{ t.armies }} đội, mỗi đội {{ t.size }} {{ t.name }}<span v-if="(t.names||[]).length" class="mu">, đặt tên {{ t.names.join(", ") }}</span></div><p class="mu">Agent dồn lính, chiêu mộ phần thiếu và giải tán lính cấp thấp thừa.</p><div class="row tight"><button class="go" :disabled="busy" @click="confirmStrike">Xác nhận</button><button :disabled="busy" @click="cancelStrike">Hủy</button></div></div>
    <div v-if="dismiss" class="col" style="border:1px solid var(--danger);border-radius:10px;padding:16px;gap:10px"><b class="bad">Giải tán</b><div v-for="(d,i) in dismiss" :key="i"><b>{{ d.name }}</b> <span class="mu">({{ d.troops }})</span>: {{ d.scope==="army" ? "giải tán cả đội, "+d.count+" lính" : "giải tán "+d.count+" lính"+(d.pawn_name ? " "+d.pawn_name : "")+" cấp thấp nhất" }}<div v-for="w in (d.warn||[])" :key="w" class="warn">{{ w }}</div></div><p class="mu">Không hoàn tác được. Chỉ áp dụng cho lính thường, không đụng tướng.</p><div class="row tight"><button class="no" :disabled="busy" @click="confirmDismiss">Xác nhận giải tán</button><button :disabled="busy" @click="cancelDismiss">Hủy</button></div></div>
    <div v-if="moves" class="col" style="border:1px solid var(--accent);border-radius:10px;padding:16px;gap:10px"><b>Tráo hoặc chuyển lính</b><div v-for="(m,i) in moves" :key="i">{{ m.label }}<div v-for="c in (m.conflict||[])" :key="c" class="warn">{{ c }}. Xác nhận sẽ hủy mục tiêu đội hình đang chạy.</div></div><p class="mu">Chọn lính cấp thấp nhất, không đụng tướng. Agent chờ các đội rảnh và ở cùng ô.</p><div class="row tight"><button class="go" :disabled="busy" @click="confirmMoves">Xác nhận</button><button :disabled="busy" @click="cancelMoves">Hủy</button></div></div>
    <div v-if="pending" class="col" style="border:1px solid var(--accent);border-radius:10px;padding:16px;gap:10px"><b>Đổi tên đội</b><div v-for="(r,i) in pending" :key="i"><b>{{ r.current_name||r.uid }}</b> <span class="mu">({{ r.troops }})</span> thành <b>{{ r.name }}</b></div><p class="mu">Agent đổi khi đội rảnh.</p><div class="row tight"><button class="go" :disabled="busy" @click="confirm">Xác nhận</button><button :disabled="busy" @click="cancel">Hủy</button></div></div>
   <div class="col" style="gap:6px"><label for="cmd">Lệnh mới</label><div class="row tight"><input id="cmd" type="text" v-model="input" @keydown.enter="send" placeholder="Ví dụ: giải tán 2 lính thấp cấp của Đội 1" style="flex:1 1 240px;min-width:0"><button class="go" :disabled="busy" @click="send">{{ busy ? "Đang xử lý…" : "Gửi lệnh" }}</button></div></div>
   <div class="row tight"><span class="mu">Mẫu:</span><button v-for="s in SAMPLES" :key="s" class="sm" @click="input=s">{{ s }}</button></div></section>
  <section class="pn col" style="flex:1 1 320px"><h2>Chiến thuật đang dùng</h2><p>Đội hình: <b>{{ tactics.active||"mặc định" }}</b></p>
   <div><span class="mu">Bộ đội hình đã lưu</span><br>{{ (tactics.presets||[]).join(", ")||"Chưa có" }}</div>
   <div><span class="mu">Ghi chú cho bộ não</span><div v-for="(n,i) in (tactics.notes||[])" :key="i">{{ n }}</div><div v-if="!(tactics.notes||[]).length">Chưa có ghi chú nào.</div></div></section></div>`
};
