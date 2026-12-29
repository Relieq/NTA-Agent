import { getJSON, postJSON, useHidden } from "../api.js";
import { live, alive } from "../live.js";
import { dur, xy } from "../words.js";
const { ref, computed, onMounted } = window.Vue;
const ROOM={0:"Tự do",1:"Tân thủ",2:"Xếp hạng"};
const roomName=(t)=>ROOM[t] ?? String(t);
const when=(s)=> s ? new Date(s*1000).toLocaleString("vi-VN",{hour:"2-digit",minute:"2-digit",day:"2-digit",month:"2-digit"}) : "?";
// Everything that needs the player's eyes first, on top of every page.
export default {
 emits:["go"],
 setup(){
  const upd=ref(null), updMsg=ref(""), showLog=ref(false);
  const hid=useHidden("upd");   // "Ẩn" on the new-version banner: hidden for that version only
  onMounted(async ()=>{ upd.value=await getJSON("/api/update/check"); });
  async function doUpdate(){
   if(!confirm("Cập nhật lên "+upd.value.update.version+"? Agent sẽ dừng, ứng dụng tự khởi động lại, mất khoảng 1 phút.")) return;
   const r=await postJSON("/api/update/apply",{});
   if(!(r&&r.ok)){ updMsg.value=(r&&r.error)||"Lỗi"; return; }
   // follow the update instead of a blind reload: wait for the app to come back and
   // compare its version; the old version back = the update was aborted -> show why
   const want=upd.value.update.version, t0=Date.now(); let wentDown=false;
   updMsg.value="Đang cập nhật…";
   const poll=async ()=>{
    let v=null; try{ const x=await fetch("/api/app"); v=x.ok ? await x.json() : null; }catch(e){ v=null; }
    if(!v){ wentDown=true; }
    else if(v.version===want){ updMsg.value="Đã cập nhật lên "+want+", đang tải lại…"; setTimeout(()=>location.reload(),1500); return; }
    else if(wentDown){ const lg=await getJSON("/api/update/log");
     updMsg.value="Cập nhật thất bại, ứng dụng đã mở lại bản "+v.version+". "+(((lg&&lg.lines)||[]).slice(-2).join(" | ")); return; }
    if(Date.now()-t0>180000){ updMsg.value="Quá lâu chưa thấy ứng dụng mở lại. Xem updater.log trong thư mục dữ liệu (%LOCALAPPDATA%/NTA-Agent/run)."; return; }
    setTimeout(poll,2000);
   };
   setTimeout(poll,2000);
  }
  // between matches the agent waits for the match the account applied to, or for the
  // player to apply to one — never on its own
  const pick=ref(null), lobbyMsg=ref("");
  const lobby=computed(()=> live.lobby && live.lobby.agent_running ? live.lobby : null);
  const chosen=computed({ get:()=> pick.value ?? ((lobby.value&&lobby.value.can_play)||[])[0] ?? null, set:(v)=>{ pick.value=v; } });
  const optLabel=(t)=>{ const r=((lobby.value&&lobby.value.rooms)||[]).find(x=>x.room_type===t);
   return roomName(t)+(r&&r.opens_at ? ", mở "+when(r.opens_at) : ""); };
  async function applyMatch(){
   const t=chosen.value; if(t==null){ lobbyMsg.value="Chọn chế độ trận trước"; return; }
   if(!confirm("Đăng ký trận "+roomName(t)+"? Sau khi đăng ký, agent sẽ tự vào khi trận mở.")) return;
   const r=await postJSON("/api/lobby/apply",{room_type:t});
   lobbyMsg.value=(r&&r.ok) ? "Đã gửi, agent đăng ký trong vài giây tới" : ((r&&r.error)||"Lỗi");
  }
  // the alerts of the OLD match are stale while waiting for the next one
  const waiting=computed(()=>!!(lobby.value && ["applied","not_applied"].includes(lobby.value.state)));
  const al=computed(()=> live.alerts||{});
  const eta=(h)=>{ const s=h.eta_s-(live.now-(al.value.updated_at||live.now)); return s>0 ? "tới sau khoảng "+dur(s) : "đã tới nơi"; };
  const crashed=computed(()=>live.status.engine==="CRASHED");
  const offline=computed(()=>alive() && live.health && live.health.degraded);
  async function clearBan(){
   if(!confirm("Tài khoản đã được nhà phát hành mở khóa rồi? Gỡ chốt xong agent vẫn dừng cho tới khi bạn bấm Bật.")) return;
   await postJSON("/api/agent/clear-ban",{}); const a=await getJSON("/api/alerts"); if(a) live.alerts=a;
  }
  // a hero that may fight again: the player picks the soldier, so say it until they do
  const back=computed(()=>((live.heroes&&live.heroes.slots)||[]).filter(s=>s.back).map(s=>s.hero.name));
  return { back, clearBan, live, upd, updMsg, hid, doUpdate, lobby, chosen, lobbyMsg, optLabel, applyMatch, when, waiting, al, eta, xy, crashed, offline, showLog };
 },
 template:`<div class="col banners">
  <div v-if="crashed" role="alert" class="banner bad"><div><strong>Agent dừng vì lỗi</strong><br>Bấm Bật để chạy lại, hoặc xem các dòng cuối của nhật ký lỗi.
    <pre v-if="showLog" class="err">{{ (live.status.log_tail||[]).join("\\n") }}</pre></div>
   <button v-if="(live.status.log_tail||[]).length" @click="showLog=!showLog">{{ showLog ? "Ẩn lỗi" : "Xem lỗi" }}</button></div>
  <div v-if="offline" role="status" class="banner warn"><div><strong>Mất kết nối với máy chủ game</strong><br>Agent đang thử nối lại.<template v-if="live.health.recover_count"> Đã tự phục hồi {{ live.health.recover_count }} lần trong phiên này.</template></div></div>
  <div v-if="al.login_block" role="alert" class="banner" :class="['maintenance','maintenance_over','login_elsewhere','emulator_busy'].includes(al.login_block.reason) ? 'warn' : 'bad'"><div>
   <template v-if="al.login_block.reason==='banned'"><strong>Tài khoản game đang bị khóa</strong><br>
    Agent đã dừng và không đăng nhập nữa.<template v-if="al.login_block.type"> Mã lý do {{ al.login_block.type }}.</template><template v-if="al.login_block.until"> Khóa tới {{ when(al.login_block.until) }}.</template> Mở game để xem lý do.</template>
   <template v-else-if="al.login_block.reason==='maintenance'"><strong>Máy chủ bảo trì</strong><br>
    Agent đã thoát game.<template v-if="al.login_block.starts"> Bắt đầu {{ when(al.login_block.starts) }}.</template><template v-if="al.login_block.until"> Dự kiến xong {{ when(al.login_block.until) }}.</template> Khi máy chủ mở lại, trang này sẽ báo.</template>
   <template v-else-if="al.login_block.reason==='maintenance_over'"><strong>Máy chủ đã mở lại sau bảo trì</strong><br>Agent vẫn đang dừng.</template>
   <template v-else-if="al.login_block.reason==='server_kicked'"><strong>Máy chủ đã đưa tài khoản ra khỏi game</strong><br>Agent đã dừng và không tự đăng nhập lại.</template>
   <template v-else-if="al.login_block.reason==='login_elsewhere'"><strong>Tài khoản đang đăng nhập ở máy khác</strong><br>Agent đã dừng để không giành với người đang chơi. Bấm Bật khi muốn agent chơi tiếp, lúc đó máy kia sẽ bị đẩy ra.</template>
   <template v-else-if="al.login_block.reason==='other_banned'"><strong>{{ al.login_block.detail }} đang bị game khóa</strong><br>Agent của tài khoản này cũng đã dừng để bạn quyết định. Muốn chạy tiếp thì bấm Bật.</template>
   <template v-else-if="al.login_block.reason==='emulator_busy'"><strong>Đang chờ bạn đóng game của tài khoản kia</strong><br>Agent cần LDPlayer để đăng nhập lại. Đóng game đang mở trong LDPlayer thì agent tự làm tiếp trong khoảng một phút.</template>
   <template v-else-if="al.login_block.reason==='security'"><strong>Máy chủ từ chối đăng nhập: xác minh thất bại (mã 500114)</strong><br>
    Có thể game đã bắt buộc đăng nhập bảo mật. Agent không tự vượt được, cần bạn quyết định hướng xử lý.</template>
   <template v-else><strong>Máy chủ báo phiên bản game quá cũ (mã 500060)</strong><br>
    Agent chưa tự cập nhật được: {{ al.login_block.detail }}. Agent sẽ thử lại sau mỗi 30 phút.</template></div>
   <button v-if="al.login_block.reason==='banned'" @click="clearBan">Đã được mở khóa</button></div>
  <template v-if="!waiting">
   <div v-if="al.level==='captured'" role="alert" class="banner bad"><div><strong>Thành chính đã bị chiếm</strong><br>
    Người chiếm: người chơi {{ al.captured.uid }}. Agent đã ngừng mọi hành động. Vào game để chọn tái lập thành, quyết toán hoặc chờ.</div></div>
   <div v-else-if="al.level==='danger'" role="alert" class="banner bad"><div><strong>Quân địch đang tiến vào: {{ al.incoming.length }} cánh quân</strong>
    <div v-for="h in al.incoming.slice(0,4)" :key="h.uid">{{ h.target_is_main ? "Thành chính" : "Ô "+xy(h.target_xy) }}, {{ eta(h) }}, từ người chơi {{ h.owner }}.</div></div></div>
   <div v-else-if="al.level==='warn' && al.approach && al.approach.approaching" role="status" class="banner warn"><div><strong>Địch áp sát thành chính</strong><br>
    {{ al.approach.near_count }} ô địch trong bán kính {{ al.approach.radius }} ô, gần nhất cách {{ al.approach.min_dist }} ô<template v-if="al.approach.nearest_xy"> tại {{ xy(al.approach.nearest_xy) }}</template>.</div></div>
  </template>
  <div v-if="!waiting && back.length" role="status" class="banner info"><div><strong>Tướng đã hồi: {{ back.join(", ") }}</strong><br>Chọn lại người lính để hóa thân.</div><button @click="$emit('go','hero')">Chọn lính</button></div>
  <div v-if="lobby && lobby.state==='applied'" role="status" class="banner info"><div><strong>Đang chờ trận mở</strong><br>
   Đã đăng ký trận {{ lobby.room_name }}, mở lúc {{ when(lobby.opens_at) }}. Agent tự vào khi trận mở, kiểm tra lại lúc {{ when(lobby.next_check_at) }}.</div></div>
  <div v-else-if="lobby && lobby.state==='not_applied'" role="status" class="banner warn"><div><strong>Tài khoản chưa ở trận nào</strong><br>
    Trận cũ đã kết thúc. Agent không tự đăng ký, bạn chọn chế độ rồi đăng ký.
    <template v-if="lobby.apply && !lobby.apply.ok"> Lần trước bị từ chối: {{ lobby.apply.error }}.</template> {{ lobbyMsg }}</div>
   <div class="row tight"><select v-model="chosen" aria-label="Chế độ trận"><option v-for="t in lobby.can_play" :key="t" :value="t">{{ optLabel(t) }}</option></select>
    <button @click="applyMatch" :disabled="lobby.apply_pending!==undefined">{{ lobby.apply_pending!==undefined ? "Đang gửi…" : "Đăng ký trận" }}</button></div></div>
  <div v-if="upd && upd.update && !hid.isHidden(upd.update.version)" role="status" class="banner info"><div><strong>Có bản NTA Agent {{ upd.update.version }}</strong><br>
    Đang dùng {{ upd.current }}. Agent sẽ dừng và ứng dụng tự khởi động lại, mất khoảng 1 phút. {{ updMsg }}</div>
   <div class="row tight"><button class="go" @click="doUpdate">Cập nhật</button>
    <a v-if="upd.update.page" :href="upd.update.page" target="_blank" rel="noopener">Xem thay đổi</a>
    <button @click="hid.hide(upd.update.version)" title="Bản mới hơn sẽ hiện lại">Ẩn</button></div></div>
 </div>`
};
