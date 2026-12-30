// Farm / sawmill / quarry on the map, in the player's words. Pure: `f` = /api/forts view,
// `builds` = our buildings, `nm(id)` = a building's name.
export const RES_CITY = { 2201: "Nông Trại", 2202: "Xưởng Cưa", 2203: "Mỏ Đá" };
export const cityName = (id) => RES_CITY[id] || "Cứ Điểm";
const RES = { 2201: "lương", 2202: "gỗ", 2203: "đá", timber: "gỗ", stone: "đá", cereal: "lương" };
const at = (rows, i) => (rows || []).find((r) => r.index === i);
export const costText = (cost) => Object.entries(cost || {}).map(([k, n]) => n + " " + (RES[k] || k)).join(", ");

// levels a building still asks for: "Kho Lương cấp 3 (đang cấp 2)"
export function needs(kind, builds, nm) {
 const lv = (id) => Math.max(0, ...(builds || []).filter((b) => b.id === id).map((b) => b.lv));
 return ((kind || {}).cond || []).filter(([id, n]) => lv(id) < n).map(([id, n]) => nm(id) + " cấp " + n + " (đang cấp " + lv(id) + ")");
}

// what may be built on cell `i`; null = nothing (not ours, no resource, already used)
export function offer(f, i, MW, builds, nm) {
 const s = (f.res_sites || []).find((r) => r[1] * MW + r[0] === i);
 if (!s || at(f.res_pending, i) || at(f.pending, i)) return null;
 const kind = (f.res_kinds || {})[s[2]] || {}, used = ((f.res_count || {})[s[2]] || 0) + (f.res_pending || []).filter((r) => r.id === s[2]).length;
 return { id: s[2], name: RES_CITY[s[2]], gain: "Thêm " + s[3] + " " + RES[s[2]] + " mỗi giờ", cost: costText(kind.cost), used, cap: kind.cap || 0,
  full: !!kind.cap && used >= kind.cap, need: needs(kind, builds, nm) };
}

// why our empty cell with land `l` takes no farm / sawmill / quarry; "" = it does, or it never could
export function tooLow(l) {
 const id = l && l.lv === 1 && Object.keys(RES_CITY).find((k) => RES[k] === l.kind);
 return id ? "Đất cấp 1 không xây được " + RES_CITY[id] + ", cần từ cấp 2." : "";
}

// one line per kind: standing + under construction, out of the cap
export function counts(f) {
 return Object.keys(RES_CITY).filter((id) => (f.res_kinds || {})[id]).map((id) => ({ id, name: RES_CITY[id], text: ((f.res_count || {})[id] || 0) + " trên " + f.res_kinds[id].cap }));
}

// why an ordered one has not started
export function waiting(f, r, builds, nm) {
 const need = needs((f.res_kinds || {})[r.id], builds, nm);
 return need.length ? "agent nâng " + need.join(", ") + " trước" : "chờ đủ tài nguyên";
}

// the building order / site on cell `i` that can still be stopped
export function stoppable(f, i) {
 const b = at(f.building, i) || at(f.res_building, i), p = at(f.pending, i) || at(f.res_pending, i);
 return b ? { name: cityName(b.id), running: true } : p ? { name: cityName(p.id), running: false } : null;
}
