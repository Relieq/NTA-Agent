// Where the "raise a storage only as a last resort" rule stands, in the player's words.
// `st` = what the rule itself reported (state.storage); nothing is decided again here.
const RES = { cereal: "lương", timber: "gỗ", stone: "đá" };

export function storageView(st, now, { nm, num, dur }) {
 if (!st) return null;
 const age = Math.max(0, now - st.at), at = age < 90 ? "Số liệu vừa cập nhật." : "Số liệu cách đây " + dur(age) + ".";
 if (st.error) return { head: "Không tính được", note: st.error, tone: "warn", stores: [], at };
 const stage = String(st.stage || ""), build = stage.startsWith("build:") ? nm(Number(stage.slice(6))) : "";
 const idle = !stage, waiting = st.wait_until > now;
 const busy = build ? "đang ưu tiên " + build : { queue: "hàng đợi xây đang đầy", fort: "đang ưu tiên Cứ Điểm", city: "đang ưu tiên công trình tài nguyên", craft: "đang dành tài nguyên để rèn" }[stage] || "";
 const stores = (st.stores || []).map((s) => {
  const res = RES[s.resource], c = s.checks || {};
  const checks = [
   [res[0].toUpperCase() + res.slice(1) + " đầy từ 95%", c.full],
   ["Vừa phải nhận rương chịu lỗ vì túi lính gần đầy (30 phút qua)", st.bags_full],
   [st.free ? "Còn thể lực (đấu tự do không giới hạn)" : "Còn ít nhất 10 thể lực", c.stamina],
   ["Phần sẽ mất lớn hơn chi phí nâng (" + num(s.cost) + ")", c.spill],
   ["Không lấn vào tài nguyên của công trình sắp xây", c.spare],
   ["Đủ tài nguyên và điều kiện để nâng", c.ready && c.pay],
   ["Không còn công trình nào khác xây được" + (busy ? " (" + busy + ")" : ""), idle],
   ["Đã qua 6 giờ từ lần nâng trước", !waiting],
  ].map(([text, ok]) => ({ text, ok: !!ok }));
  const forecast = s.soldiers_wait ? "Lính đang chờ lương để hồi sinh hoặc chiêu mộ, nên lương không bị coi là thừa."
   : s.hours + " giờ tới: sản xuất " + num(s.made) + ", rương khoảng " + num(s.chests) + ", dự tính tiêu " + num(s.spend) + ". "
     + (s.lost ? "Sẽ mất khoảng " + num(s.lost) + " " + res + "." : "Không bị tràn.");
  return { id: s.build_id, title: nm(s.build_id) + " cấp " + s.lv, stock: num(s.have) + " / " + num(s.cap) + " " + res,
   forecast: (s.wanted ? "Một lượt cho lính cần " + num(s.wanted) + " lương, nhiều hơn sức chứa: sẽ nâng khi đủ điều kiện. " : "") + forecast,
   checks, ok: checks.every((x) => x.ok) || (s.small && idle && !waiting) };
 });
 const go = stores.filter((s) => s.ok).map((s) => s.title);
 const last = st.raised ? "Lần gần nhất: " + nm(st.raised.build_id) + " lên cấp " + st.raised.level + ", " + dur(Math.max(0, now - st.raised.at)) + " trước." : "Từ lúc bật agent chưa nâng kho theo cách này lần nào.";
 return { head: go.length ? "Đủ điều kiện nâng " + go.join(" và ") : "Chưa cần nâng kho", tone: go.length ? "good" : "", note: last, stores, at };
}
