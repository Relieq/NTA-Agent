"""Heroes for the dashboard: the Tướng Điện slots, a readable card per hero, and which
soldiers may become one. Pure views; the PLAYER picks, nothing here acts on its own.

Rules mirrored from the engine: a slot opens at a Tướng Điện level; a hero may be placed when
the barracks can recruit its troop type (an unrepaired portrait too, it only gives no stats)
and never leaves its slot again; one hero per army, never while the army marches."""
from __future__ import annotations

import re

HALL_ID, BARRACKS_ID = 2015, 2004
SLOT_LV = (1, 10, 15, 20)                 # HERO_SLOT_LV_COND
EMPTY, FREE, IN_ARMY, DEAD, PRISON = range(5)
STATE = {EMPTY: "Chưa chọn tướng", FREE: "Sẵn sàng hóa thân", IN_ARMY: "Đang hóa thân",
         DEAD: "Đã tử trận", PRISON: "Đang bị giam"}
_MARKUP = re.compile(r"</?c(?:olor=[^>]*)?>", re.IGNORECASE)


def _text(config, table: str, key) -> str:
    row = config.table(table).get(key) or {}
    return _MARKUP.sub("", row.get("vi") or row.get("en") or "").strip()


def _fill(text: str, params) -> str:
    for i, p in enumerate(params):
        text = text.replace("{%d}" % i, str(p))
    return text


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0


def _pick(values, i: int):
    parts = str(values or "").split("|")
    v = _num(parts[i]) if 0 <= i < len(parts) else 0
    return int(v) if v == int(v) else v


def _attrs(p: dict) -> list[list]:
    out = []
    for a in p.get("attrs") or []:
        arr = a.get("attr") if isinstance(a, dict) else a
        if isinstance(arr, (list, tuple)) and len(arr) >= 2:
            out.append([int(x or 0) for x in arr] + [0])
    return out


def _skill(config, sid: int, value) -> dict:
    row = config.table("portrayalSkill").get(sid) or {}
    params = []
    if row.get("value"):
        params.append(f"{value}{row.get('suffix') or ''}")
    if row.get("target"):
        params.append(row["target"])
    return {"name": _text(config, "portrayalSkillText", f"name_{sid}"),
            "text": _fill(_text(config, "portrayalSkillText", f"desc_{sid}"), params)}


def _strategy(config, sid: int, pawn_name: str) -> dict:
    row = config.table("strategy").get(sid) or {}
    n = int(_num(row.get("overlay"))) or 1
    params = [pawn_name] if str(row.get("target_id") or "").split(",")[0] == "10" else []
    for key, sfx in (("value", "v_suffix"), ("params", "p_suffix")):
        v = _num(row.get(key))
        if v:
            steps = "/".join(f"{v * i:g}" for i in range(1, n + 1))
            params.append((f"[{steps}]" if n > 1 else steps) + str(row.get(sfx) or ""))
    return {"text": _fill(_text(config, "strategyText", sid), params), "stack": n,
            "tier": int(_num(row.get("lv"))) or 1}


def hero_card(config, portrayal: dict) -> dict:
    """One hero, readable: troop type, bonus HP / attack, skill, strategies."""
    p = portrayal or {}
    hid = int(p.get("id", 0) or 0)
    base = config.table("portrayalBase").get(hid) or {}
    attrs = _attrs(p)
    level = int(p.get("level", 0) or 0) or (1 if attrs else 0)
    pawn = int(_num(base.get("avatar_pawn")))
    pawn_name = _text(config, "pawnText", f"name_{pawn}") or f"#{pawn}"
    q = max(0, level - 1)
    sid = int(_num(base.get("skill")))
    return {
        "id": hid, "name": _text(config, "portrayalText", f"name_{hid}") or f"#{hid}",
        "pawn_id": pawn, "pawn_name": pawn_name, "level": level,
        "quality": (_text(config, "ui", f"portrayal_quality_{level}") if level
                    else "Bức Họa Tàn Khuyết"),
        "hp": _pick(base.get("hp"), q) if level else 0,
        "attack": _pick(base.get("attack"), q) if level else 0,
        "skill": _skill(config, sid, _pick((config.table("portrayalSkill").get(sid) or {})
                                           .get("value"), q)),
        "strategies": sorted((_strategy(config, a[1], pawn_name) for a in attrs if a[0] == 2),
                             key=lambda s: s["tier"]),
    }


def _player(state) -> dict:
    raw = state.raw if isinstance(state.raw, dict) else {}
    return raw.get("player") or {}


def recruitable(state, config) -> set[int]:
    """Troop types the barracks can recruit (engine getCanRecruitPawns)."""
    p = _player(state)
    ids = {int(s["id"]) for s in (p.get("pawnSlots") or {}).values()
           if isinstance(s, dict) and s.get("id")}
    pawns = config.table("pawnBase")
    return ids | {int(i) for i in p.get("unlockPawnIds") or []
                  if int(_num((pawns.get(int(i)) or {}).get("spawn_build_id"))) == BARRACKS_ID}


def _left(ms, at, now: float) -> float:
    """Seconds left of a "surplus" the server gave (ms) at time ``at``."""
    return max(0.0, _num(ms) / 1000 - (now - (_num(at) or now)))


def slot_state(raw: dict, now: float) -> tuple[int, float]:
    """(state, seconds left of the wait) of one HeroSlotInfo."""
    if not (raw.get("hero") or {}).get("id"):
        return EMPTY, 0
    prison = raw.get("prison") or {}
    held = _left(prison.get("surplusTime"), raw.get("_at"), now)
    if prison.get("jailerUid") and held:
        return PRISON, held
    dead = _left(raw.get("reviveSurplusTime"), raw.get("_at"), now)
    if dead:
        return DEAD, dead
    return (IN_ARMY if raw.get("avatarArmyUID") else FREE), 0


def heroes_view(state, config, now: float) -> dict:
    """``{hall_lv, slots, choices}`` — ``choices``: heroes that may go into an empty slot, and
    owned ones that cannot yet (``why``)."""
    hall = max((int(b.lv) for b in state.builds or [] if int(b.id) == HALL_ID), default=0)
    by_lv = {h.lv: h.raw for h in state.heroes or []}
    slots, placed = [], set()
    for i, need in enumerate(SLOT_LV):
        raw = by_lv.get(need) or {}
        st, left = slot_state(raw, now)
        row = {"slot": i, "need_lv": need, "open": hall >= need, "state": st, "label": STATE[st]}
        if st != EMPTY:
            placed.add(int(raw["hero"]["id"]))
            row["hero"] = hero_card(config, raw["hero"])
            row["army_uid"] = str(raw.get("avatarArmyUID") or "") if st == IN_ARMY else ""
            if left:
                row["until"] = round(now + left)
        slots.append(row)
    user = state.user.raw if isinstance(state.user.raw, dict) else {}
    owned = {int(p.get("id", 0) or 0): p for p in user.get("portrayals") or []}
    can = recruitable(state, config)
    choices = []
    for hid, base in config.table("portrayalBase").items():
        if not isinstance(base, dict) or int(hid) in placed:
            continue
        card = hero_card(config, owned.get(int(hid)) or {"id": int(hid)})
        if card["pawn_id"] not in can:
            if not card["level"]:
                continue
            card["why"] = f"Chưa mở khóa {card['pawn_name']}"
        choices.append(card)
    choices.sort(key=lambda c: ("why" in c, -c["level"], c["pawn_id"], c["id"]))
    return {"hall_lv": hall, "slots": slots, "choices": choices}


def soldiers_for(pawn_id: int, armies: list[dict]) -> list[dict]:
    """Armies (dashboard rows) holding soldiers of the hero's troop type: ``pawns`` best
    first, ``why`` when that army cannot take a hero now."""
    out = []
    for a in armies or []:
        pawns = [p for p in a.get("pawns") or []
                 if int(p.get("id", 0) or 0) == int(pawn_id) and not p.get("hero")]
        if not pawns:
            continue
        row = {"army_uid": str(a.get("uid")), "army": a.get("name") or str(a.get("uid")),
               "index": int(a.get("index", 0) or 0),
               "pawns": [{"uid": str(p.get("uid")), "lv": int(p.get("lv", 0) or 0),
                          "equip": p.get("equip_name") or ""}
                         for p in sorted(pawns, key=lambda p: -int(p.get("lv", 0) or 0))]}
        if any(p.get("hero") for p in a["pawns"]):
            row["why"] = "đã có một tướng"
        elif int(a.get("state", 0) or 0):
            row["why"] = "đang hành quân" if int(a["state"]) == 1 else "đang đánh"
        out.append(row)
    return sorted(out, key=lambda r: ("why" in r, r["army"]))


def check_worship(view: dict, slot: int, hero_id: int) -> str:
    """Why this hero cannot go into this slot ('' = it can)."""
    s = next((s for s in view.get("slots") or [] if s["slot"] == slot), None)
    if s is None or not s["open"]:
        return "vị trí này chưa mở"
    if s["state"] != EMPTY:
        return "vị trí này đã có tướng"
    c = next((c for c in view.get("choices") or [] if c["id"] == hero_id), None)
    if c is None:
        return "không chọn được tướng này"
    return c.get("why") or ""


def check_avatar(view: dict, armies: list[dict], hero_id: int, army_uid: str,
                 pawn_uid: str) -> tuple[str, int]:
    """(why not or '', the army's cell) for turning this soldier into the hero."""
    s = next((s for s in view.get("slots") or []
              if (s.get("hero") or {}).get("id") == hero_id), None)
    if s is None:
        return "tướng này chưa ở Tướng Điện", 0
    if s["state"] != FREE:
        return "tướng này: " + s["label"].lower(), 0
    a = next((a for a in soldiers_for(s["hero"]["pawn_id"], armies)
              if a["army_uid"] == army_uid), None)
    if a is None or not any(p["uid"] == pawn_uid for p in a["pawns"]):
        return "không còn thấy người lính này trong đội", 0
    return (f"{a['army']} {a['why']}" if a.get("why") else ""), a["index"]


def changes(old: dict, new: dict) -> list[tuple[str, dict]]:
    """Events between two views, and ``back`` kept on the slot of a hero that may be used
    again after a death or a prison, until the player picks a soldier."""
    was = {(s.get("hero") or {}).get("id"): s for s in (old or {}).get("slots") or [] if s.get("hero")}
    out = []
    for s in new["slots"]:
        o = was.get((s.get("hero") or {}).get("id"))
        if not s.get("hero") or o is None:
            continue
        d = {"hero": s["hero"]["name"]}
        if s["state"] == FREE and (o["state"] in (DEAD, PRISON) or o.get("back")):
            s["back"] = True
            if not o.get("back"):
                out.append(("hero_ready", d))
        elif s["state"] == DEAD != o["state"]:
            out.append(("hero_dead", {**d, "until": s.get("until")}))
        elif s["state"] == PRISON != o["state"]:
            out.append(("hero_prison", {**d, "until": s.get("until")}))
    return out
