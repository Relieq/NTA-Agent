// What the agent will do with an equip under the criteria being edited, so the player
// reads it BEFORE saving. Mirrors execution/forge.py (unmet_stats, _satisfied_lines,
// next_recast): keep them in step. Pure.
export function goalLines(e, wishCount){
 const lines=(e.effects||[]).filter(x=>!x.smelted).length || (e.exclusive ? 2 : 1);
 return wishCount ? Math.min(lines, wishCount) : lines;
}
// d = {wish:[type], mins:{"<type>.value"|"<type>.odds"}, budget, fixator_budget}
export function forgePlan(e, d){
 const set=(k)=>{ const x=d.mins[k]; return x!=="" && x!=null; };
 const keys=(t)=>["value","odds"].filter(s=>set(t+"."+s));
 if(!d.wish.length || d.wish.some(t=>!keys(t).length)) return null;   // not savable yet
 const lines=(e.effects||[]).filter(x=>!x.smelted);
 const ok=lines.filter(x=>d.wish.includes(x.type) && keys(x.type).every(s=>x[s]>=Number(d.mins[x.type+"."+s])));
 if(ok.length>=goalLines(e, d.wish.length))
  return {kind:"met", text:"Món này đã đạt, agent sẽ không rèn và không khóa dòng nào."
   +(lines.length>ok.length ? " Muốn rèn dòng còn lại thì thêm hiệu ứng bạn muốn cho dòng đó." : "")};
 let fix=e.exclusive ? (e.fixator_per_recast||0) : 0, kind="roll", text="";
 if(e.exclusive){
  const locked=lines.find(x=>x.type===e.lock_effect);
  if(locked && !ok.includes(locked))
   return {kind:"blocked", text:"Agent sẽ không rèn: món đang khóa dòng không đạt tiêu chí «"+locked.text+"». Hãy đổi hoặc bỏ khóa trong game."};
  if(locked){ kind="keep"; text="Agent giữ khóa dòng «"+locked.text+"» và chỉ rèn dòng còn lại."; }
  else if(ok.length){ kind="lock"; fix+=1; text="Agent sẽ khóa dòng «"+ok[0].text+"» trước (khóa không tốn gì), rồi chỉ rèn dòng còn lại."; }
  else text="Chưa dòng nào đạt, agent sẽ rèn cả món. Dòng nào đạt trước sẽ được khóa, từ đó mỗi lần rèn tốn thêm 1 máy cố định.";
 } else text="Agent sẽ rèn lại, dòng hiện tại sẽ bị thay.";
 const iron=e.iron_cost||0;
 const times=Math.min(iron ? Math.floor(Number(d.budget||0)/iron) : Infinity, fix ? Math.floor(Number(d.fixator_budget||0)/fix) : Infinity);
 text+=" Mỗi lần tốn "+iron+" sắt"+(fix ? " và "+fix+" máy cố định" : "")+(Number.isFinite(times) ? ", ngân sách đủ "+times+" lần" : "")+".";
 return {kind, text, times};
}
