// The territory map's canvas: view (pan/zoom), drawing and hit-testing. It knows nothing about
// the server; TerritoryPanel hands it `data` (setData) and `view` (what to show).
// white: the one colour far from the land, the borders and the outlines (also for colour-blind eyes)
const MARCH = "#ffffff";
export const MW = 600, ML = 30, MT = 18, R6 = 6;
const RES_ICON = { 3: "🌾", 4: "🪵", 5: "🪨" };
const STEPS = [1, 2, 5, 10, 20, 25, 50, 100];
const K = (x, y) => y * MW + x, kx = (i) => i % MW, ky = (i) => Math.floor(i / MW);
export const near4 = (i) => [i - 1, i + 1, i - MW, i + MW];
export const labelStep = (scale) => STEPS.find((s) => s * scale >= 56) || 100;
const wall = (c) => c.type == null || c.type === 1 || c.type === 2;   // only cities/forts are outlined

// Convex hull (Andrew's monotone chain) over [x,y] points: the outline of our connected land.
export function hull(p) {
 p = p.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
 const cr = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
 const half = (q) => { const h = []; for (const v of q) { while (h.length > 1 && cr(h[h.length - 2], h[h.length - 1], v) <= 0) h.pop(); h.push(v); } h.pop(); return h; };
 return half(p).concat(half(p.slice().reverse()));
}
// Where a marching army is now: a fraction of the way from path[0] to path[1].
export function progress(m, now) { return m.need_s > 0 ? Math.max(0, Math.min(1, 1 - (m.ends_at - now) / m.need_s)) : 1; }

export class TerrMap {
 constructor(view, landOf, onPaint) {
  this.v = view; this.landOf = landOf; this.scale = 0; this.ox = 0; this.oy = 0; this.hover = null; this.ptr = null;
  this.d = { main: 0, own: [], enemy: [], enemyCities: [], ally: [], allyCities: [], frontier: [], sites: [], forts: [], res: [], building: [], pending: [], troops: {}, marches: [], rally: null };
  this.tips = {}; this.queued = false; this.tipText = onPaint;
 }
 attach(cv) {
  this.cv = cv; this.onWheel = (e) => { e.preventDefault(); const p = this.at(e); this.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, p[0], p[1]); };
  cv.addEventListener("wheel", this.onWheel, { passive: false });
  if (window.ResizeObserver) { this.ro = new ResizeObserver(() => this.size()); this.ro.observe(cv); } this.size();
 }
 detach() { if (this.ro) this.ro.disconnect(); if (this.cv) this.cv.removeEventListener("wheel", this.onWheel); this.cv = null; }
 setData(d) {
  this.d = d; const mx = kx(d.main), my = ky(d.main); this.mx = mx; this.my = my;
  this.block = d.main ? [[mx, my], [mx + 1, my], [mx, my + 1], [mx + 1, my + 1]] : [];
  const S = (a) => new Set(a.map((c) => K(c[0], c[1])));
  this.own = S(d.own.concat(this.block)); this.enemy = S(d.enemy); this.ally = S(d.ally);
  this.frontier = S(d.frontier); this.forts = S(d.forts);
  // our cells CONNECTED to the main city; the others are drawn hollow so they stand out
  const core = new Set(this.block.map((c) => K(c[0], c[1]))), q = [...core];
  while (q.length) for (const n of near4(q.pop())) if (this.own.has(n) && !core.has(n)) { core.add(n); q.push(n); }
  this.core = core; const p = []; core.forEach((i) => { const x = kx(i), y = ky(i); p.push([x, -y], [x + 1, -y], [x, 1 - y], [x + 1, 1 - y]); });
  this.outline = p.length ? hull(p) : [];
  if (!this.scale) this.size(); this.paint();
 }
 size() {
  const cv = this.cv; if (!cv) return; const r = Math.min(2, window.devicePixelRatio || 1), w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;                                    // the tab is hidden
  if (this.w && (this.w !== w || this.h !== h)) { this.ox += (w - this.w) / 2; this.oy += (h - this.h) / 2; }
  this.w = w; this.h = h; this.dpr = r; cv.width = Math.round(w * r); cv.height = Math.round(h * r);
  if (!this.scale && this.d.main) { if (w < 600) this.home(17); else this.fit(); } else this.paint();
 }
 sx(x) { return this.ox + x * this.scale; }
 sy(y) { return this.oy + (MW - 1 - y) * this.scale; }
 mid(p) { return [this.sx(p[0]) + this.scale / 2, this.sy(p[1]) + this.scale / 2]; }
 inZone6(x, y) { return Math.max(this.mx - x, 0, x - this.mx - 1) + Math.max(this.my - y, 0, y - this.my - 1) <= R6; }
 fit() {
  if (!this.d.main || !this.w) return;
  const p = this.d.own.concat(this.d.frontier, [[this.mx - R6, this.my - R6], [this.mx + 1 + R6, this.my + 1 + R6]]);
  const xs = p.map((c) => c[0]), ys = p.map((c) => c[1]), a = Math.min(...xs) - 1, b = Math.max(...xs) + 1, c = Math.min(...ys) - 1, e = Math.max(...ys) + 1;
  const n = b - a + 1, m = e - c + 1; this.scale = Math.max(5, Math.min(60, Math.floor(Math.min((this.w - ML) / n, (this.h - MT) / m))));
  this.ox = ML + Math.floor((this.w - ML - n * this.scale) / 2) - a * this.scale;
  this.oy = MT + Math.floor((this.h - MT - m * this.scale) / 2) - (MW - 1 - e) * this.scale; this.paint();
 }
 center(x, y, s) { this.scale = s; this.ox = this.w / 2 - (x + .5) * s; this.oy = this.h / 2 - (MW - .5 - y) * s; this.paint(); }
 home(s = 26) { this.center(this.mx + .5, this.my + .5, s); }
 zoom(f, px, py) {
  if (px == null) { px = this.w / 2; py = this.h / 2; } const s = Math.max(5, Math.min(60, this.scale * f));
  this.ox = px - (px - this.ox) * s / this.scale; this.oy = py - (py - this.oy) * s / this.scale; this.scale = s; this.paint();
 }
 pan(dx, dy) { this.ox += dx; this.oy += dy; this.paint(); }
 at(e) { const r = this.cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
 cell(p) { const x = Math.floor((p[0] - this.ox) / this.scale), y = MW - 1 - Math.floor((p[1] - this.oy) / this.scale); return p[0] < ML || p[1] < MT || x < 0 || y < 0 || x >= MW || y >= MW ? null : K(x, y); }
 paint() { if (this.queued) return; this.queued = true; requestAnimationFrame(() => { this.queued = false; this.draw(); }); }

 draw() {
  const cv = this.cv; if (!cv || !this.w) return; const c = cv.getContext("2d"), s = this.scale, W = this.w, H = this.h, v = this.v, L = v.layers, d = this.d;
  c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0); c.setLineDash([]); c.globalAlpha = 1; c.fillStyle = "#0b1320"; c.fillRect(0, 0, W, H);
  if (!d.main) { c.fillStyle = "#a3adb8"; c.font = "14px system-ui"; c.textAlign = "left"; c.textBaseline = "top"; c.fillText("Chưa có dữ liệu bản đồ.", ML + 8, MT + 12); return; }
  const X = (x) => this.sx(x), Y = (y) => this.sy(y), see = (x, y) => X(x) > -s && X(x) < W && Y(y) > -s && Y(y) < H;
  c.save(); c.beginPath(); c.rect(ML, MT, W - ML, H - MT); c.clip();
  const box = (x, y, f) => { c.fillStyle = f; c.fillRect(X(x) + 1, Y(y) + 1, s - 2, s - 2); };
  const ring = (x, y, f, w, i) => { c.strokeStyle = f; c.lineWidth = w; c.strokeRect(X(x) + i, Y(y) + i, s - 2 * i, s - 2 * i); };
  const each = (a, f) => a.forEach((p) => { if (see(p[0], p[1])) f(p[0], p[1], p); });
  const text = (t, x, y, px, f, halo, bold) => { c.font = (bold ? "bold " : "") + px + "px system-ui"; c.textAlign = "center"; c.textBaseline = "middle"; const a = X(x) + s / 2, b = Y(y) + s / 2; if (halo) { c.lineWidth = 3; c.strokeStyle = "#0b1320"; c.strokeText(t, a, b); } c.fillStyle = f; c.fillText(t, a, b); };
  const cross = (x, y) => { c.strokeStyle = "#ff6a64"; c.lineWidth = 2; c.beginPath(); c.moveTo(X(x) + 3, Y(y) + 3); c.lineTo(X(x) + s - 3, Y(y) + s - 3); c.moveTo(X(x) + s - 3, Y(y) + 3); c.lineTo(X(x) + 3, Y(y) + s - 3); c.stroke(); };
  const dash = (a, f) => { c.setLineDash(a); f(); c.setLineDash([]); };
  // the city's speed zone: Manhattan distance <= 6 from the 2x2 block, outlined along CELL EDGES
  const Z = []; for (let y = this.my - R6; y <= this.my + 1 + R6; y++) for (let x = this.mx - R6; x <= this.mx + 1 + R6; x++) if (this.inZone6(x, y)) Z.push([x, y]);
  if (L.zone) { c.fillStyle = "rgba(245,233,0,0.10)"; Z.forEach((p) => c.fillRect(X(p[0]), Y(p[1]), s, s)); }
  each(d.own, (x, y) => { if (this.core.has(K(x, y))) box(x, y, "#199e70"); else { box(x, y, "#5a4a2a"); ring(x, y, "#e3b341", 1.5, 2); } });
  each(d.enemy, (x, y) => box(x, y, "#da3633")); each(d.ally, (x, y) => box(x, y, "#2f81f7"));
  d.allyCities.forEach((p) => { if (wall(p) && see(p.x, p.y)) ring(p.x, p.y, "#cfe3ff", 2, 3); });
  d.enemyCities.forEach((p) => { if (wall(p) && see(p.x, p.y)) ring(p.x, p.y, "#0b1320", 2, 3); });
  if (L.edge) dash([2, 2], () => each(d.frontier, (x, y) => ring(x, y, "#8b949e", 1, 2)));
  if (L.lv) each(d.frontier, (x, y) => { const l = this.landOf(x, y); if (!l || !l.lv) return;
   if (l.lv >= 3) { box(x, y, "rgba(255,209,102,0.26)"); ring(x, y, "#ffd166", 1.5, 1.5); if (s >= 9) text(String(l.lv), x, y, Math.max(9, Math.min(15, s - 4)), "#ffd166", false, true); }
   else if (s >= 14) text(String(l.lv), x, y, Math.min(11, s - 5), "#8b949e"); });
  // our own cells a farm (L), sawmill (G) or quarry (Đ) may stand on, with their level
  if (L.lv && s >= 14) each(d.sitesRes || [], (x, y, p) => { const l = this.landOf(x, y); if (l && l.lv) text((s >= 20 ? { 2201: "L", 2202: "G", 2203: "Đ" }[p[2]] : "") + l.lv, x, y, Math.min(12, s - 5), "#fff", false, l.lv >= 3); });
  this.block.forEach((p) => box(p[0], p[1], "#3987e5"));
  if (L.hull && this.outline.length > 2) dash([6, 4], () => { c.strokeStyle = "#39d0d8"; c.lineWidth = 2; c.beginPath(); this.outline.forEach((p, i) => c[i ? "lineTo" : "moveTo"](X(p[0]), this.oy + (MW - 1 + p[1]) * s)); c.closePath(); c.stroke(); });
  if (L.zone) dash([4, 3], () => { c.strokeStyle = "#F5E900"; c.lineWidth = 1.5; c.beginPath(); Z.forEach(([x, y]) => { const a = X(x), b = Y(y), seg = (p, q, r, t) => { c.moveTo(p, q); c.lineTo(r, t); };
   if (!this.inZone6(x + 1, y)) seg(a + s, b, a + s, b + s); if (!this.inZone6(x - 1, y)) seg(a, b, a, b + s); if (!this.inZone6(x, y + 1)) seg(a, b, a + s, b); if (!this.inZone6(x, y - 1)) seg(a, b + s, a + s, b + s); }); c.stroke(); });
  const fort = (x, y, icon = "🏯") => { box(x, y, "#8957e5"); ring(x, y, "#f5b301", s < 10 ? 1.5 : 2, 1.5); if (s >= 16) text(icon, x, y, Math.min(s - 3, 16), "#fff", true); else { c.fillStyle = "#f5b301"; c.beginPath(); c.arc(X(x) + s / 2, Y(y) + s / 2, Math.max(1.5, s / 5), 0, 7); c.fill(); } };
  const faded = (a, f) => { c.globalAlpha = a; f(); c.globalAlpha = 1; };
  each(d.forts, (x, y) => fort(x, y));
  each(d.res, (x, y, p) => { if (s >= 16) text(RES_ICON[p[2]] || "•", x, y, Math.min(s - 4, 14), "#fff"); else { c.fillStyle = "#f0e6d2"; c.beginPath(); c.arc(X(x) + s / 2, Y(y) + s / 2, Math.max(2, s / 4), 0, 7); c.fill(); c.strokeStyle = "#0b1320"; c.lineWidth = 1; c.stroke(); } });
  // where the next fort is worth a slot, best first; the picked one shows the rich cells it is for
  if (L.site) { const on = d.sites.find((p) => K(p.x, p.y) === v.sel); if (on) each(on.rich || [], (x, y) => { box(x, y, "rgba(255,140,80,0.30)"); ring(x, y, "#ff8c50", 1.5, 2); });
   d.sites.forEach((p, n) => { if (!see(p.x, p.y)) return; const r = Math.max(8, s * .62), a = X(p.x) + s / 2, b = Y(p.y) + s / 2; c.fillStyle = "#ff8c50"; c.strokeStyle = "#0b1320"; c.lineWidth = 2; c.beginPath(); c.arc(a, b, r, 0, 7); c.fill(); c.stroke(); text(String(n + 1), p.x, p.y, Math.round(r * 1.3), "#0b1320", false, true); }); }
  faded(.55, () => d.building.forEach((b) => { if (see(b.x, b.y)) { box(b.x, b.y, "#8957e5"); if (s >= 16) text("🏗", b.x, b.y, Math.min(s - 3, 16), "#fff"); } }));
  dash([3, 2], () => d.pending.forEach((b) => { if (see(b.x, b.y)) ring(b.x, b.y, "#8957e5", 2, 2); }));
  if (L.army) Object.values(d.troops).forEach((t) => { if (!see(t.x, t.y)) return; const f = t.state === 2 ? "#da3633" : t.state === 1 ? "#58a6ff" : "#c3c2b7"; ring(t.x, t.y, f, 2, 2); if (s >= 14) text(String(t.pawns), t.x, t.y, Math.min(13, s - 4), f, true, true); });
  // the path being drawn, then what past evaluations learned (kept until the player clears it)
  v.route.forEach((i, n) => { const x = kx(i), y = ky(i); if (!see(x, y)) return; box(x, y, "rgba(57,208,216,0.20)"); ring(x, y, "#39d0d8", 2, 2); if (s >= 20) text(String(n + 1), x, y, 10, "#39d0d8"); });
  Object.keys(v.marks).forEach((k) => { const m = v.marks[k], x = kx(+k), y = ky(+k); if (!see(x, y)) return;
   if (m.k === "hard") { cross(x, y); if (s >= 22 && m.loss != null) { c.font = "9px system-ui"; c.textAlign = "center"; c.textBaseline = "bottom"; c.fillStyle = "#ffb4b0"; c.fillText(Math.round(m.loss) + "%", X(x) + s / 2, Y(y) + s - 1); } }
   else { const f = m.why === "terrain" ? "#8b949e" : m.why === "enemy_near" ? "#ff9f1c" : "#da3633"; box(x, y, m.why === "terrain" ? "rgba(139,148,158,0.35)" : "rgba(218,54,51,0.18)"); ring(x, y, f, 2, 2); if (s >= 14) text("!", x, y, Math.min(14, s - 3), f, false, true); } });
  faded(.75, () => v.draftForts.forEach((i) => { if (see(kx(i), ky(i))) fort(kx(i), ky(i)); }));
  const g = v.dig; if (g) {
   (g.path || []).forEach(([x, y], n) => { if (!see(x, y)) return; ring(x, y, "#ff9f1c", 2, 2); if (!n && g.state === "active") box(x, y, "rgba(255,159,28,0.35)"); });
   faded(.6, () => each(g.forts || [], (x, y) => fort(x, y))); each(g.hard || [], cross);
   const t = g.target_xy; if (t && see(t[0], t[1])) { ring(t[0], t[1], "#ff9f1c", 3, 1); if (s >= 14) text("🎯", t[0], t[1], Math.min(s - 3, 16), "#fff"); }
  }
  if (L.go) this.marches(c, s); if (L.army || L.go) this.names(c, s);
  if (v.sel != null) ring(kx(v.sel), ky(v.sel), "#ffffff", 2, 0);
  if (this.hover != null) ring(kx(this.hover), ky(this.hover), "#58a6ff", 2, 1);
  c.restore(); this.rulers(c, s, W, H);
  const q = this.hover != null && this.ptr && this.tipText(this.hover); if (q) {
   c.font = "13px system-ui"; const w = c.measureText(q).width + 16, x = Math.max(4, Math.min(this.ptr[0] + 14, W - w - 4)), y = Math.min(this.ptr[1] + 14, H - 30);
   c.fillStyle = "#0d1117"; c.fillRect(x, y, w, 26); c.strokeStyle = "#3a4450"; c.lineWidth = 1; c.strokeRect(x + .5, y + .5, w - 1, 25); c.fillStyle = "#e6e6e6"; c.textAlign = "left"; c.textBaseline = "middle"; c.fillText(q, x + 8, y + 14); }
 }
 rulers(c, s, W, H) {
  c.fillStyle = "#0b1320"; c.fillRect(0, 0, W, MT); c.fillRect(0, 0, ML, H); c.fillStyle = "#a3adb8"; c.font = "11px ui-monospace,Consolas,monospace"; const step = labelStep(s);
  c.textAlign = "center"; c.textBaseline = "alphabetic"; for (let x = 0; x < MW; x += step) { const p = this.sx(x) + s / 2; if (p > ML && p < W) c.fillText(x, p, MT - 5); }
  c.textAlign = "right"; c.textBaseline = "middle"; for (let y = 0; y < MW; y += step) { const p = this.sy(y) + s / 2; if (p > MT && p < H) c.fillText(y, ML - 4, p); }
 }
 marches(c, s) {
  this.tips = {}; const r = this.d.rally;
  if (r) { const a = this.sx(r.xy[0]) - 2, b = this.sy(r.xy[1]) - 2, w = s + 4, q = Math.max(4, s * .35); c.strokeStyle = "#fff"; c.lineWidth = 2.5; c.beginPath();
   [[a, b, 1, 1], [a + w, b, -1, 1], [a, b + w, 1, -1], [a + w, b + w, -1, -1]].forEach((p) => { c.moveTo(p[0], p[1] + p[3] * q); c.lineTo(p[0], p[1]); c.lineTo(p[0] + p[2] * q, p[1]); }); c.stroke(); }
  this.d.marches.forEach((m) => {
   const P = m.path.map((p) => this.mid(p)); c.beginPath(); P.forEach((p, i) => c[i ? "lineTo" : "moveTo"](p[0], p[1])); c.strokeStyle = "rgba(11,19,32,0.75)"; c.lineWidth = 5; c.stroke(); c.strokeStyle = MARCH; c.lineWidth = 2; c.setLineDash([8, 4]); c.stroke(); c.setLineDash([]);
   P.slice(1, -1).forEach((p, n) => { const hub = this.forts.has(K(m.path[n + 1][0], m.path[n + 1][1])), r = Math.max(4, s * (hub ? .72 : .3)); c.fillStyle = "#0b1320"; c.beginPath(); c.moveTo(p[0], p[1] - r); c.lineTo(p[0] + r, p[1]); c.lineTo(p[0], p[1] + r); c.lineTo(p[0] - r, p[1]); c.closePath(); if (!hub) c.fill(); c.stroke(); });
   const f = progress(m, this.v.now()), u = P[0], w = P[1], x = u[0] + (w[0] - u[0]) * f, y = u[1] + (w[1] - u[1]) * f; this.tips[m.uid] = [x, y];
   c.save(); c.translate(x, y); c.rotate(Math.atan2(w[1] - u[1], w[0] - u[0])); c.fillStyle = MARCH; c.strokeStyle = "#0b1320"; c.lineWidth = 1.5; c.beginPath(); c.moveTo(8, 0); c.lineTo(-5, -6); c.lineTo(-5, 6); c.closePath(); c.fill(); c.stroke(); c.restore(); });
 }
 // name labels beside their cell, moved around until they cover neither a mark nor each other
 names(c, s) {
  if (s < 10) return; const L = this.v.layers, go = L.go ? this.d.marches : [], put = [], want = [];
  const fits = (r) => r[0] > ML && r[1] > MT && r[0] + r[2] < this.w && r[1] + r[3] < this.h && put.every((p) => r[0] >= p[0] + p[2] || p[0] >= r[0] + r[2] || r[1] >= p[1] + p[3] || p[1] >= r[1] + r[3]);
  if (L.site) this.d.sites.forEach((p) => { const q = this.mid([p.x, p.y]), r = Math.max(8, s * .62); put.push([q[0] - r, q[1] - r, 2 * r, 2 * r]); });
  if (L.army) Object.values(this.d.troops).forEach((t) => { put.push([this.sx(t.x), this.sy(t.y), s, s]); const l = t.armies.filter((a) => !go.some((m) => m.uid === a.uid)); if (l.length) want.push([l.map((a) => a.name).join(", "), this.mid([t.x, t.y]), s / 2]); });
  if (L.go) { const r = this.d.rally; if (r) { const p = this.mid(r.xy); put.push([p[0] - s / 2, p[1] - s / 2, s, s]); want.unshift([(r.fighting ? "Đang đánh " : "Hội quân ") + r.members.filter((m) => m.arrived).length + "/" + r.members.length, p, s / 2 + 2]); }
   go.forEach((m) => { const q = this.tips[m.uid]; if (!q) return; put.push([q[0] - 8, q[1] - 8, 16, 16]); want.push([m.name + (m.left ? ", " + m.left : ""), q, 8]); }); }
  c.font = "600 12px 'Be Vietnam Pro','Segoe UI',system-ui"; c.textBaseline = "middle"; c.textAlign = "left";
  want.forEach(([t, p, r]) => { if (p[0] < ML || p[1] < MT || p[0] > this.w || p[1] > this.h) return; const w = c.measureText(t).width + 10, h = 18; let best = null;
   for (const e of [4, 16, 30, 46]) { for (const o of [[r + e, -h / 2], [-r - e - w, -h / 2], [-w / 2, r + e], [-w / 2, -r - e - h], [r + e, r], [-r - e - w, r], [r + e, -r - h], [-r - e - w, -r - h]]) { const b = [p[0] + o[0], p[1] + o[1], w, h]; if (fits(b)) { best = b; break; } } if (best) break; }
   if (!best) return; put.push(best); const cx = Math.max(best[0], Math.min(p[0], best[0] + w)), cy = Math.max(best[1], Math.min(p[1], best[1] + h));
   if (Math.hypot(cx - p[0], cy - p[1]) > r + 8) { c.strokeStyle = "#e6edf3"; c.lineWidth = 1; c.beginPath(); c.moveTo(p[0], p[1]); c.lineTo(cx, cy); c.stroke(); }
   c.fillStyle = "rgba(13,17,23,0.92)"; c.fillRect(best[0], best[1], w, h); c.strokeStyle = "#3a4450"; c.lineWidth = 1; c.strokeRect(best[0] + .5, best[1] + .5, w - 1, h - 1); c.fillStyle = "#e6edf3"; c.fillText(t, best[0] + 5, best[1] + h / 2 + 1); });
 }
}
