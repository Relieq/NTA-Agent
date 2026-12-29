import { account, keyOf, showAccount, withAccount } from "./account.js";
// the account shown was taken off the list (from another tab): go back to the first one
function gone(o){ if(o && o.unknown_account && account!=="main"){ showAccount("main"); return null; } return o; }
export async function getJSON(u){ try{ const r=await fetch(withAccount(u)); return gone(await r.json()); }catch(e){ return null; } }
export async function postJSON(u, body){
 try{ const r=await fetch(withAccount(u),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      // the page is newer than the running dashboard: it does not know this button yet
      if(r.status===404) return {ok:false,error:"Dashboard đang chạy bản cũ. Bấm Ứng dụng ở góc trên, chọn Khởi động lại ứng dụng, rồi bật lại agent."};
      return gone(await r.json()); }catch(e){ return null; }
}
export function usePolling(fn, ms){
 const { onMounted, onUnmounted } = window.Vue;
 onMounted(()=>{ fn(); const id=setInterval(fn, ms); onUnmounted(()=>clearInterval(id)); });
}
export function ago(ts){ if(!ts) return ""; const s=Math.max(0,Math.round(Date.now()/1000-ts)); return s+"s trước"; }
export function hms(ts){ return new Date((ts||0)*1000).toLocaleTimeString(); }

// "✖ Ẩn" on a notice: remembered per viewer in localStorage (a convenience, never state the
// agent needs). An entry expires after a week so a condition that comes back later shows again.
const HIDE_KEY=keyOf("nta.hidden"), HIDE_TTL_MS=7*86400*1000;
function loadHidden(){
 try{ const o=JSON.parse(localStorage.getItem(HIDE_KEY)||"{}"), now=Date.now();
      for(const k of Object.keys(o)) if(!(now-o[k]<HIDE_TTL_MS)) delete o[k];
      return o; }catch(e){ return {}; }
}
export function useHidden(prefix){
 const { ref } = window.Vue;
 const hidden=ref(loadHidden());
 const id=(t)=>prefix+":"+t;
 const isHidden=(t)=>!!hidden.value[id(t)];
 const save=(o)=>{ hidden.value=o; try{ localStorage.setItem(HIDE_KEY, JSON.stringify(o)); }catch(e){} };
 function hide(t){ save({...loadHidden(), [id(t)]:Date.now()}); }
 function showAll(){ const o=loadHidden(); for(const k of Object.keys(o)) if(k.startsWith(prefix+":")) delete o[k]; save(o); }
 const hiddenCount=()=>Object.keys(hidden.value).filter(k=>k.startsWith(prefix+":")).length;
 return { isHidden, hide, showAll, hiddenCount };
}
