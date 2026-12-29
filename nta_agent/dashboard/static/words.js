import { cityName } from "./cityview.js";
// How the agent's data is said in words. Pure functions, no state of their own.
export const xy = (p) => (p && p.length ? "(" + p[0] + ", " + p[1] + ")" : "(?)");
export const cell = (i, mw = 600) => xy([i % mw, Math.floor(i / mw)]);
export const num = (n) => Number(n || 0).toLocaleString("vi-VN");
export const list = (a) => (a.length > 1 ? a.slice(0, -1).join(", ") + " và " + a[a.length - 1] : a[0] || "");
export function dur(s) {
 s = Math.max(0, Number(s) || 0); if (s < 60) return "dưới 1 phút";
 const m = Math.round(s / 60), h = Math.floor(m / 60);
 return h ? h + " giờ" + (m % 60 ? " " + (m % 60) + " phút" : "") : m + " phút";
}
export const clock = (ts) => new Date((ts || 0) * 1000).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
export const clocks = (ts) => new Date((ts || 0) * 1000).toLocaleTimeString("vi-VN");
export function agoText(s) { s = Math.max(0, Math.round(s)); return s < 90 ? s + " giây trước" : dur(s) + " trước"; }

export function troops(a) {
 const g = {}, ps = (a && a.pawns) || [];
 ps.forEach((p) => { (g[p.name] = g[p.name] || new Set()).add(p.lv); });
 const n = (k) => ps.filter((p) => p.name === k).length;
 return (Object.keys(g).map((k) => n(k) + " " + k + " cấp " + list([...g[k]].sort((x, y) => x - y))).join(", ") || "trống")
  + (ps.some((p) => p.hero) ? ", có tướng" : "");
}
const STATE = { 0: "Rảnh", 1: "Hành quân", 2: "Đang đánh" };
export const shortState = (a) => STATE[a.state] || (a.state_label ? a.state_label[0].toUpperCase() + a.state_label.slice(1) : "Bận");

// What an army is doing: {text, why, left, tone}. `act` = activity.json, `lv` = level of the rally cell.
export function doing(a, act, now, lv, mw = 600) {
 const d = act && act.armies && act.armies[a.uid], at = cell(a.index, mw), r = act && act.rally;
 if (!d) return { text: shortState(a) + " tại " + at, why: "", left: "", tone: a.state === 2 ? "bad" : a.state ? "good" : "mu" };
 const s = d.left_s == null ? null : d.left_s - (now - act.updated_at), left = s == null ? "" : s > 0 ? dur(s) : "sắp xong";
 const target = r ? "ô " + (lv ? "cấp " + lv + " " : "") + xy(r.xy) : "";
 if (d.kind === "fight") return { text: "Đang đánh tại " + at, why: "", left: "", tone: "bad" };
 if (d.kind === "march") {
  const via = d.stops > 0 ? "Qua " + d.stops + " điểm trung chuyển" : "";
  const why = { rally: "Hội quân để đánh " + target, level_trip: "Về thành nâng cấp", attack: "Đi chiếm ô này" }[d.why] || "";
  return { text: "Đang tới " + xy(d.to), why: [why, via].filter(Boolean).join(". "), left: s != null && s <= 0 ? "sắp tới" : left, tone: "good" };
 }
 if (d.kind === "level") return { text: "Nâng cấp ở thành", why: d.pawns ? "Chuyến này nâng " + d.pawns + " lính, xong sẽ quay lại nhóm" : "", left, tone: "" };
 if (d.kind === "wait_rally") {
  const late = r ? r.members.filter((m) => !m.arrived).map((m) => m.name) : [];
  return { text: "Chờ hội quân tại " + at, why: late.length ? "Đợi " + list(late) + " để đánh " + target : "Đã đủ đội, chuẩn bị đánh " + target, left: "", tone: "good" };
 }
 // on its way, but its march is not known yet (just sent, or right after a restart)
 if (d.kind === "busy" && a.state === 1) return { text: "Đang hành quân từ " + at, why: "", left: "", tone: "good" };
 if (d.kind === "busy") return { text: (d.state || "Bận") + " tại " + at, why: "", left: "", tone: "" };
 return { text: "Rảnh tại " + at, why: "", left: "", tone: "warn" };
}

// what a long choice is about, so a busy agent does not look stuck
export function busyText(b, now) {
 if (!b || now - b.since < 8) return "";
 return (b.what === "occupy_cell" ? "Đang chọn ô để đánh" : "Đang tính toán") + ", đã " + (now - b.since < 60 ? Math.floor(now - b.since) + " giây" : dur(now - b.since));
}
// Why a border cell was left alone. `v` = its last forecast, `max` = the loss the player allows.
export function whyCell(v, land, max) {
 if (land && land.block) return "Địa hình, không chiếm được.";
 if (!v) return "Chưa có dự đoán trong 6 giờ qua: không có đội rảnh, hoặc agent đã tìm được ô tốt hơn trước khi xét tới ô này.";
 const at = " (dự đoán lúc " + clock(v.at) + ")", group = v.group_until ? " Cả nhóm cùng đánh cũng chưa sạch, sẽ xét lại lúc " + clock(v.group_until) + ", hoặc sớm hơn nếu có thêm đội rảnh." : "";
 if (v.why === "avoid") return "Ô có loại quái bạn đang chặn (mã " + v.monster + ")" + at + ".";
 if (v.why === "protected") return "Ô gần thành của người chơi còn được bảo hộ, chưa đánh được. Agent sẽ xét lại sau " + clock(v.until) + " ngày " + new Date((v.until || 0) * 1000).toLocaleDateString("vi-VN", { day: "numeric", month: "numeric" }) + ".";
 if (v.why === "taken") return "Đội của bạn đang tới hoặc đang đánh ô này" + " (lúc " + clock(v.at) + ").";
 if (v.why === "rich_first") return "Ô cấp thấp, đang chờ: thể lực để dành cho các ô giàu đánh được (lúc " + clock(v.at) + ").";
 if (v.why === "save") return "Ô giàu, đang để dành tới khi thể lực hồi: đánh lúc hết thể lực thì không được rương (lúc " + clock(v.at) + ").";
 if (v.why === "lose") return "Các đội đã thử đều thua" + at + "." + group;
 if (v.loss > (max || 0)) return "Đánh được nhưng mất khoảng " + Math.ceil(v.loss) + "% quân, mức cho phép là " + (max || 0) + "%" + at + "." + group;
 return "Đánh được không mất quá mức cho phép, nhưng agent chọn ô khác tốt hơn trước" + at + ".";
}

const RES = { cereal: "lương", timber: "gỗ", stone: "đá", iron: "sắt", gold: "vàng", exp_book: "sách kinh nghiệm" };
export const resName = (k) => RES[k] || k;
// one fixed row per army on every page: the server's own order changes all the time
export const byName = (armies) => armies.slice().sort((a, b) => String(a.name || a.uid).localeCompare(String(b.name || b.uid), "vi", { numeric: true })
 || String(a.uid).localeCompare(String(b.uid)));
// events name armies by uid or by name; `nameArmies` is told the current names (live.js)
let armyNames = {};
export function nameArmies(armies) { armyNames = Object.fromEntries(armies.map((a) => [String(a.uid), a.name || a.uid])); }
const names = (a) => list((a || []).map((u) => armyNames[u] || String(u)));
const top = (o) => Object.entries(o || {}).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([k, n]) => k.replace(/:$/, "") + " " + n + " lần").join(", ");
const code = (d) => (d.ecode ? " (mã " + d.ecode + ")" : "");
const attack = (d) => names(d.order) + " đánh ô " + cell(d.target) + ", dự tính mất " + String(d.loss_percent ?? 0).replace(".", ",") + "% quân";
const FIGHT = "Đánh ô", MOVE = "Di chuyển", LEVEL = "Nâng cấp", MAKE = "Rèn, xây", WARN = "Cảnh báo", ERR = "Lỗi", REST = "Khác";
export const LOG_KINDS = [FIGHT, MOVE, LEVEL, MAKE, WARN, ERR, REST];
const DROP = { army_gone: "đội không còn", too_old: "quá lâu", moved_elsewhere: "đội đã được điều đi nơi khác", already_ours: "ô đã là của bạn", policy: "chính sách mới làm trận này mất thêm lính" };
const REFUSE = { 500081: "ô đã đủ số đội", 500080: "có đội đang ở Thao Trường" };
const EVENTS = {
 occupy_plan: (d) => [FIGHT, attack(d)], farm_plan: (d) => [FIGHT, attack(d)], dig_step: (d) => [FIGHT, "Dig: " + attack(d)],
 defend_border: (d) => [FIGHT, "Giữ biên: " + attack(d)], group_strike_attack: (d) => [FIGHT, "Cả nhóm: " + attack(d)],
 group_strike: (d) => [FIGHT, "Hội quân " + names(d.armies) + " để đánh ô cấp " + d.lv + " " + xy(d.xy)],
 group_strike_done: (d) => [FIGHT, "Ô hội quân " + xy(d.xy) + " đã xong"],
 group_strike_drop: (d) => [FIGHT, "Thôi hội quân đánh ô " + xy(d.xy) + ": " + (d.why || "")],
 full_group_wait: (d) => [FIGHT, "Ô cấp " + d.lv + " " + xy(d.xy) + " cần đủ nhóm mới đánh sạch: chờ " + names(d.armies) + ", tạm không nâng cấp thêm lính, tối đa " + d.minutes + " phút"],
 full_group_wait_end: (d) => [FIGHT, "Thôi chờ đủ nhóm cho ô " + xy(d.xy) + ": " + (d.why || "")],
 group_strike_scan: (d) => [FIGHT, "Chưa có ô giàu nào để hội quân, đã xét " + d.cands + " ô"],
 occupy_protected: (d) => [FIGHT, "Ô " + xy(d.target_xy) + " còn được bảo hộ nên chưa đánh được, bỏ qua ô này 30 phút"],
 occupy_refused: (d) => [FIGHT, "Máy chủ từ chối chiếm ô " + xy(d.target_xy) + ": " + (REFUSE[d.ecode] || "mã " + d.ecode)],
 cell_changed: (d) => [FIGHT, "Quái ở ô " + xy(d.xy) + " đã khác trước, agent chọn lại"],
 battle_loss: (d) => [WARN, "Mất " + d.self_dead + " lính tại ô " + cell(d.cell) + (d.aoe ? ", quái có chiêu diện rộng" : "")],
 policy_hold: (d) => [REST, "Chính sách bạn chọn sẽ gửi sau khoảng " + dur(d.wait_s) + ", chờ quân vào trận ở " + (d.cells_xy || []).map(xy).join(", ")],
 policy_sent: () => [REST, "Đã gửi chính sách bạn chọn lên game"],
 route: (d) => [MOVE, names(d.armies) + (d.attack ? " đi đánh " : " tới ") + xy(d.dest_xy) + ", dừng ở " + (d.stops_xy || []).map(xy).join(" rồi ")],
 route_leg: (d) => [MOVE, "Chặng " + xy(d.from_xy) + " tới " + xy(d.to_xy) + ", " + dur(d.game_s)],
 route_dropped: (d) => [MOVE, "Bỏ tuyến tới " + xy(d.dest_xy) + ": " + (DROP[d.why] || d.why)],
 route_leg_failed: (d) => [MOVE, "Chặng tới " + xy(d.to_xy) + " bị từ chối" + code(d) + (d.first ? ", đội đi thẳng tới đích" : ", agent sẽ tính lại")],
 dig_gather: (d) => [MOVE, names(d.armies) + " tập trung tại " + xy(d.to_xy)],
 rally: (d) => [MOVE, names(d.armies) + " về thành tập hợp để đánh ô " + xy(d.for_target_xy)],
 heal_divert: (d) => [MOVE, (d.army || "Một đội") + " ghé " + xy(d.to_xy) + " hồi máu"],
 spare_gather: (d) => [MOVE, "Gom đội lẻ " + names(d.armies)],
 level_trip: (d) => [LEVEL, d.army + " về thành nâng " + d.pawns + " lính, ở lại khoảng " + dur(d.stay_min * 60)],
 level_trip_done: (d) => [LEVEL, d.army + " xong chuyến nâng, " + d.leveled + " lính"],
 level_trip_wait: (d) => [LEVEL, (d.army || "Chuyến nâng") + (d.short ? " chờ " + d.short.map((k) => resName(k) + " (cần " + (d.need || {})[k] + ", có " + (d.have || {})[k] + ")").join(", ") : " bị từ chối" + code(d))],
 leveling: () => [LEVEL, "Đưa một lính vào hàng nâng cấp"],
 forge_recast: (d) => [MAKE, "Rèn lại một món, tốn " + (d.free ? "0" : d.iron) + " sắt" + (d.fixator ? " và " + d.fixator + " máy cố định" : "")],
 storage_relief: (d) => [MAKE, "Nâng " + (d.build_id === 2002 ? "Kho Lương" : "Kho") + " lên cấp " + d.level + (d.need ? " vì lính cần " + num(d.need) + " lương một lượt, nhiều hơn sức chứa" : " vì kho và túi rương đều đầy, vài giờ tới sẽ mất khoảng " + num(d.lost) + " " + resName(d.resource))],
 poor_wait: (d) => [REST, "Tạm ngưng đánh " + d.cells + " ô cấp 1–2: còn " + d.stamina + " thể lực, để cho các ô giàu cần " + d.need],
 stamina: (d) => [REST, d.why === "refill" ? "Thể lực đã hồi, giờ có " + d.now : d.why === "spent" ? "Chiếm ô tốn " + (d.was - d.now) + " thể lực, còn " + d.now : "Thể lực hiện có: " + d.now],
 rich_kept: (d) => [REST, "Để dành " + d.cells + " ô giàu tài nguyên tới khi thể lực hồi, vì đánh lúc này không được rương"],
 chests_held: (d) => [REST, "Giữ lại " + d.count + " rương chưa nhận để kho không bị đầy, nhận khi kho có chỗ hoặc khi túi lính sắp đầy"],
 forge: () => [MAKE, "Bắt đầu chế một món trang bị"],
 build_rejected: (d) => [MAKE, "Game từ chối xây công trình " + d.build_id + code(d)],
 city_building: (d) => [MAKE, "Bắt đầu xây " + cityName(d.id) + " tại " + cell(d.index)],
 decision_error: (d) => [ERR, "Lệnh của bạn không thực hiện được: " + (d.reason || d.error || "")],
 city_refused: (d) => [MAKE, "Game từ chối xây " + cityName(d.id) + " tại " + cell(d.index) + code(d) + ", đã bỏ khỏi hàng chờ"],
 hero_placed: (d) => [REST, "Đã đặt " + d.hero + " vào Tướng Điện"],
 hero_avatar: (d) => [REST, "Lính ở " + names([d.army]) + " đã hóa thân thành " + d.hero],
 hero_ready: (d) => [WARN, "Tướng " + d.hero + " đã hồi, chọn lại người lính hóa thân"],
 hero_dead: (d) => [WARN, "Tướng " + d.hero + " đã tử trận" + (d.until ? ", hồi lúc " + clock(d.until) : "")],
 hero_prison: (d) => [WARN, "Tướng " + d.hero + " bị giam" + (d.until ? ", được thả lúc " + clock(d.until) : "")],
 fort_wait: (d) => [MAKE, "Cứ Điểm " + cell(d.index) + " chờ tài nguyên"],
 threat_alert: (d) => [WARN, d.count + " điểm địch chạm biên" + (d.inside_count ? ", " + d.inside_count + " đã lọt vào trong" : "") + ", gần nhất " + d.nearest_dist + " ô"],
 incoming_attack: (d) => [WARN, "Quân " + (d.army || "địch") + " đang tới " + (d.target_is_main ? "thành chính" : "ô " + xy(d.target_xy)) + ", còn " + dur(d.eta_s)],
 connection_lost: () => [ERR, "Mất kết nối với máy chủ game"], recovered: () => [REST, "Đã nối lại với máy chủ game"],
 recover_retry: () => [ERR, "Thử nối lại chưa được"], started: () => [REST, "Agent bắt đầu chạy"],
 error_summary: (d) => [REST, !d.total ? "Kết thúc phiên chạy, không có lỗi" : "Kết thúc phiên chạy, " + d.total + " lỗi" + (top(d.by_ecode) ? ". Mã lỗi: " + top(d.by_ecode) : "") + (top(d.by_kind) ? ". Loại: " + top(d.by_kind) : "")],
 game_updated: (d) => [REST, "Đã cập nhật dữ liệu game lên " + (d.scripts_version || "bản mới") + ", agent khởi động lại"],
 game_update: (d) => [REST, (d.ok ? "Cập nhật dữ liệu game: " : "Chưa cập nhật được dữ liệu game: ") + (d.detail || "")],
 login_security_required: () => [ERR, "Máy chủ từ chối đăng nhập: xác minh thất bại (mã 500114)"],
 maintenance: (d) => [WARN, (d.why === "announced" ? "Máy chủ sắp bảo trì, agent đã thoát game" : "Máy chủ đang bảo trì, agent đã dừng") + (d.until ? ", dự kiến xong " + new Date(d.until * 1000).toLocaleString("vi-VN") : "")],
 maintenance_over: () => [REST, "Máy chủ đã mở lại, agent vẫn dừng"],
 login_elsewhere: () => [ERR, "Tài khoản đăng nhập ở máy khác, agent đã dừng"], other_banned: (d) => [ERR, "Agent dừng vì "+d+" bị game khóa"],
 emulator_busy: () => [REST, "Chờ bạn đóng game của tài khoản kia để đăng nhập lại"], emulator_free: () => [REST, "LDPlayer đã rảnh, đăng nhập lại"],
 server_kicked: () => [ERR, "Máy chủ đưa tài khoản ra khỏi game, agent đã dừng"],
 account_banned: () => [ERR, "Tài khoản game bị khóa, agent đã dừng"],
 free_wheel: (d) => [REST, "Quay vòng quay miễn phí, hôm nay " + d.today + " lượt"],
 brain_plan: (d) => [REST, "Bộ não " + (d.changed ? "đổi chiến thuật" : "xem lại, giữ nguyên chiến thuật") + (d.rationale ? ": " + d.rationale : "")],
 fort_scan: (d) => [REST, "Quét bản đồ: đang giữ " + d.owned + " ô"],
};
function raw(d) { return d == null ? "" : typeof d === "object" ? d.reason || d.rationale || JSON.stringify(d) : String(d); }
// event -> [category, text]; an event nobody described yet is shown as it is, never hidden
export function eventLine(e) {
 const d = e.detail && typeof e.detail === "object" ? e.detail : {};
 if (e.kind === "tick") return ["Lượt chạy", "Lượt " + e.i + ((e.fired || []).length ? ": " + e.fired.join(", ") : "")];
 if (e.kind.startsWith("expansion:")) return [FIGHT, attack(d)];
 const f = EVENTS[e.kind]; if (f) { try { return f(d); } catch (x) { /* fall through to the raw text */ } }
 const k = /error|refused|failed|fatal/.test(e.kind) ? ERR : /^(build|fort|forge|smelt|composition)/.test(e.kind) ? MAKE : REST;
 const t = raw(e.detail); return [k, e.kind + (t ? ": " + t : "")];
}
// routine lines that would drown the news on the overview
export const QUIET = new Set(["tick", "fort_scan", "brain_plan", "route_leg", "threat_alert", "lesson_recall", "group_strike_scan", "recover_retry", "keep_awake", "error_summary"]);
