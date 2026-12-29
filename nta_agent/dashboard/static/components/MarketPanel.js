import { live, alive } from "../live.js";
import { useErrand, spill, stock, ITEM } from "../errand.js";
import { dur, num } from "../words.js";
const { ref, reactive, computed, watch, onMounted } = window.Vue;
const ALL=[1,2,3,7,9,13,14], BASIC=[1,2,3];
const MODES=[["buy","Mua"],["sell","Đăng bán"],["swap","Đổi với hệ thống"],["give","Tặng"]];
// Trades are the player's alone: each is spelled out and confirmed; a gift names its receiver first.
export default {
 setup(){
  const mode=ref("buy"), sure=ref(""), want=ref(0), {busy,said,bad,order}=useErrand("market");
  const f=reactive({sell:2,count:"",buy:3,price:"",only:false}), s=reactive({sell:1,count:"",buy:2}), g=reactive({name:"",res:1,count:""}), to=ref(null);
  const V=computed(()=>live.market||{}), ready=computed(()=>alive()&&!busy.value&&V.value.closed==="");
  const n=(v)=>{ const x=Number(v); return Number.isInteger(x)&&x>0 ? x : 0; };
  const load=(t,c)=>c*((V.value.load||{})[t]||1), need=(l)=>Math.ceil(l/(V.value.carry||1000));
  const short=(t,c)=> c>stock(t) ? "Không đủ "+ITEM[t]+", đang có "+num(stock(t))+"." : "";
  const few=(l)=> need(l)>V.value.free ? "Cần "+need(l)+" thương nhân, đang rảnh "+V.value.free+"." : "";
  const offers=computed(()=>(V.value.offers||[]).filter(o=>(!o.until||o.until>live.now)&&(o.mine||!want.value||o.sell===want.value)));
  const others=computed(()=>offers.value.filter(o=>!o.mine).sort((a,b)=>a.price*(V.value.load||{})[a.buy]/(a.count*(V.value.load||{})[a.sell])-b.price*(V.value.load||{})[b.buy]/(b.count*(V.value.load||{})[b.sell])));
  const mine=computed(()=>offers.value.filter(o=>o.mine));
  const sellLoad=computed(()=>Math.max(load(f.sell,n(f.count)),load(f.buy,n(f.price))));
  const sellWhy=computed(()=> !n(f.count)||!n(f.price) ? "Nhập số lượng cho cả hai bên." : f.sell===f.buy ? "Hai bên phải khác loại." : short(f.sell,n(f.count))||few(sellLoad.value));
  const got=computed(()=>Math.floor(n(s.count)*(100-V.value.fee)/100));
  const swapWhy=computed(()=> V.value.left_today<=0 ? "Hôm nay đã hết lượt đổi." : n(s.count)<V.value.min ? "Nhập ít nhất "+V.value.min+"." : s.sell===s.buy ? "Hai bên phải khác loại." : short(s.sell,n(s.count)));
  const giveWhy=computed(()=> !g.name.trim() ? "Nhập tên hoặc UID người nhận." : !n(g.count) ? "Nhập số lượng." : short(g.res,n(g.count))||few(load(g.res,n(g.count))));
  const over=(t,c)=>{ const x=spill(t,c); return x ? " Kho không đủ chỗ, có thể mất "+num(x)+" "+ITEM[t]+"." : ""; };
  // changing anything takes back the question that was being confirmed
  watch([f,s,g,mode],()=>{ sure.value=""; to.value=null; }); watch(mode,()=>{ said.value=""; });
  function reload(){ if(ready.value) order("refresh"); }
  onMounted(reload); watch(()=>V.value.closed==="",(ok,was)=>{ if(ok&&!was) reload(); });
  async function buy(o){ sure.value=""; await order("buy",{uid:o.uid},"Đã mua, "+num(o.count)+" "+ITEM[o.sell]+" đang trên đường về."); }
  async function cancel(o){ sure.value=""; await order("cancel",{uid:o.uid},"Đã gỡ món hàng xuống."); }
  async function sell(){ sure.value=""; const r=await order("sell",{sell:f.sell,count:n(f.count),buy:f.buy,price:n(f.price),only_alliance:f.only&&!!V.value.can_limit},"Đã treo bán."); if(r.ok) f.count=f.price=""; }
  async function swap(){ sure.value=""; const r=await order("exchange",{sell:s.sell,count:n(s.count),buy:s.buy,get:got.value},"Đã đổi xong."); if(r.ok) s.count=""; }
  async function find(){ const r=await order("find",{name:g.name}); to.value= r.ok ? r.player : null; }
  async function give(){ const p=to.value; const r=await order("give",{to:p.uid,res:g.res,count:n(g.count)},"Đã gửi tặng "+p.name+"."); to.value=null; if(r.ok) g.count=""; }
  return { V, live, MODES, ALL, BASIC, ITEM, mode, sure, want, busy, said, bad, f, s, g, to, ready, n, stock, need, load, short, others, mine, sellLoad, sellWhy, got, swapWhy, giveWhy, over,
   reload, buy, cancel, sell, swap, find, give, alive, num, dur };
 },
 template:`<div class="col big"><div class="row apart"><h1>Chợ</h1><span v-if="V.closed===''" class="lead"><b>{{ V.free }}</b> <span class="mu">trên {{ V.total }} thương nhân đang rảnh</span></span></div>
  <p v-if="said" :role="bad?'alert':'status'" class="note">{{ said }}</p>
  <p v-if="V.closed===undefined" class="mu">Chưa có dữ liệu. Agent phải đang chạy.</p>
  <p v-else-if="V.closed" class="pn">{{ V.closed }}.</p>
  <template v-else><p v-if="!alive()" class="note">Bật agent để giao dịch.</p>
  <div class="row tight" role="group" aria-label="Việc ở chợ"><button v-for="m in MODES" :key="m[0]" :class="{sel:mode===m[0]}" :aria-pressed="mode===m[0]" @click="mode=m[0]">{{ m[1] }}</button></div>
  <template v-if="mode==='buy'"><section v-if="mine.length" class="pn"><h2 style="margin-bottom:8px">Hàng của bạn</h2>
    <div v-for="o in mine" :key="o.uid" class="li row apart"><span><b>{{ num(o.count) }} {{ ITEM[o.sell] }}</b> lấy <b>{{ num(o.price) }} {{ ITEM[o.buy] }}</b></span>
     <span class="row tight"><span class="mu" v-if="o.until">Tự gỡ sau {{ dur(o.until-live.now) }}</span><template v-if="o.cancel_until>live.now"><button v-if="sure!==o.uid" class="sm" :disabled="!ready" @click="sure=o.uid">Gỡ xuống</button><button v-else class="sm no" :disabled="!ready" @click="cancel(o)">Xác nhận gỡ</button></template></span></div></section>
   <section class="pn"><div class="row apart"><h2>Đang bán trên chợ</h2><button :disabled="!ready" @click="reload">{{ busy==="refresh" ? "Đang tải…" : "Tải lại" }}</button></div>
    <div class="row tight" style="margin:12px 0" role="group" aria-label="Lọc món cần mua"><button class="sm" :class="{sel:!want}" @click="want=0">Tất cả</button><button v-for="t in ALL" :key="t" class="sm" :class="{sel:want===t}" @click="want=t">{{ ITEM[t] }}</button></div>
    <p class="mu" style="margin-bottom:8px">{{ V.at ? "Cập nhật "+dur(Math.max(0,live.now-V.at))+" trước. Món rẻ nhất tính theo sức chở ở trên cùng." : "Bấm Tải lại để xem hàng." }}</p>
    <p v-if="V.at&&!others.length" class="mu">Không có món nào.</p>
    <div v-for="o in others" :key="o.uid" class="li"><div class="row apart"><span>Bạn nhận <b>{{ num(o.count) }} {{ ITEM[o.sell] }}</b>, bạn trả <b>{{ num(o.price) }} {{ ITEM[o.buy] }}</b><br><span class="mu">Người bán: {{ o.owner }}<template v-if="o.secs!==null">, hàng về thành bạn sau {{ dur(o.secs) }}</template></span></span>
      <span v-if="short(o.buy,o.price)" class="mu">{{ short(o.buy,o.price) }}</span><button v-else-if="sure!==o.uid" :disabled="!ready" @click="sure=o.uid">Mua</button></div>
     <template v-if="sure===o.uid"><p class="warn" style="margin:8px 0">Trả {{ num(o.price) }} {{ ITEM[o.buy] }} để lấy {{ num(o.count) }} {{ ITEM[o.sell] }} của {{ o.owner }}?{{ over(o.sell,o.count) }}</p><div class="row tight"><button class="go" :disabled="!ready" @click="buy(o)">Xác nhận mua</button><button @click="sure=''">Thôi</button></div></template></div></section></template>
  <section v-if="mode==='sell'" class="pn col" style="max-width:720px"><h2>Đăng bán</h2>
   <div class="row"><label>Bán<br><select v-model.number="f.sell"><option v-for="t in ALL" :key="t" :value="t">{{ ITEM[t] }}, có {{ num(stock(t)) }}</option></select></label><label>Số lượng<br><input type="number" min="1" v-model="f.count" style="width:130px"></label></div>
   <div class="row"><label>Muốn nhận<br><select v-model.number="f.buy"><option v-for="t in ALL" :key="t" :value="t">{{ ITEM[t] }}</option></select></label><label>Số lượng<br><input type="number" min="1" v-model="f.price" style="width:130px"></label></div>
   <label v-if="V.can_limit" class="row tight"><input type="checkbox" v-model="f.only">Chỉ liên minh thấy</label>
   <p class="mu">{{ sellWhy || "Cần "+need(sellLoad)+" thương nhân. Chỉ gỡ được trong 1 phút sau khi treo." }}</p>
   <div v-if="sure!=='sell'"><button class="go" :disabled="!ready||!!sellWhy" @click="sure='sell'">Đăng bán</button></div>
   <template v-else><p class="warn">Bán {{ num(n(f.count)) }} {{ ITEM[f.sell] }} lấy {{ num(n(f.price)) }} {{ ITEM[f.buy] }}?</p><div class="row tight"><button class="go" :disabled="!ready||!!sellWhy" @click="sell">Xác nhận bán</button><button @click="sure=''">Thôi</button></div></template></section>
  <section v-if="mode==='swap'" class="pn col" style="max-width:720px"><h2>Đổi với hệ thống</h2><p class="mu">Nhận ngay, không cần thương nhân, mất phí {{ V.fee }}%. Hôm nay còn {{ V.left_today }} lượt.</p>
   <div class="row"><label>Đổi<br><select v-model.number="s.sell"><option v-for="t in BASIC" :key="t" :value="t">{{ ITEM[t] }}, có {{ num(stock(t)) }}</option></select></label><label>Số lượng<br><input type="number" :min="V.min" v-model="s.count" style="width:130px"></label><label>Lấy<br><select v-model.number="s.buy"><option v-for="t in BASIC" :key="t" :value="t">{{ ITEM[t] }}</option></select></label></div>
   <p class="mu">{{ swapWhy || "Nhận được "+num(got)+" "+ITEM[s.buy]+"." }}</p>
   <div v-if="sure!=='swap'"><button class="go" :disabled="!ready||!!swapWhy" @click="sure='swap'">Đổi</button></div>
   <template v-else><p class="warn">Đổi {{ num(n(s.count)) }} {{ ITEM[s.sell] }} lấy {{ num(got) }} {{ ITEM[s.buy] }}?{{ over(s.buy,got) }}</p><div class="row tight"><button class="go" :disabled="!ready||!!swapWhy" @click="swap">Xác nhận đổi</button><button @click="sure=''">Thôi</button></div></template></section>
  <section v-if="mode==='give'" class="pn col" style="max-width:720px"><h2>Tặng tài nguyên</h2>
   <label>Người nhận<br><input type="text" v-model="g.name" placeholder="Tên hoặc UID" style="width:min(320px,100%)"></label>
   <div class="row"><label>Tặng<br><select v-model.number="g.res"><option v-for="t in ALL" :key="t" :value="t">{{ ITEM[t] }}, có {{ num(stock(t)) }}</option></select></label><label>Số lượng<br><input type="number" min="1" v-model="g.count" style="width:130px"></label></div>
   <p class="mu">{{ giveWhy || "Cần "+need(load(g.res,n(g.count)))+" thương nhân." }}</p>
   <div v-if="!to"><button class="go" :disabled="!ready||!!giveWhy" @click="find">{{ busy==="find" ? "Đang tìm…" : "Kiểm tra người nhận" }}</button></div>
   <div v-else class="inset col"><p>Người nhận: <b class="lead">{{ to.name }}</b><br><span class="mu">UID {{ to.uid }}, {{ to.ally ? "cùng liên minh" : "không cùng liên minh" }}<template v-if="to.secs!==null">, chở tới sau {{ dur(to.secs) }}</template></span></p>
    <p class="warn">Tặng {{ num(n(g.count)) }} {{ ITEM[g.res] }} cho {{ to.name }}? Tặng rồi không lấy lại được.</p>
    <div class="row tight"><button class="go" :disabled="!ready||!!giveWhy" @click="give">Xác nhận tặng {{ to.name }}</button><button @click="to=null">Thôi</button></div></div></section></template></div>`
};
