"""Validate + clamp LLM-proposed profile edits before applying."""
from __future__ import annotations

import re
import types
import unicodedata

_ROLES = {"archer", "tank"}
_EXPANSION = {"none", "spiral", "octopus", "hybrid"}
_OCCUPY_ORDER = {"auto", "tank_first", "dps_first"}
_LESSON_TRIGGER_KEYS = {"monster_id", "resource", "goal"}


def _num(v, lo, hi, default):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _formation(f: dict, valid: set) -> dict:
    """Validate one formation (group/roles/onetile/composition) against real uids."""
    out: dict = {}
    if isinstance(f.get("group"), list):
        out["group"] = [str(u) for u in f["group"] if str(u) in valid]
    if isinstance(f.get("roles"), dict):
        out["roles"] = {str(u): r for u, r in f["roles"].items()
                        if str(u) in valid and r in _ROLES}
    if "onetile" in f:
        out["onetile"] = bool(f["onetile"])
    if isinstance(f.get("composition"), dict):
        comp: dict = {}
        for u, targets in f["composition"].items():
            if str(u) in valid and isinstance(targets, dict):
                comp[str(u)] = {str(pid): int(_num(c, 0, 10 ** 6, 0))
                                for pid, c in targets.items()}
        out["composition"] = comp
    return out


def sanitize_edits(edits: dict, profile, valid_army_uids, valid_build_ids=None, *,
                   allow_order: bool = False) -> dict:
    valid = {str(u) for u in (valid_army_uids or ())}
    out: dict = {}

    occ_in = edits.get("occupy") if isinstance(edits, dict) else None
    if isinstance(occ_in, dict):
        occ: dict = {}
        if "max_loss" in occ_in:
            occ["max_loss"] = _num(occ_in["max_loss"], 0, 100, profile.occupy["max_loss"])
        if "max_march_ms" in occ_in:
            occ["max_march_ms"] = int(_num(occ_in["max_march_ms"], 0, 10 ** 9, 0))
        if "expansion" in occ_in and str(occ_in["expansion"]) in _EXPANSION:
            occ["expansion"] = str(occ_in["expansion"])
        if "defend_border" in occ_in:                        # the player's switch
            occ["defend_border"] = bool(occ_in["defend_border"])
        if isinstance(occ_in.get("avoid_monsters"), list):   # guardians the player won't fight
            ids = []
            for x in occ_in["avoid_monsters"][:50]:
                try:
                    ids.append(int(x))
                except (TypeError, ValueError):
                    pass
            occ["avoid_monsters"] = sorted(set(ids))
        pol_in = occ_in.get("policy")
        # the global lead order is the player's (default "auto" = the sim decides per
        # battle, user 2026-09-27); only a situation-matched lesson may carry one
        if (allow_order and isinstance(pol_in, dict) and "order" in pol_in
                and str(pol_in["order"]) in _OCCUPY_ORDER):
            occ["policy"] = {"order": str(pol_in["order"])}
        loot_in = occ_in.get("loot")
        if isinstance(loot_in, dict):
            loot: dict = {}
            if "enabled" in loot_in:
                v = loot_in["enabled"]
                loot["enabled"] = (v.lower() in ("1", "true", "yes")
                                   if isinstance(v, str) else bool(v))
            if "min_reward_per_chest" in loot_in:
                loot["min_reward_per_chest"] = _num(loot_in["min_reward_per_chest"], 0, 10 ** 9, 0)
            if loot:
                occ["loot"] = loot
        if occ:
            out["occupy"] = occ

    army_in = edits.get("army") if isinstance(edits, dict) else None
    if isinstance(army_in, dict):
        army: dict = _formation(army_in, valid)  # flat group/roles/onetile/composition
        # strike_target: the composition goal (list of {pawn_id, armies, size}) the
        # ArmyComposer reconciles toward. Validate shape; [] clears the goal.
        if isinstance(army_in.get("strike_target"), list):
            st = []
            for t in army_in["strike_target"]:
                if isinstance(t, dict) and t.get("pawn_id"):
                    pid = int(_num(t["pawn_id"], 1000, 99999, 0))
                    if pid:
                        st.append({"pawn_id": pid,
                                   "armies": int(_num(t.get("armies", 1), 1, 20, 1)),
                                   "size": int(_num(t.get("size", 9), 1, 9, 9))})
            army["strike_target"] = st
        if isinstance(army_in.get("presets"), dict):
            presets = {str(n): _formation(f, valid) for n, f in army_in["presets"].items()
                       if isinstance(f, dict)}
            if presets:
                army["presets"] = presets
        if "active" in army_in:
            name = str(army_in["active"])
            known = set(army.get("presets") or {}) | set(profile.army.get("presets") or {})
            if name == "" or name in known:
                army["active"] = name
        if army:
            out["army"] = army

    lv_in = edits.get("leveling") if isinstance(edits, dict) else None
    if isinstance(lv_in, dict):
        lv: dict = {}
        if "enabled" in lv_in:
            v = lv_in["enabled"]
            lv["enabled"] = (v.lower() in ("1", "true", "yes")
                             if isinstance(v, str) else bool(v))
        if "target_lv" in lv_in:
            lv["target_lv"] = int(_num(lv_in["target_lv"], 0, 1000, 0))
        if "max_leveling" in lv_in:
            lv["max_leveling"] = int(_num(lv_in["max_leveling"], 1, 50, 1))
        if isinstance(lv_in.get("groups"), list):
            groups = []
            for g in lv_in["groups"][:4]:
                if not isinstance(g, dict):
                    continue
                uids = [str(u) for u in (g.get("armies") or []) if str(u) in valid_army_uids]
                if not uids:
                    continue
                groups.append({"armies": uids[:10],
                               "mode": "buffer" if g.get("mode") == "buffer" else "direct",
                               "target_lv": int(_num(g.get("target_lv", 0), 0, 1000, 0))})
            lv["groups"] = groups
        if lv:
            out["leveling"] = lv

    rev_in = edits.get("revive") if isinstance(edits, dict) else None
    if isinstance(rev_in, dict) and "enabled" in rev_in:
        v = rev_in["enabled"]
        on = v.lower() in ("1", "true", "yes") if isinstance(v, str) else bool(v)
        # the brain may switch reviving ON, never OFF: it switched it off on "tight resources"
        # (2026-10-16) and the dead pawns stayed in the infirmary; only the player turns it off
        if on:
            out["revive"] = {"enabled": True}

    lg_in = edits.get("logistics") if isinstance(edits, dict) else None
    if isinstance(lg_in, dict):
        lg: dict = {}
        if "enabled" in lg_in:
            v = lg_in["enabled"]
            lg["enabled"] = (v.lower() in ("1", "true", "yes")
                             if isinstance(v, str) else bool(v))
        if "target" in lg_in:
            lg["target"] = int(_num(lg_in["target"], 1, 50, 9))
        if "heal_skip_frac" in lg_in:
            lg["heal_skip_frac"] = _num(lg_in["heal_skip_frac"], 0, 1, 0.2)
        if "min_shortfall" in lg_in:
            lg["min_shortfall"] = int(_num(lg_in["min_shortfall"], 1, 50, 1))
        if isinstance(lg_in.get("exclude"), list):
            lg["exclude"] = [str(u) for u in lg_in["exclude"] if str(u) in valid]
        # redeploy: only known army uids -> a positive cell index
        if isinstance(lg_in.get("redeploy"), dict):
            rd = {}
            for uid, idx in lg_in["redeploy"].items():
                if str(uid) in valid:
                    n = int(_num(idx, 0, 10 ** 9, 0))
                    if n > 0:
                        rd[str(uid)] = n
            lg["redeploy"] = rd
        if lg:
            out["logistics"] = lg

    if isinstance(edits.get("advice"), list):
        advice = []
        for a in edits["advice"]:
            if isinstance(a, dict) and str(a.get("text", "")).strip():
                advice.append({"text": str(a["text"]).strip()[:200],
                               "why": str(a.get("why", "")).strip()[:200]})
        if advice:
            out["advice"] = advice[:10]

    if isinstance(edits.get("notes"), list):
        out["notes"] = [str(s).strip()[:200] for s in edits["notes"] if str(s).strip()][:20]

    # build.order/skip (the dashboard edits this; the brain must NOT — it strips
    # build from its own edits before calling here, see BrainService.tick).
    build_in = edits.get("build") if isinstance(edits, dict) else None
    if isinstance(build_in, dict) and valid_build_ids is not None:
        valid_b = {int(x) for x in valid_build_ids}
        b: dict = {}
        for key in ("order", "skip"):
            if isinstance(build_in.get(key), list):
                b[key] = [int(x) for x in build_in[key]
                          if isinstance(x, int) and int(x) in valid_b]
        if b:
            out["build"] = b
    return out


def sanitize_renames(edits, valid_army_uids, dominant_by_uid=None) -> list:
    """Validate chat-proposed army renames into [{uid, name}] ready for the command
    queue. Drops unknown uids and names that break the client rule (empty / >12 /
    newline). On a duplicate uid the LAST rename wins.

    Anti-mis-map: when a rename carries ``pawn`` (the pawn type the model claims the
    army is — e.g. 3206 rìu khiên, 3305 IMP) and ``dominant_by_uid`` is supplied, the
    army's actual dominant pawn MUST equal it, else the rename is DROPPED. This stops
    a weak model from renaming the wrong army (the reported bug)."""
    raw = edits.get("army_renames") if isinstance(edits, dict) else None
    if not isinstance(raw, list):
        return []
    valid = {str(u) for u in (valid_army_uids or ())}
    dom = {str(k): str(v) for k, v in (dominant_by_uid or {}).items()}
    by_uid: dict = {}
    for r in raw:
        if not isinstance(r, dict):
            continue
        uid = str(r.get("uid", ""))
        name = str(r.get("name", "")).strip()
        if uid not in valid or not name or len(name) > 12 or "\n" in name:
            continue
        pawn = r.get("pawn")
        if pawn not in (None, "") and dom and dom.get(uid) != str(pawn):
            continue  # claimed type doesn't match the army's composition -> drop
        by_uid[uid] = name        # last write wins
    return [{"uid": u, "name": n} for u, n in by_uid.items()]


def _safe_lever_edits(lever, valid_army_uids, valid_build_ids) -> dict:
    """Run a lesson's proposed lever edits through the normal edit guard, then drop
    the human-owned parts (build, max_loss, army.group/roles/...) so a lesson can
    only auto-apply the SAME safe levers the brain may edit. army.* (incl.
    strike_target) is dropped: a strike group needs the player's confirmation."""
    dummy = types.SimpleNamespace(occupy={"max_loss": 0}, army={})
    clean = sanitize_edits(lever, dummy, valid_army_uids, valid_build_ids=valid_build_ids,
                           allow_order=True)
    clean.pop("build", None)
    clean.pop("advice", None)
    clean.pop("notes", None)
    clean.pop("army", None)  # strike_target needs the player's confirmation, never a lesson
    if isinstance(clean.get("occupy"), dict):
        clean["occupy"].pop("max_loss", None)   # the user's hard risk cap — never a lesson
        clean["occupy"].pop("expansion", None)  # the player's pattern — never a lesson
        clean["occupy"].pop("avoid_monsters", None)
        clean["occupy"].pop("defend_border", None)
        if not clean["occupy"]:
            clean.pop("occupy")
    return clean


def _order_grounded(order: str, evidence, ledger) -> bool:
    """A lesson prescribing a lead order must agree with what its cited losses'
    counterfactuals (the sim's best order) say: at least half of those that have
    one. Evidence without counterfactuals can not contradict it."""
    rows = getattr(ledger, "all", None)
    if rows is None:
        return True
    ev = set(evidence)
    bests = [((r.context or {}).get("counterfactual") or {}).get("best_order")
             for r in rows() if r.id in ev]
    bests = [b for b in bests if b]
    return not bests or 2 * sum(1 for b in bests if b == order) >= len(bests)


def _is_hero(p: dict) -> bool:
    return bool(p.get("hero")) or bool(p.get("portrayal")) or bool(p.get("avatarArmyUID"))


def sanitize_dismissals(raw, armies) -> tuple[list, list]:
    """Validate chat-proposed dismissals into ``(clean, notices)``.

    ``raw``: ``[{uid, scope: "army"|"pawns", pawn_id?, count?}]``. The model cannot know
    pawn uids, so the pawns are CHOSEN here, deterministically: the lowest-level ones
    first (of ``pawn_id`` if given). Heroes are never dismissed; unknown armies are
    dropped; a count above what exists is clamped. One entry per army (last wins). Each
    result carries what the confirm UI and the queue need:
    ``{uid, name, index, scope, count, pawn_id, pawn_uids}``."""
    by_uid = {str(a.get("uid")): a for a in (armies or [])}
    out: dict = {}
    notes: list = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict):
            continue
        uid = str(r.get("uid", ""))
        army = by_uid.get(uid)
        if army is None:
            continue
        allp = army.get("pawns") or []
        pawns = [p for p in allp if not _is_hero(p)]
        name = army.get("name") or uid
        base = {"uid": uid, "name": name, "index": int(army.get("index", 0) or 0)}
        if r.get("scope") in ("army", "all") or r.get("all") is True:
            if len(pawns) != len(allp):
                notes.append(f"{name} có tướng — không giải tán cả đội được, chỉ giải tán lính")
                continue
            if not pawns:
                continue
            out[uid] = {**base, "scope": "army", "count": len(pawns), "pawn_id": None,
                        "pawn_uids": []}
            continue
        pid = r.get("pawn_id")
        try:
            pid = int(pid) if pid not in (None, "") else None
            count = int(r.get("count") or 0)
        except (TypeError, ValueError):
            continue
        pool = [p for p in pawns if pid is None or int(p.get("id", 0) or 0) == pid]
        if count < 1 or not pool:
            continue
        pool.sort(key=lambda p: int(p.get("lv", 0) or 0))   # lowest level first
        chosen = pool[:count]
        out[uid] = {**base, "scope": "pawns", "count": len(chosen), "pawn_id": pid,
                    "pawn_uids": [str(p.get("uid")) for p in chosen]}
    return list(out.values()), notes


_ALL_WORDS = re.compile(r"\b(tat ca|toan bo|het)\b")


def reconcile_dismissals(raw, instruction, armies) -> tuple[list, list]:
    """Check chat dismissals against the player's own sentence. When the sentence names
    exactly ONE existing army ('... trong đội "Nâng cấp 1"'), a pawn dismissal the model
    aimed at another army is redirected to the named one, and 'tất cả/hết/toàn bộ' means
    every soldier of that type there (not the model's count). A WHOLE-army dismissal of the
    wrong army is dropped (never redirected — it is irreversible). Returns ``(raw, notes)``."""
    if not isinstance(raw, list) or not raw:
        return raw, []
    folded = _fold(instruction)
    compact = re.sub(r"[^a-z0-9]", "", folded)
    named = [a for a in (armies or []) if _names_army(compact, a.get("name", ""))]
    if len(named) != 1:
        return raw, []
    target = named[0]
    tuid, tname = str(target.get("uid")), target.get("name") or str(target.get("uid"))
    want_all = bool(_ALL_WORDS.search(folded))
    out, notes = [], []
    for r in raw:
        if not isinstance(r, dict):
            continue
        whole = r.get("scope") in ("army", "all") or r.get("all") is True
        if whole:
            if str(r.get("uid")) == tuid:
                out.append(r)
            else:
                notes.append(f"Bạn nói đội \"{tname}\" nhưng đề xuất giải tán CẢ một đội khác — "
                             "đã bỏ, hãy nói rõ lại.")
            continue
        r = dict(r)
        if str(r.get("uid")) != tuid:
            r["uid"] = tuid
            notes.append(f"Đã chỉnh sang đúng đội \"{tname}\" theo câu của bạn.")
        if want_all:
            pid = r.get("pawn_id")
            try:
                pid = int(pid) if pid not in (None, "") else None
            except (TypeError, ValueError):
                pid = None
            have = [p for p in (target.get("pawns") or [])
                    if not _is_hero(p) and (pid is None or int(p.get("id", 0) or 0) == pid)]
            if have and int(r.get("count") or 0) != len(have):
                r["count"] = len(have)
                notes.append(f"\"Tất cả\": {len(have)} lính trong \"{tname}\".")
        out.append(r)
    return out, list(dict.fromkeys(notes))


def sanitize_lessons(edits, ledger, valid_army_uids, valid_build_ids=None) -> list:
    """Validate LLM-proposed lessons into dicts ready for LessonStore.upsert.

    Anti-hallucination: a lesson is DROPPED unless its evidence cites at least one
    event that ``ledger.has(...)`` confirms is real. A resolution that only touches
    human-owned levers (or nothing) is downgraded to advice for the human."""
    raw = edits.get("lessons") if isinstance(edits, dict) else None
    if not isinstance(raw, list):
        return []
    out: list = []
    for le in raw:
        if not isinstance(le, dict):
            continue
        evidence = [str(e) for e in (le.get("evidence") or []) if ledger.has(str(e))]
        if not evidence:
            continue  # grounded-only: no real evidence -> not a lesson
        trig = le.get("trigger") or {}
        match = {k: v for k, v in (trig.get("match") or {}).items()
                 if k in _LESSON_TRIGGER_KEYS and v not in (None, "")}
        trigger = {"kind": str(trig.get("kind", ""))}
        if match:
            trigger["match"] = match
        diagnosis = str(le.get("diagnosis", "")).strip()[:200]
        res_in = le.get("resolution") if isinstance(le.get("resolution"), dict) else {}
        resolution = None
        adv = res_in.get("advice")
        if isinstance(adv, str) and adv.strip():
            resolution = {"advice": adv.strip()[:200]}
        elif isinstance(res_in.get("lever_edits"), dict):
            lever = _safe_lever_edits(res_in["lever_edits"], valid_army_uids, valid_build_ids)
            order = ((lever.get("occupy") or {}).get("policy") or {}).get("order")
            if order:
                if not _order_grounded(order, evidence, ledger):
                    continue  # contradicts its own evidence (live 2026-09-27) -> no lesson
                if not match:
                    # a broad lesson applies globally — never the lead order
                    lever["occupy"].pop("policy", None)
                    if not lever["occupy"]:
                        lever.pop("occupy")
            if lever:
                resolution = {"lever_edits": lever}
        if resolution is None:            # human-owned-only or empty -> advise instead
            if not diagnosis:
                continue
            resolution = {"advice": diagnosis}
        item = {"trigger": trigger, "diagnosis": diagnosis, "resolution": resolution,
                "evidence": evidence}
        if le.get("validated_by"):
            item["validated_by"] = str(le["validated_by"])[:120]
        out.append(item)
    return out[:10]


# ---- rename ambiguity guards (deterministic, after the LLM proposes) ---------------
# Evidence (2026-09-24 eval, memory nta-agent-jev): the chat LLM confidently renames
# the wrong army when (1) the player refers to an army by POSITION ("đội đầu tiên" —
# list order isn't stable in-game) or (2) by a pawn TYPE that several armies share.
_POSITIONAL = re.compile(
    r"\b(dau tien|thu nhat|thu hai|thu ba|thu tu|thu nam|thu \d+|cuoi cung|sau cung"
    r"|tren cung|duoi cung|dau danh sach|cuoi danh sach|ben trai|ben phai)\b")


# "thuần X" / "toàn X" / "pure" = the player wants a PURE-X army ("toàn bộ" = all, not purity)
_PURE = re.compile(r"\b(thuan|pure)\b|\btoan (?!bo\b)")


def _fold(s: str) -> str:
    """Lowercase, strip Vietnamese diacritics (đ -> d)."""
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def _names_army(instruction_compact: str, name: str) -> bool:
    key = re.sub(r"[^a-z0-9]", "", _fold(name))
    return len(key) >= 2 and key in instruction_compact


_TYPE_STOPWORDS = {"linh", "x"}


def _compact(s) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(s))


_ARROW = r"(?:->|→|=>|\bthành\b|\bsang\b|\bto\b)"
_SPAN = r"\s*(?:-|–|—|\.{2,}|…|\bđến\b|\btới\b)\s*"
_EXPLICIT_RANGE = re.compile(
    r"(?P<p>[^\W\d_]+)\s*(?P<a>\d+)" + _SPAN + r"(?P<b>\d+)\s*" + _ARROW
    + r"\s*(?P<q>[^\W\d_]+(?:\s+[^\W\d_]+)*?)\s*(?P<c>\d+)" + _SPAN + r"(?P<d>\d+)",
    re.IGNORECASE)
_TRAILING_FILLER = re.compile(
    r"(?:\s+(?:giúp|giùm|dùm|hộ)(?:\s+(?:tôi|mình|em|anh))?|\s+(?:nhé|nha|đi|với|please))+\s*$",
    re.IGNORECASE)


def explicit_renames(instruction, armies, missing: list | None = None) -> list[dict] | None:
    """Renames the player SPELLED OUT, parsed instead of guessed: pairs ("Đội 2 -> Đội 3,
    Đội 3 thành Đội 4", "D1 thành Tank A và D3 thành Cung B") or a range ("Đội 2-5 thành
    Đội 3-6"). Every source must be the exact name of exactly one army; otherwise None
    (a description like "đội rìu khiên" stays the LLM's job, under rename_ambiguity).
    ``missing``: a list that receives the spelled-out source NAMES no army carries
    ("Đội 2" after the composer renamed it), so the player is told exactly that.

    Why: given "Đội 2 -> Đội 3, ..., Đội 4 -> Đội 5" the LLM renamed D3 instead of Đội 4
    (2026-12-11) — a choice that needs no model at all."""
    by_name: dict = {}
    for a in armies or ():
        by_name.setdefault(_compact(a.get("name", "")), []).append(str(a.get("uid")))

    def uid_of(name) -> str | None:
        hit = by_name.get(_compact(name)) or []
        return hit[0] if len(hit) == 1 and len(_compact(name)) >= 1 else None

    text = str(instruction or "")
    m = _EXPLICIT_RANGE.search(text)
    if m:
        a, b, c, d = (int(m.group(k)) for k in "abcd")
        if b <= a or d - c != b - a:
            return None
        out, lost = [], []
        for i in range(b - a + 1):
            src = f"{m.group('p')} {a + i}"
            uid = uid_of(src)
            if uid is None:
                lost.append(src)
                continue
            out.append({"uid": uid, "name": f"{m.group('q').strip()} {c + i}"})
        if lost:
            if missing is not None:
                missing.extend(lost)
            return None
        return out
    out, seen = [], set()
    for chunk in re.split(r"[,;\n]|\bvà\b|\band\b", text, flags=re.IGNORECASE):
        parts = re.split(_ARROW, chunk, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            continue
        words = parts[0].split()
        uid = next((u for k in range(1, min(len(words), 4) + 1)
                    if (u := uid_of(" ".join(words[-k:]))) is not None), None)
        new = _TRAILING_FILLER.sub("", parts[1]).strip(" .!?:\"'“”")
        if uid is None and missing is not None and words:
            # an army-name-like source ("Đội 2", "D7") that no army carries
            last = words[-2:] if len(words) >= 2 and words[-1].isdigit() else words[-1:]
            if re.fullmatch(r"[^\W_]*\d+", "".join(last)):
                missing.append(" ".join(last))
        if uid is None or not new or uid in seen:
            return None
        seen.add(uid)
        out.append({"uid": uid, "name": new})
    return out or None


def rename_ambiguity(instruction, renames, armies, aliases=()) -> str | None:
    """A clarification question if the proposed renames are unsafe, else None.

    ``renames``: [{uid, name}] (already sanitized). ``armies``: [{uid, name,
    dominant, troops}]. Ask when (3) several armies get the SAME new name. For an army
    the player didn't NAME explicitly, also ask when (1) they pointed by position, or
    (2) another army with the same dominant pawn type exists outside the batch, or
    (4) the army is mixed (the type is < 2/3 of it, or a PURE army was asked for),
    or (5) the player listed more new names than armies were proposed, or (6) the
    target part (before 'thành') names no army and no pawn type of their armies
    (``aliases``: the player's nicknames for types, e.g. IMP).
    Optional ``share`` per army = dominant pawn count / army size (default 1)."""
    if not renames:
        return None
    by_uid = {str(a.get("uid")): a for a in armies}

    def cand(a):
        return f"• {a.get('name', '?')} — {a.get('troops', '')}"

    # (3) several armies given the SAME new name: almost never intended — the LLM
    # typically answered a singular request by renaming every army of that type.
    seen: dict = {}   # folded name -> (display name, [uids])
    for r in renames:
        shown = str(r.get("name", "")).strip()
        seen.setdefault(shown.lower(), (shown, []))[1].append(str(r.get("uid")))
    dup = next((v for k, v in seen.items() if k and len(set(v[1])) >= 2), None)
    if dup:
        pool = [by_uid[u] for u in dict.fromkeys(dup[1]) if u in by_uid]
        return (f"Bạn muốn đặt CÙNG tên \"{dup[0]}\" cho {len(pool)} đội, hay chỉ một đội? "
                "Nếu một đội thì là đội nào (gọi theo tên đội)?\n"
                + "\n".join(cand(a) for a in pool))
    folded = _fold(instruction)
    # (5) the player listed N new names ("thành A và B", "to A, B") but fewer armies
    # were proposed -> a partial rename (the LLM dropped one) -> ask.
    tail = re.split(r"\bthanh\b|\bto\b", folded)
    if len(tail) >= 2:
        items = [x for x in re.split(r",|;|\bva\b|\bvoi\b|\band\b", tail[-1]) if x.strip()]
        n_armies = len({str(r.get("uid")) for r in renames})
        if len(items) >= 2 and n_armies < len(items):
            pool = [by_uid[u] for u in dict.fromkeys(str(r.get("uid")) for r in renames)
                    if u in by_uid]
            return (f"Bạn nêu {len(items)} tên mới nhưng tôi mới xác định được {n_armies} đội. "
                    "Bạn muốn đổi tên những đội nào (gọi theo tên đội)?\n"
                    + "\n".join(cand(a) for a in pool))
    compact = re.sub(r"[^a-z0-9]", "", folded)
    batch = {str(r.get("uid")) for r in renames}
    unnamed = [by_uid[u] for u in batch
               if u in by_uid and not _names_army(compact, by_uid[u].get("name", ""))]
    if not unnamed:
        return None
    # (6) nothing in the target part identifies an army: no army name (checked above)
    # and no pawn-type word of the player's armies — the LLM picked one anyway.
    target_words = set(re.findall(r"[a-z0-9]+", re.split(r"\bthanh\b|\bto\b", folded)[0]))
    vocab = {w for a in armies for w in re.findall(r"[a-z]+", _fold(a.get("troops", "")))
             if w not in _TYPE_STOPWORDS}
    vocab |= {_fold(x) for x in aliases or ()}
    if not target_words & vocab:
        return ("Tôi chưa rõ bạn muốn đổi tên đội nào. Bạn gọi theo tên đội hoặc loại lính "
                "nhé:\n" + "\n".join(cand(a) for a in armies))
    if _POSITIONAL.search(folded):
        doms = {str(a.get("dominant")) for a in unnamed}
        pool = [a for a in armies if str(a.get("dominant")) in doms]
        return ("Bạn chỉ đội theo vị trí, nhưng thứ tự đội trong game không cố định nên "
                "tôi không chắc là đội nào. Bạn muốn đổi tên đội nào (gọi theo tên đội)?\n"
                + "\n".join(cand(a) for a in pool))
    pure_req = bool(_PURE.search(folded))
    for a in unnamed:
        share = float(a.get("share", 1.0) or 0.0)
        # (4) referenced by TYPE but the army is mixed: that type is < 2/3 of it, or
        # the player asked for a PURE army and this one isn't.
        if share < 2 / 3 - 1e-9 or (pure_req and share < 1.0 - 1e-9):
            return ("Đội này là đội LAI, không thuần loại lính bạn nói — tôi không chắc đúng "
                    "đội bạn muốn. Bạn muốn đổi tên đội nào (gọi theo tên đội)?\n" + cand(a))
    for a in unnamed:
        peers = [b for b in armies if str(b.get("dominant")) == str(a.get("dominant"))
                 and str(b.get("uid")) not in batch
                 and (not pure_req or float(b.get("share", 1.0) or 0.0) >= 1.0 - 1e-9)]
        if peers:
            pool = [a, *peers]
            return ("Có nhiều đội cùng loại lính khớp mô tả của bạn, tôi không chắc đội nào. "
                    "Bạn muốn đổi tên đội nào (gọi theo tên đội)?\n"
                    + "\n".join(cand(b) for b in pool))
    return None


# A soldier count the player gave explicitly ("mỗi đội 5 lính", "3 con") — only then
# may an army be smaller than full.
_SOLDIER_COUNT = re.compile(r"\b\d+\s*(linh|con|nguoi|quan|pawn|soldier)")
_FULL_ARMY = 9


_NUM_WORDS = {"mot": 1, "hai": 2, "ba": 3, "bon": 4, "nam": 5, "sau": 6, "bay": 7,
              "tam": 8, "chin": 9}
_NAME_RANGE = re.compile(
    r"(?P<p>[^\W\d_]+)\s*(?P<a>\d+)[\"”']?\s*(?:đến|tới|\.{2,}|…|-|–|→)\s*[\"“']?"
    r"(?:(?P=p)\s*)?(?P<b>\d+)", re.IGNORECASE)


def _requested_counts(instruction: str, pawn_names: dict, aliases: dict) -> list:
    """[(pawn_id, armies)] the player WROTE ('1 đội đao khiên và 4 đội IMP'), in the order
    they wrote it. Matches a number (digits or 'một'..'chín') + 'đội' + a pawn type's name
    (without 'Lính') or nickname. Empty when the sentence names no countable type."""
    text = _fold(instruction)
    variants = []   # (folded phrase, pawn_id), longest first so 'khien lon' beats 'khien'
    for pid in set(pawn_names) | set(aliases or {}):
        phrases = [re.sub(r"^linh\s+", "", _fold(pawn_names[pid]))] if pid in pawn_names else []
        phrases += [_fold(a) for a in (aliases or {}).get(pid, ())]
        variants += [(ph.strip(), pid) for ph in phrases if ph.strip()]
    variants.sort(key=lambda v: -len(v[0]))
    num = r"(\d+|" + "|".join(_NUM_WORDS) + r")"
    found = []   # (position, pawn_id, count)
    taken = []
    for ph, pid in variants:
        for m in re.finditer(rf"\b{num}\s*doi\s+(?:linh\s+)?{re.escape(ph)}\b", text):
            if any(a <= m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            n = m.group(1)
            found.append((m.start(), pid, int(n) if n.isdigit() else _NUM_WORDS[n]))
    out: dict = {}
    for _, pid, n in sorted(found):
        out[pid] = out.get(pid, 0) + n
    return list(out.items())


def sanitize_strike(strike, unlocked, instruction: str, pawn_names: dict | None = None,
                    trust_size: bool = False, aliases: dict | None = None,
                    keep: dict | None = None):
    """Validate a chat-proposed ``army.strike_target`` BEFORE it is shown for
    confirmation. Returns ``(clean, notes)``:

    * pawn types that aren't unlocked (``unlocked`` = set of ids; ``None`` = unknown,
      keep all) are dropped with a note — unlocks reset when the main city is
      re-created, so the LLM must never assume a type (live: 'khiên lớn' -> locked 3206);
    * ``size`` is a full army (9) unless the instruction states a soldier count
      (live: the LLM invented size 1);
    * optional ``names`` (the names the player gave this entry's armies, in order) are
      trimmed to 12 chars and capped to ``armies``;
    * each entry gets a readable ``name`` (pawn type) for the confirm card;
    * the armies-per-type counts, their order and the names are cross-checked against the
      player's own sentence (``aliases`` = {pawn_id: [nicknames]}): a small model swapped
      '1 đội đao khiên + 4 đội IMP' into 4 + 1 and mangled the names (live 2026-10-03);
    * "tạo THÊM N đội X" is additive: a goal means N armies of X IN TOTAL, so the armies of
      X the player already has (``keep`` = {pawn_id: [their names]}) are added to the count
      and keep their names; the names the player gave go to the new armies only.
    """
    names = pawn_names or {}
    # trust_size: re-validating an already-confirmed proposal (size was settled then)
    explicit_size = trust_size or bool(_SOLDIER_COUNT.search(_fold(instruction)))
    clean, notes = [], []
    for t in strike if isinstance(strike, list) else []:
        if not (isinstance(t, dict) and t.get("pawn_id")):
            continue
        pid = int(_num(t["pawn_id"], 1000, 99999, 0))
        if not pid:
            continue
        label = names.get(pid) or f"lính {pid}"
        if unlocked is not None and pid not in unlocked:
            notes.append(f"{label} ({pid}) chưa mở khoá — bỏ khỏi nhóm.")
            continue
        armies = int(_num(t.get("armies", 1), 1, 20, 1))
        size = int(_num(t.get("size", _FULL_ARMY), 1, _FULL_ARMY, _FULL_ARMY))
        if not explicit_size:
            size = _FULL_ARMY
        entry = {"pawn_id": pid, "armies": armies, "size": size, "name": label}
        given = [str(n).strip()[:12] for n in (t.get("names") or [])
                 if isinstance(n, (str, int)) and str(n).strip()]
        if given:
            entry["names"] = given[:armies]
        clean.append(entry)
    reqs = [(pid, n) for pid, n in _requested_counts(instruction, names, aliases or {})
            if unlocked is None or pid in unlocked]
    if reqs:
        changed = False
        by_pid = {t["pawn_id"]: t for t in clean}
        for pid, n in reqs:
            t = by_pid.get(pid)
            if t is None:
                t = by_pid[pid] = {"pawn_id": pid, "armies": n, "size": _FULL_ARMY,
                                   "name": names.get(pid) or f"lính {pid}"}
                changed = True
            elif t["armies"] != n:
                t["armies"] = n
                changed = True
        want = [pid for pid, _ in reqs]
        ordered = [by_pid[p] for p in want] + [t for t in clean if t["pawn_id"] not in want]
        if [t["pawn_id"] for t in ordered] != [t["pawn_id"] for t in clean]:
            changed = True
        clean = ordered
        if changed:
            notes.append("Đã chỉnh nhóm theo đúng câu của bạn: " + ", ".join(
                f"{n} đội {by_pid[pid]['name']}" for pid, n in reqs) + ".")
            for t in clean:
                t.pop("names", None)   # the LLM's names were for the wrong split
        total = sum(t["armies"] for t in clean)
        rng = _NAME_RANGE.search(instruction or "")
        if rng and int(rng["b"]) - int(rng["a"]) + 1 == total:
            seq = [f"{rng['p']} {i}" for i in range(int(rng["a"]), int(rng["b"]) + 1)]
            for t in clean:
                t["names"], seq = seq[:t["armies"]], seq[t["armies"]:]
    if keep and re.search(r"\bthem\b", _fold(instruction)):
        for t in clean:
            old = [str(n) for n in keep.get(t["pawn_id"]) or []]
            if not old:
                continue
            new = t.get("names") or []
            notes.append(f"Giữ {len(old)} đội {t['name']} đang có ({', '.join(old)}), "
                         f"tạo thêm {t['armies']} đội"
                         + (f" ({', '.join(new)})" if new else "") + ".")
            t["armies"] += len(old)
            t["names"] = old + new
    return clean, notes
