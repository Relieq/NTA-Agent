// Player chat helpers (pure).
// The game's own length: ASCII counts 1, accented letters and the rest 2; 120 at most.
export const MAX_LEN = 120;
export function textWidth(s) { let n = 0; for (const c of s) { const r = c.codePointAt(0); n += (r >= 1 && r <= 126) || (r >= 65376 && r <= 65439) ? 1 : 2; } return n; }
const KINDS = [["alli", "Liên minh", "Chưa vào liên minh nào."], ["friend", "Bạn bè", "Chưa có bạn bè nào."], ["pm", "PM", "Chưa có PM nào."]];
const last = (c) => (c.msgs.length ? c.msgs[c.msgs.length - 1].at : 0);
// Three sections; the busiest first inside friends and PM, the alliance keeps the game's order.
export function sections(channels) {
 return KINDS.map(([kind, title, empty]) => { const rows = (channels || []).filter((c) => c.kind === kind);
  return { kind, title, empty, rows: kind === "alli" ? rows : rows.slice().sort((a, b) => last(b) - last(a) || a.name.localeCompare(b.name, "vi")) }; });
}
export function sentAt(at, now) { const d = new Date(at * 1000), t = d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
 return d.toDateString() === new Date(now * 1000).toDateString() ? t : t + " " + d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" }); }
