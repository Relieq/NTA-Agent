// Which account the page shows. Changing it reloads the page, so nothing of two accounts mixes.
const KEY = "nta.account";
function saved() { try { return localStorage.getItem(KEY) || "main"; } catch (e) { return "main"; } }
export const account = saved();
export function showAccount(id) { try { localStorage.setItem(KEY, id); } catch (e) {} location.reload(); }
// the account goes on every request; the first one is what the server takes without it
export function withAccount(u) {
 return account === "main" || !u.startsWith("/api/") ? u : u + (u.includes("?") ? "&" : "?") + "account=" + encodeURIComponent(account);
}
// a storage key that belongs to this account only
export const keyOf = (k) => account === "main" ? k : k + "@" + account;
export const TROUBLE = { captured: "thành chính bị chiếm", danger: "quân địch đang tới", crashed: "agent dừng vì lỗi",
 banned: "tài khoản bị khóa", login_elsewhere: "đang đăng nhập ở máy khác", server_kicked: "bị máy chủ đưa ra",
 other_banned: "đã dừng vì tài khoản khác bị khóa", emulator_busy: "đang chờ LDPlayer", maintenance: "máy chủ bảo trì",
 maintenance_over: "máy chủ đã mở lại", security: "không đăng nhập được", version: "cần cập nhật dữ liệu game" };
