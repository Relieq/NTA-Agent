"""The page of several accounts, run in Node: requests name the account, and every page
still compiles and draws."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path("nta_agent/dashboard/static").resolve()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


def _node(js):
    r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


PRE = """
import fs from "node:fs"; import vm from "node:vm";
const store = %(store)s, asked = []; let reloads = 0;
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
globalThis.location = { reload: () => { reloads++; } };
const dec = (v) => v.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
const el = () => ({ set innerHTML(v){ this.textContent = dec(v); const m = /foo="([^"]*)"/.exec(v);
  this.children = [{ getAttribute: () => dec(m ? m[1] : "") }]; }, textContent: "", children: [] });
globalThis.document = { createElement: el, addEventListener(){}, documentElement: { dataset: {}, classList: { toggle(){} } }, querySelector: () => null };
globalThis.window = globalThis; globalThis.addEventListener = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener(){} });
globalThis.fetch = async (u) => { asked.push(u); return { ok: true, json: async () => (%(reply)s) }; };
vm.runInThisContext(fs.readFileSync(%(vue)s, "utf8") + ";globalThis.Vue=Vue;");
"""


def _pre(store=None, reply=None):
    return PRE % {"store": json.dumps(store or {}), "reply": json.dumps(reply or {}),
                  "vue": json.dumps(str(STATIC / "vendor/vue.global.prod.js"))}


def _url(rel):
    return json.dumps((STATIC / rel).as_uri())


TALK = """
const { getJSON, postJSON } = await import(%s);
const { keyOf } = await import(%s);
await getJSON("/api/state"); await getJSON("/api/gameupdate?refresh=1"); await postJSON("/api/profile", {});
console.log(JSON.stringify({ asked, reloads, account: store["nta.account"], key: keyOf("nta.digMarks") }));
"""


def test_main_asks_as_before():
    out = _node(_pre() + TALK % (_url("api.js"), _url("account.js")))
    assert out["asked"] == ["/api/state", "/api/gameupdate?refresh=1", "/api/profile"]
    assert out["key"] == "nta.digMarks" and out["reloads"] == 0


def test_every_request_names_the_other_account():
    out = _node(_pre({"nta.account": "u10"}) + TALK % (_url("api.js"), _url("account.js")))
    assert out["asked"] == ["/api/state?account=u10", "/api/gameupdate?refresh=1&account=u10",
                            "/api/profile?account=u10"]
    assert out["key"] == "nta.digMarks@u10"


def test_account_taken_off_the_list_goes_back_to_main():
    out = _node(_pre({"nta.account": "u77"}, {"ok": False, "unknown_account": True})
                + TALK % (_url("api.js"), _url("account.js")))
    assert out["account"] == "main" and out["reloads"] >= 1


def test_no_page_goes_around_the_account():
    """A plain fetch would silently read the first account."""
    for p in (STATIC / "components").glob("*.js"):
        for call in re.findall(r"fetch\(([^)]*)", p.read_text(encoding="utf-8")):
            assert "withAccount(" in call or call == '"/api/app"', (p.name, call)


DRAW = """
const files = %s, bad = [];
const { live } = await import(%s);
live.accounts = { accounts: [{ id: "main", name: "A", android_user: 0, engine: "RUNNING", trouble: "" },
  { id: "u10", name: "B", android_user: 10, engine: "STOPPED", trouble: "banned" }], job: {}, found: [{ android_user: 11, name: "C", logged_in: false }] };
const warn = console.warn; console.warn = () => {};
for (const [name, url] of files) {
  try {
    const c = (await import(url)).default, render = Vue.compile(c.template);
    const props = {}; for (const k of Object.keys(c.props || {})) props[k] = k === "h" ? { skill: {}, strategies: [] } : undefined;
    const app = Vue.createApp(c); app._context.components = new Proxy({}, { get: () => ({}), has: () => true });
    const got = c.setup ? c.setup(props, { emit(){}, attrs: {}, slots: {} }) : {};
    const ctx = Vue.proxyRefs({ ...props, $emit(){}, $attrs: {}, $slots: {}, ...got });
    const seen = new Proxy(ctx, { has: (t, k) => typeof k === "string" && !k.startsWith("_") && !(k in globalThis && !(k in t)), get: (t, k) => {
      if (typeof k === "string" && !(k in t)) bad.push(name + ": " + k); return t[k]; } });
    Vue.openBlock && Vue.openBlock();
    try { render.call(seen, seen, []); } catch (e) { if (!/currentRenderingInstance|reading '(appContext|type|ctx|proxy|refs|\\\\$)|null/.test(e.message)) bad.push(name + "! " + e.message); }
  } catch (e) { bad.push(name + "!! " + e.message); }
}
console.warn = warn; console.log(JSON.stringify([...new Set(bad)])); process.exit(0);
"""


def test_every_page_compiles_and_uses_only_what_it_defines():
    files = [[p.stem, p.as_uri()] for p in sorted((STATIC / "components").glob("*.js"))]
    assert _node(_pre({"nta.account": "u10"}) + DRAW % (json.dumps(files), _url("live.js"))) == []
