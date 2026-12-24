"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { loadEngine } = require("../bundle");
const { installAssets } = require("../assets");
const { summarize } = require("../record-summary");
const { counterfactual, partition } = require("../counterfactual-core");

function load(name) {
  const raw = JSON.parse(
    fs.readFileSync(path.join(__dirname, "fixtures", name), "utf8"));
  return raw.record || raw;
}

function boot() {
  let req;
  try { req = loadEngine(); } catch { return null; }
  if (!globalThis.eventCenter) globalThis.eventCenter = { emit() {}, on() {}, off() {}, once() {} };
  if (!globalThis.mc) globalThis.mc = { getModel: () => ({}) };
  installAssets(undefined, req, { playerUid: "1000000000" });
  return req;
}

const ORDERS = ["tank_first", "dps_first", "auto"];

test("counterfactual returns a loss per order", (t) => {
  const req = boot();
  if (!req) { t.skip("engine not available"); return; }
  const out = counterfactual({ record: load("battle_1tile.json"), orders: ORDERS }, req);
  for (const o of ORDERS) {
    assert.ok(o in out.by_order, `has ${o}`);
    assert.strictEqual(typeof out.by_order[o].self_dead, "number");
    assert.strictEqual(typeof out.by_order[o].loss, "number");
  }
});

test("counterfactual is deterministic", (t) => {
  const req = boot();
  if (!req) { t.skip("engine not available"); return; }
  const rec = load("battle_lossy.json");
  const a = counterfactual({ record: rec, orders: ORDERS }, req);
  const b = counterfactual({ record: rec, orders: ORDERS }, req);
  assert.deepStrictEqual(a, b);
});

test("oracle: the 'auto' order reproduces every record's real losses", (t) => {
  const req = boot();
  if (!req) { t.skip("engine not available"); return; }
  for (const name of ["battle_1tile.json", "battle_lossy.json", "battle_reinforce.json"]) {
    const rec = load(name);
    const cf = counterfactual({ record: rec, orders: ["auto"] }, req);
    assert.strictEqual(cf.by_order.auto.self_dead, summarize(rec, req, {}).summary.self_dead, name);
  }
});

test("our armies keep their equipment, heroes and buffs in any order", (t) => {
  const req = boot();
  if (!req) { t.skip("engine not available"); return; }
  const rec = load("battle_reinforce.json");
  const real = rec.frames.flatMap((f) => (f.armys || []).concat(f.army ? [f.army] : []));
  const { ours } = partition(rec, req);
  assert.ok(ours.length >= 2);
  for (const o of ours) {
    const src = real.find((a) => a.uid === o.army.uid);
    o.army.pawns.forEach((p, i) => {
      assert.deepStrictEqual(p.equip, src.pawns[i].equip);
      assert.deepStrictEqual(p.portrayal, src.pawns[i].portrayal);
    });
    assert.ok(o.fighters.every((x) => !x.buffs.some((b) => b.type === 1001)));
  }
});
