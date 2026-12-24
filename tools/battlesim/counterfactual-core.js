"use strict";
// Counterfactual: "would a different army order have lost fewer troops?"
// Replays the real record with ONLY the order of our armies changed. Everything else —
// equipment, heroes, policy buffs, entry points, seed, arrival frames, the enemy — is the
// record's own. (It used to rebuild a forecast from uid/id/lv/hp alone: a battle that lost
// 1 pawn was "best" at 28, live 2026-12-23.)
//
// Fidelity anchor: "auto" (the record's order) reproduces the record's real losses; the
// caller compares the two and trusts nothing when they differ.

const { runWithReinforce } = require("./reinforce");
const { recordToFrames } = require("./record-replay");

const S_RECORD_HP = 1001; // engine BuffType: max hp with the camp's strategies applied

function avgHp(army) {
  const pawns = army.pawns || [];
  if (!pawns.length) return 0;
  return pawns.reduce((s, p) => s + (p.hp[1] || p.hp[0] || 0), 0) / pawns.length;
}

// Reorder our armies so the LEAD (fights frame 0 alone) matches the order.
function ordered(ours, order) {
  const a = ours.slice();
  if (order === "tank_first") a.sort((x, y) => avgHp(y) - avgHp(x));   // beefiest leads
  else if (order === "dps_first") a.sort((x, y) => avgHp(x) - avgHp(y)); // squishiest leads
  // "auto" keeps the record's own order (lead army first, then waves)
  return a;
}

// An army that joined a running battle is recorded AFTER the strategies raised its hp
// (Fighter.updateStrategyEffect), the lead army before. Undo it, so that every army can
// take any place in the order and the engine applies the strategies itself.
function joining(f, army, fighters, req) {
  const AreaObj = req("AreaObj").default;
  const byUid = {};
  const clean = fighters.map((x) => {
    byUid[String(x.uid)] = x;
    return { uid: x.uid, camp: x.camp,
             buffs: (x.buffs || []).filter((b) => b.type !== S_RECORD_HP) };
  });
  const plain = new AreaObj().init({
    index: f.target, owner: "", hp: [0, 0], cityId: 0,
    armys: [{ ...army, pawns: army.pawns.map((p) => ({ ...p, buffs: [] })) }],
  });
  const pawns = army.pawns.map((p) => {
    const hp = p.hp || {};
    const cur = hp[0] || 0;
    const pawn = plain.getPawn(p.uid);
    if (!pawn) return { ...p, hp: [cur, hp[1] || cur] };
    pawn.addBuffs(clean.find((x) => x.uid === p.uid).buffs);
    const max = pawn.getMaxHp();
    const rec = ((byUid[String(p.uid)] || {}).buffs || []).find((b) => b.type === S_RECORD_HP);
    return { ...p, hp: [Math.min(max, Math.max(1, cur - (rec ? Math.max(0, rec.value - max) : 0))), max] };
  });
  return { army: { ...army, pawns }, fighters: clean, pawns };
}

// {ours: [{army, fighters, pawns}] in the record's order, f: the record's frames}
function partition(record, req) {
  const f = recordToFrames(JSON.parse(JSON.stringify(record)));
  const mine = new Set(f.fighters.filter((x) => x.camp === 2).map((x) => String(x.uid)));
  const isOurs = (a) => (a.pawns || []).some((p) => mine.has(String(p.uid)));
  const take = (army, fighters) => {
    const own = new Set(army.pawns.map((p) => String(p.uid)));
    return joining(f, army, fighters.filter((x) => own.has(String(x.uid))), req);
  };
  return {
    f,
    enemy: f.armys.filter((a) => !isOurs(a)),
    ours: f.armys.filter(isOurs).map((a) => take(a, f.fighters))
      .concat(f.waves.map((w) => take(w.army, w.fighters))),
  };
}

function fight(part, armies, req) {
  const { f, enemy } = part;
  let acc = 0;
  const seat = (x) => ({ ...x, attackIndex: ++acc, enterIndex: acc });
  const cl = (o) => JSON.parse(JSON.stringify(o)); // the engine writes into what it is given
  // as many armies at frame 0 as the record had, the others on its arrival frames
  const n = armies.length - f.waves.length;
  const lead = armies.slice(0, n);
  const fighters = lead.flatMap((a) => a.fighters.map(seat))
    .concat(f.fighters.filter((x) => x.camp !== 2).map(seat));
  const waves = armies.slice(n).map((a, i) => ({
    currentFrameIndex: f.waves[i].currentFrameIndex, army: cl(a.army),
    fighters: a.fighters.map(seat),
  }));
  return runWithReinforce({
    ...f, armys: cl(lead.map((a) => a.army).concat(enemy)), fighters: cl(fighters), waves: cl(waves),
  }, req);
}

function counterfactual(params, req) {
  const { record, orders } = params || {};
  const part = partition(record || {}, req);
  const out = { by_order: {} };
  for (const order of (orders || ["auto", "tank_first", "dps_first"])) {
    let r;
    try {
      r = fight(part, ordered(part.ours, order), req);
    } catch (e) {
      out.by_order[order] = { loss: 100, self_dead: -1, error: String(e && e.message || e) };
      continue;
    }
    const s = r.survivors && r.survivors.self;
    out.by_order[order] = s
      ? { loss: r.lossPercent, self_dead: Math.max(0, s.total - s.alive), is_win: !!r.isWin }
      : { loss: 100, self_dead: -1, error: "no result" };
  }
  return out;
}

module.exports = { counterfactual, partition, ordered };
