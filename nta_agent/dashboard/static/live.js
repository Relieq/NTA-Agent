// One shared copy of what the agent writes, polled once for every page of the dashboard.
import { getJSON } from "./api.js";
import { byName, nameArmies } from "./words.js";
const { reactive } = window.Vue;
export const MW = 600;
export const live = reactive({ now: Date.now() / 1000, status: { engine: "STOPPED" }, state: null, armies: [],
 act: null, forts: null, land: null, alerts: null, health: null, lobby: null, intel: null, profile: null, heroes: null, talk: null, mail: null, market: null, accounts: null });

async function put(key, url, pick) { const v = await getJSON(url); if (v) live[key] = pick ? pick(v) : v; }
export const refresh = {
 profile: () => put("profile", "/api/profile"), forts: () => put("forts", "/api/forts"),
 talk: () => put("talk", "/api/talk"), heroes: () => put("heroes", "/api/heroes"),
 mail: () => put("mail", "/api/mail"), market: () => put("market", "/api/market"),
 status: () => put("status", "/api/agent/status"), accounts: () => put("accounts", "/api/accounts", (v) => (v.accounts ? v : live.accounts)),
};
// Each source waits for its own last answer before asking again: a slow reply never piles up.
function every(ms, fn) { let busy = false; const run = async () => { if (busy) return; busy = true; try { await fn(); } finally { busy = false; } }; run(); return setInterval(run, ms); }
let started = false;
export function start() {
 if (started) return; started = true;
 setInterval(() => { live.now = Date.now() / 1000; }, 1000);
 every(1000, refresh.status);
 every(2000, () => Promise.all([
  put("state", "/api/state", (v) => (v.ok ? v : live.state)), put("act", "/api/activity"),
  put("armies", "/api/armies", (v) => { const a = byName(Array.isArray(v) ? v : v.armies || []); nameArmies(a); return a; }),
  put("alerts", "/api/alerts"), put("health", "/api/health"), refresh.talk(), refresh.mail(), refresh.market(), put("lobby", "/api/lobby")]));
 every(4000, () => Promise.all([refresh.forts(), refresh.heroes(), put("intel", "/api/intel")]));
 every(3000, refresh.accounts);
 every(20000, refresh.profile);
 every(60000, () => put("land", "/api/land"));
}
export const alive = () => ["RUNNING", "PAUSED"].includes(live.status.engine);

const KIND = ["lương", "gỗ", "đá"];
// land of a cell: null = outside the known window, {block} = impassable, else {lv, kind}
export function landOf(x, y) {
 const l = live.land; if (!l || !l.t || x < l.x0 || x > l.x1 || y < l.y0 || y > l.y1) return null;
 const c = l.t[(y - l.y0) * (l.x1 - l.x0 + 1) + x - l.x0];
 if (c === ".") return { block: true, lv: 0 }; if (c === "0") return { lv: 0, kind: "" };
 const n = c.charCodeAt(0) - 65; return { lv: n % 5 + 1, kind: KIND[Math.floor(n / 5)] };
}
