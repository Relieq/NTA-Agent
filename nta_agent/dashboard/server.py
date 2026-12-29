"""Thin stdlib HTTP layer serving the dashboard page + read-only JSON APIs."""
from __future__ import annotations

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from nta_agent.dashboard.data import read_json_array, read_state, tail_events
from nta_agent.dashboard.names import build_label, load_build_names
from nta_agent.dashboard.page import INDEX_HTML
from nta_agent.fileswap import swap_in
from nta_agent.runtime import city_queue
from nta_agent.runtime.commands import append_command
from nta_agent.runtime.config import RuntimeConfig

_VALID_TRACK = {"pawn", "policy", "equip"}
_RES_KEYS = ("cereal", "timber", "stone", "iron", "gold", "stamina",
             "exp_book", "up_scroll", "fixator")

_STATIC_DIR = (Path(__file__).parent / "static").resolve()
_STATIC_TYPES = {".js": "text/javascript", ".mjs": "text/javascript",
                 ".css": "text/css", ".map": "application/json",
                 ".woff2": "font/woff2"}


def serve_static(relpath: str):
    """Return (status, content_type, body_bytes) for a file under the static dir.

    Guards against path traversal and non-whitelisted extensions. 404 on any miss.
    """
    ext = ("." + relpath.rsplit(".", 1)[-1]).lower() if "." in relpath else ""
    ctype = _STATIC_TYPES.get(ext)
    if not ctype:
        return 404, "text/plain", b"not found"
    try:
        target = (_STATIC_DIR / relpath).resolve()
        target.relative_to(_STATIC_DIR)  # raises if traversal escaped the dir
        body = target.read_bytes()
    except (ValueError, OSError):
        return 404, "text/plain", b"not found"
    return 200, ctype if ext == ".woff2" else ctype + "; charset=utf-8", body


def _chat_state():
    """Minimal state object the digest can read (chat needs no live resources)."""
    return SimpleNamespace(main_city_index=0,
                           resources=SimpleNamespace(**{k: 0 for k in _RES_KEYS}), raw={})


def _pawn_names(cfg) -> dict:
    """{pawn_id_str: Vietnamese name} from pawnText — so the LLM sees readable troop
    types instead of raw ids (better input => it picks the right army)."""
    try:
        from nta_agent.data.config import GameConfig
        rows = GameConfig.load().table("pawnText")
    except Exception:
        return {}
    out = {}
    for key, row in rows.items():
        s = str(key)
        if s.startswith("name_") and isinstance(row, dict):
            out[s[len("name_"):]] = row.get("vi") or row.get("en") or s
    return out


def _troops_label(comp: dict, names: dict) -> str:
    """'6× Lính Trường Thương, 3× Lính Cung Kỵ' from a composition dict."""
    parts = sorted(comp.items(), key=lambda kv: -kv[1])
    return ", ".join(f"{n}× {names.get(str(pid), pid)}" for pid, n in parts)


def _armies_from_disk(cfg) -> list:
    try:
        return json.loads(Path(cfg.armies_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _dominant_by_uid(armies) -> dict:
    from collections import Counter
    out = {}
    for a in armies:
        comp = Counter(str(p.get("id")) for p in (a.get("pawns") or []))
        if comp:
            out[str(a.get("uid"))] = max(comp, key=comp.get)
    return out


def _held_by_type(armies, goal_uids=()) -> dict:
    """{pawn_id: [names]} of the armies the player already HAS of each type — full ones
    (9 of that type), plus those the current goal is still assembling — so 'tạo thêm 1
    đội X' adds to them instead of re-counting them as the new one."""
    from nta_agent.execution.composition_plan import _count
    goal = {str(u) for u in goal_uids or ()}
    dom = _dominant_by_uid(armies)
    out: dict = {}
    for a in armies:
        uid = str(a.get("uid"))
        for pid in {int(p.get("id", 0) or 0) for p in (a.get("pawns") or [])}:
            if _count(a, pid) >= 9 or (uid in goal and dom.get(uid) == str(pid)):
                out.setdefault(pid, []).append(a.get("name") or uid)
    return out


def _unlocked_pawn_ids(cfg):
    """Pawn types unlocked right now (snapshot player.pawn_slots), or None if unknown.
    Unlocks reset when the main city is re-created — never assume a type."""
    try:
        snap = json.loads(Path(cfg.snapshot_path).read_text(encoding="utf-8"))
        ids = (snap.get("player") or {}).get("pawn_slots")
    except (OSError, ValueError, AttributeError):
        return None
    return {int(i) for i in ids} if isinstance(ids, list) and ids else None


_EDIT_LABELS = {
    "occupy.expansion": "Kiểu mở rộng đất",
    "occupy.max_march_ms": "Thời gian hành quân tối đa (ms)",
    "occupy.policy.order": "Đội dẫn đầu khi đánh",
    "occupy.loot.enabled": "Ưu tiên nhặt rương",
    "occupy.loot.min_reward_per_chest": "Giá trị rương tối thiểu",
    "revive.enabled": "Tự hồi sinh lính",
    "logistics.enabled": "Tự bổ sung quân",
    "logistics.target": "Số lính mục tiêu mỗi đội",
    "army.active": "Đội hình đang dùng",
}


def describe_edits(clean: dict) -> list[str]:
    """Readable Vietnamese lines for applied profile edits (the chat used to print
    raw JSON)."""
    out: list[str] = []

    def fmt(v):
        if isinstance(v, bool):
            return "bật" if v else "tắt"
        return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)

    def walk(d, path):
        for k, v in d.items():
            p = f"{path}.{k}" if path else str(k)
            if p == "notes" and isinstance(v, list):
                out.append(f"Ghi chú chiến lược: {len(v)} mục")
            elif p == "army.strike_target" and v == []:
                out.append("Huỷ mục tiêu gom quân")
            elif p == "army.presets" and isinstance(v, dict):
                out.append("Đội hình đã lưu: " + ", ".join(v) if v else "Xoá đội hình đã lưu")
            elif isinstance(v, dict) and v and p not in _EDIT_LABELS:
                walk(v, p)
            elif p not in ("rationale", "advice", "lessons", "question", "army_renames"):
                out.append(f"{_EDIT_LABELS.get(p, p)} → {fmt(v)}")

    walk(clean or {}, "")
    return out


def strike_summary(targets: list[dict]) -> str:
    """'4 đội × 9 Lính Cường Nỏ (Đội 2–Đội 5) + 1 đội × 9 Lính Khiên Lớn (Đội 1)'."""
    parts = []
    for t in targets:
        s = f"{t['armies']} đội × {t['size']} {t.get('name') or t['pawn_id']}"
        if t.get("names"):
            s += " (" + ", ".join(t["names"]) + ")"
        parts.append(s)
    return " + ".join(parts)


def confirm_strike(cfg, strike) -> dict:
    """Apply a strike-group goal the player CONFIRMED: re-check unlocks, save it and
    hand it to the running agent (profile_edit). Pure of HTTP."""
    from nta_agent.brain.guard import sanitize_strike
    from nta_agent.execution.profile import apply_edits, load_profile, save_profile
    names = {int(k): v for k, v in _pawn_names(cfg).items() if str(k).isdigit()}
    clean, notes = sanitize_strike(strike, _unlocked_pawn_ids(cfg), "", names,
                                   trust_size=True)
    if not clean:
        return {"ok": False, "error": "Không còn mục tiêu hợp lệ. " + " ".join(notes)}
    edits = {"army": {"strike_target": clean}}
    profile = load_profile(cfg.profile_path)
    apply_edits(profile, edits)
    save_profile(profile, cfg.profile_path)
    append_command(cfg.commands_path, {"action": "profile_edit", "edits": edits})
    return {"ok": True, "strike_target": clean, "summary": strike_summary(clean),
            "notes": notes}


def confirm_dismissals(cfg, specs) -> dict:
    """Queue the dismissals the player CONFIRMED: re-resolve them against the CURRENT
    armies (which pawns are the lowest-level may have changed) and hand each to the
    agent, which waits for the army to be idle. Pure of HTTP."""
    from nta_agent.brain.guard import sanitize_dismissals
    clean, notes = sanitize_dismissals(specs, _armies_from_disk(cfg))
    for d in clean:
        append_command(cfg.commands_path, {"action": "dismiss", "uid": d["uid"],
                                           "scope": d["scope"], "pawn_uids": d["pawn_uids"]})
    return {"ok": True, "queued": clean, "notices": notes}


_MOVE_OPS = ("swap", "move", "reorder")
_MOVE_WORDS = ("tráo", "hoán đổi", "đổi chỗ", "đổi lính", "chuyển lính", "đổi thứ tự", "đưa lính")


def _raw_pawn_moves(edits) -> list:
    """The brain's rearrangements, tolerant of the shapes models actually return: the
    documented ``{"pawn_moves": [...]}``, a single dict, or one bare op at the top level
    (live: gpt-4o-mini answered ``{"op": "swap", ...}`` and the request vanished)."""
    if not isinstance(edits, dict):
        return []
    raw = edits.get("pawn_moves")
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(raw, list) and raw:
        return raw
    if edits.get("op") in _MOVE_OPS:
        return [{k: v for k, v in edits.items() if k != "rationale"}]
    return []


def _asks_for_pawn_move(message) -> bool:
    m = str(message or "").lower()
    return any(w in m for w in _MOVE_WORDS)


def pawn_move_label(m: dict) -> str:
    """One readable line for a resolved pawn move (the confirm card + chat history)."""
    if m["op"] == "swap":
        s = f"đổi {m['count']} lính {m['name_a']} ⇄ {m['count']} lính {m['name_b']}"
    elif m["op"] == "move":
        s = f"chuyển {m['count']} lính {m['name_from']} → {m['name_to']}"
    elif m["op"] == "recruit_swap":
        return (f"chiêu mộ {m['count']} lính {m.get('name_pawn_b') or m['pawn_b']} (chưa đội nào có), "
                f"chờ huấn luyện xong rồi đổi với {m['count']} lính {m.get('name_pawn_a') or m['pawn_a']}"
                f" ở vị trí {'cuối' if m.get('pos_a') == 'last' else 'đầu' if m.get('pos_a') == 'first' else 'thấp nhất'}"
                f" của {m['name_a']} (tốn lương chiêu mộ)")
    else:
        return f"đổi thứ tự lính trong {m['name']}"
    if m.get("gather"):
        at = int(m.get("meet") or 0)
        who = " và ".join(m.get("travel") or []) or "các đội"
        stay = m.get("stay") or []
        s += (f" (hai đội đang ở khác ô: agent gọi {who} tới ô ({at % 600}, {at // 600})"
              + (f", {' và '.join(stay)} đứng yên" if stay else "")
              + " — điểm gặp gần nhất trong đất của bạn — rồi mới đổi)")
    return s


def _pawn_cap(cfg) -> int:
    """Pawns an army may hold, from the main city level in the state snapshot (9 if unknown)."""
    from types import SimpleNamespace

    from nta_agent.execution.caps import DEFAULT_PAWN_CAP, army_pawn_cap
    try:
        st = json.loads(Path(cfg.snapshot_path).read_text(encoding="utf-8"))
        state = SimpleNamespace(
            main_city_index=st.get("main_city_index"),
            builds=[SimpleNamespace(index=b.get("index"), id=b.get("id"), lv=b.get("lv"))
                    for b in st.get("builds") or []])
        return army_pawn_cap(state)
    except Exception:
        return DEFAULT_PAWN_CAP


def _attack_uids(cfg) -> set:
    """Armies about to attack: the active formation group (the farm / dig group) and the
    armies the ArmyComposer holds for the strike goal."""
    out = set(_strike_uids(cfg))
    try:
        from nta_agent.execution.profile import active_formation, load_profile
        out |= {str(u) for u in (active_formation(load_profile(cfg.profile_path))
                                 .get("group") or ())}
    except Exception:
        pass
    return out


def _meet_picker(cfg, armies):
    """involved armies -> where they meet (see choose_meet): an owned cell with room, near
    the army that is about to attack when exactly one of them is (it stays at the front
    and the other walks over), else halfway. The main city is the fallback. Pure of HTTP."""
    from nta_agent.execution.pawn_moves import choose_meet
    try:
        owned = {int(y) * 600 + int(x) for x, y in
                 json.loads(Path(cfg.forts_path).read_text(encoding="utf-8"))
                 .get("owned_cells") or []}
    except (OSError, ValueError, TypeError, AttributeError):
        owned = set()
    main = _main_city(cfg)
    occ: dict = {}
    for a in armies or []:
        occ[a.get("index")] = occ.get(a.get("index"), 0) + 1

    attackers = _attack_uids(cfg)

    def pick(involved):
        hot = [a for a in involved if str(a.get("uid")) in attackers]
        anchor = int(hot[0].get("index", 0) or 0) if len(hot) == 1 else None
        return choose_meet([a.get("index") for a in involved], owned, fallback=main,
                           occupied=occ, anchor=anchor)
    return pick


def _main_city(cfg) -> int | None:
    """Main-city cell from the state snapshot: where armies are gathered for a swap."""
    try:
        v = int(json.loads(Path(cfg.snapshot_path).read_text(encoding="utf-8"))
                .get("main_city_index") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return v or None


def _strike_uids(cfg) -> list:
    """The armies the ArmyComposer holds for the ACTIVE strike goal ([] = no goal)."""
    try:
        st = json.loads((Path(cfg.log_dir) / "composition_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return []
    return [str(u) for u in st.get("strike") or []] if st.get("active") else []


def confirm_pawn_moves(cfg, specs) -> dict:
    """Queue the pawn rearrangements the player CONFIRMED: re-resolve them against the
    CURRENT armies. If the active strike goal would UNDO them (a goal army ends up mixed
    or short of its type), the goal is cancelled first — the player's rearrangement is
    the final word, and the composer would otherwise move the pawns back. Pure of HTTP."""
    from nta_agent.execution.pawn_moves import sanitize_pawn_moves, strike_conflicts
    from nta_agent.execution.profile import apply_edits, load_profile, save_profile
    armies = _armies_from_disk(cfg)
    names = {int(k): v for k, v in _pawn_names(cfg).items() if str(k).isdigit()}
    clean, notes = sanitize_pawn_moves(specs, armies, cap=_pawn_cap(cfg),
                                       meet=_meet_picker(cfg, armies), pawn_names=names,
                                       unlocked=_unlocked_pawn_ids(cfg))
    if not clean:
        return {"ok": False, "error": "Không còn thao tác hợp lệ. " + " ".join(notes)}
    for m in clean:   # a recruit job needs where to recruit (the main city) and the army size cap
        if m["op"] == "recruit_swap":
            m["city"] = _main_city(cfg)
            m["cap"] = _pawn_cap(cfg)
    cancelled = False
    if strike_conflicts(clean, armies, _strike_uids(cfg)):
        profile = load_profile(cfg.profile_path)
        if profile.army.get("strike_target"):
            edits = {"army": {"strike_target": []}}
            apply_edits(profile, edits)
            save_profile(profile, cfg.profile_path)
            append_command(cfg.commands_path, {"action": "profile_edit", "edits": edits})
            cancelled = True
    append_command(cfg.commands_path, {"action": "pawn_moves", "ops": clean})
    return {"ok": True, "queued": clean, "notices": notes, "cancelled_goal": cancelled}


_NOTICE_KINDS = ("pawn_move_failed", "pawn_move_done", "pawn_move_progress",
                 "dismiss_done", "dismiss_failed", "composition_waiting", "composition_blocked",
                 "composition_capped", "composition_named", "composition_done")


def chat_notices(event_log_path, since: float = 0.0) -> dict:
    """What the player's CONFIRMED jobs did since ``since`` (queue + dismissals), as chat lines.
    Until now a failure only reached events.jsonl and nothing on screen told the player."""
    import time as _time
    out = []
    for e in tail_events(Path(event_log_path), 300):
        ts = float(e.get("ts", 0) or 0)
        kind = e.get("kind")
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if ts <= since or kind not in _NOTICE_KINDS:
            continue
        why = str(d.get("reason") or d.get("error") or d.get("note") or "").strip()
        name = d.get("name") or d.get("uid") or ""
        if kind == "pawn_move_failed":
            text = "⚠️ Lệnh đổi/chuyển lính không thực hiện được" + (f": {why}" if why else "")
        elif kind == "pawn_move_done":
            text = "✅ Đã đổi/chuyển lính xong."
        elif kind == "pawn_move_progress":
            if not d.get("note"):
                continue
            text = f"⏳ {why[0].upper() + why[1:]}."
        elif kind == "composition_waiting":
            text = "⏳ Nhóm quân: " + str(d.get("text") or "đang chờ lương để chiêu mộ")
        elif kind == "composition_blocked":
            text = "⚠️ Nhóm quân chưa tạo được: " + "; ".join(str(x) for x in d.get("issues") or [])
        elif kind == "composition_capped":
            text = "⏳ Nhóm quân: " + str(d.get("message") or "đã đủ ở mức thành chính hiện tại")
        elif kind == "composition_named":
            done = [str(r.get("name")) for r in d.get("renamed") or [] if r.get("name")]
            if not done:
                continue
            text = "✅ Đã đặt tên đội: " + ", ".join(done) + "."
        elif kind == "composition_done":
            text = f"✅ Nhóm quân đã gom xong ({len(d.get('strike') or [])} đội)."
        elif kind == "dismiss_done":
            text = f"✅ Đã giải tán {d.get('count', '')} lính của {name}.".replace("  ", " ")
        else:
            text = f"⚠️ Không giải tán được {name}" + (f": {why}" if why else "")
        out.append({"ts": ts, "text": text})
    return {"now": _time.time(), "items": out}


def chat_reply_summary(out: dict) -> str:
    """What the brain answered, in one line, for the next turn's chat history."""
    if not out.get("ok"):
        return "(lỗi: " + str(out.get("error", "")) + ")"
    parts = []
    if out.get("strike"):
        parts.append("Đề xuất tạo nhóm (chờ xác nhận): " + out["strike"]["summary"])
    if out.get("dismissals"):
        parts.append("Đề xuất giải tán (chờ xác nhận): " + ", ".join(
            f"{d['name']} ({d['count']} lính)" for d in out["dismissals"]))
    if out.get("pawn_moves"):
        parts.append("Đề xuất tráo/chuyển lính (chờ xác nhận): " + "; ".join(
            pawn_move_label(m) for m in out["pawn_moves"]))
    if out.get("renames"):
        parts.append("Đề xuất đổi tên: " + ", ".join(
            f"{r.get('current_name') or r['uid']}→{r['name']}" for r in out["renames"]))
    if out.get("question"):
        parts.append("Hỏi lại: " + out["question"])
    if out.get("applied_text"):
        parts.append("Đã áp dụng: " + "; ".join(out["applied_text"]))
    parts += list(out.get("notices") or [])
    return " | ".join(parts) or (out.get("rationale") or "(không thay đổi)")


# Player nicknames for pawn types (names, not unlock assumptions — the type must still
# be in unlocked_pawns to be used).
_PAWN_ALIASES = {3305: ["IMP"]}


def handle_chat(cfg, message, *, history=None, propose=None):
    """LLM chat turn: apply profile edits immediately, and PROPOSE (not execute) any
    army renames the player asked for — renames need explicit confirmation first
    (see confirm_renames). Pure of HTTP."""
    from collections import Counter

    from nta_agent.brain import llm as _llm
    from nta_agent.brain.digest import digest
    from nta_agent.brain.guard import rename_ambiguity, sanitize_edits, sanitize_renames
    from nta_agent.brain.llm import BrainUnavailable
    from nta_agent.execution.profile import apply_edits, load_profile, save_profile
    propose = propose or _llm.propose
    profile = load_profile(cfg.profile_path)
    armies = _armies_from_disk(cfg)
    valid = {str(a.get("uid")) for a in armies}
    try:
        from nta_agent.data.config import GameConfig
        valid_build = set(GameConfig.load().in_city_build_ids())
    except Exception:
        valid_build = None
    names = _pawn_names(cfg)
    try:  # spare armies the agent couldn't use -> the player is asking about them
        spares = json.loads(Path(cfg.spare_advice_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        spares = None
    dg = digest(_chat_state(), profile, armies,
                spares=spares if isinstance(spares, dict) and spares.get("status") == "stuck" else None)
    # Better INPUT: label each army's troops by pawn NAME so the LLM can match a
    # description ("đội rìu khiên") to the right uid without knowing pawn ids.
    for row in dg.get("armies", []):
        row["troops"] = _troops_label(row.get("composition") or {}, names)
    # The pawn types the player can field NOW (unlocks reset on a re-created city):
    # the LLM must pick strike_target ids from this list, never from memory.
    unlocked = _unlocked_pawn_ids(cfg)
    pawn_names = {int(k): v for k, v in names.items() if str(k).isdigit()}
    if unlocked is not None:
        dg["unlocked_pawns"] = [{"id": i, "name": pawn_names.get(i, str(i)),
                                 **({"aliases": _PAWN_ALIASES[i]} if i in _PAWN_ALIASES else {})}
                                for i in sorted(unlocked)]
    try:
        edits = propose(dg, profile, instruction=message, history=history or [])
    except BrainUnavailable as e:
        return {"ok": False, "error": "brain unavailable: %s" % e}
    except Exception as e:  # network/parse — surface, change nothing
        return {"ok": False, "error": str(e)}
    # A strike-group goal can rally/recruit/dismiss troops: it is PROPOSED for
    # confirmation (like renames), never applied straight from chat. [] (clear) is safe.
    raw_strike = None
    if isinstance(edits, dict) and "army.strike_target" in edits:
        # LLMs sometimes flatten the path ({"army.strike_target": [...]}): accept it
        edits.setdefault("army", {})
        if isinstance(edits["army"], dict):
            edits["army"].setdefault("strike_target", edits.pop("army.strike_target"))
    army_in = edits.get("army") if isinstance(edits, dict) else None
    if isinstance(army_in, dict) and army_in.get("strike_target"):
        raw_strike = army_in.pop("strike_target")
    clean = sanitize_edits(edits, profile, valid, valid_build_ids=valid_build)
    if clean:
        apply_edits(profile, clean)
        save_profile(profile, cfg.profile_path)
        append_command(cfg.commands_path, {"action": "profile_edit", "edits": clean})
    # Renames: the LLM PICKS the armies (by uid); we validate but DO NOT execute —
    # the player confirms first (confirm_renames queues the commands).
    dominant = _dominant_by_uid(armies)
    renames = sanitize_renames(edits, valid, dominant)
    # Pairs/ranges the player spelled out ("Đội 2 -> Đội 3", "Đội 2-5 thành Đội 3-6") are
    # PARSED, not left to the LLM (it renamed D3 instead of Đội 4, 2026-12-11).
    from nta_agent.brain.guard import explicit_renames
    missing: list = []
    spelled = explicit_renames(message, armies, missing)
    if spelled:
        renames = sanitize_renames({"army_renames": spelled}, valid, dominant)
    by_uid = {str(a.get("uid")): a for a in armies}
    question = str((edits or {}).get("question", "")).strip()
    # Deterministic guard after the LLM: a positional or shared-pawn-type reference
    # to an army the player didn't NAME is ambiguous -> ask instead of proposing.
    info = []
    for a in armies:
        comp = Counter(str(p.get("id")) for p in (a.get("pawns") or []))
        total = sum(comp.values())
        info.append({"uid": str(a.get("uid")), "name": a.get("name", ""),
                     "dominant": dominant.get(str(a.get("uid"))),
                     "share": (max(comp.values()) / total) if total else 1.0,
                     "troops": _troops_label(dict(comp), names)})
    from nta_agent.brain.guard import sanitize_dismissals, sanitize_strike
    # Dismissals are irreversible: PROPOSED here, confirmed on the dashboard, then queued.
    raw_dis = edits.get("army_dismissals") if isinstance(edits, dict) else None
    from nta_agent.brain.guard import reconcile_dismissals
    raw_dis, dis_fix = reconcile_dismissals(raw_dis, message, armies)
    dis_clean, dis_notes = sanitize_dismissals(raw_dis, armies)
    dis_notes = list(dis_fix) + list(dis_notes)
    from nta_agent.execution.profile import active_formation
    group = {str(u) for u in (active_formation(profile).get("group") or ())}
    dismissals = []
    for d in dis_clean:
        a = by_uid.get(d["uid"], {})
        warn = []
        if d["uid"] in group:
            warn.append("đang trong nhóm farm")
        if str(a.get("name", "")).startswith("Nâng Cấp"):
            warn.append("đội đệm nâng lính")
        if int(a.get("state", 0) or 0) != 0:
            warn.append("đang bận — agent chờ rảnh mới giải tán")
        comp = Counter(str(p.get("id")) for p in (a.get("pawns") or []))
        dismissals.append({**d, "troops": _troops_label(dict(comp), names), "warn": warn,
                           "pawn_name": names.get(str(d["pawn_id"])) if d["pawn_id"] else ""})
    from nta_agent.execution.pawn_moves import sanitize_pawn_moves, strike_conflicts
    raw_moves = _raw_pawn_moves(edits)
    moves, move_notes = sanitize_pawn_moves(raw_moves, armies, cap=_pawn_cap(cfg),
                                            pawn_names=pawn_names, unlocked=unlocked,
                                            meet=_meet_picker(cfg, armies))
    from nta_agent.execution.pawn_moves import check_names
    if moves:
        moves, name_notes = check_names(message, moves, armies)
        move_notes = list(move_notes) + name_notes
    if not moves and not move_notes and not question \
            and (raw_moves or _asks_for_pawn_move(message)):
        # never answer a rearrangement request with silence (live 2026-10-01: the brain
        # returned a bare op and nothing at all happened on screen)
        move_notes = [("Brain chưa đề xuất được thao tác tráo/chuyển lính nào — hãy nêu rõ "
                       "đội nào, loại lính nào (và đầu hay cuối đội).")]
    goal_armies = _strike_uids(cfg)
    pawn_moves = [{**m, "conflict": strike_conflicts([m], armies, goal_armies),
                   "label": pawn_move_label(m)} for m in moves]
    if pawn_moves and any(m["conflict"] for m in pawn_moves):
        # judged together: two harmless-looking moves can still break a goal army
        joint = strike_conflicts(moves, armies, goal_armies)
        pawn_moves[0]["conflict"] = pawn_moves[0]["conflict"] or joint
    strike, notices = ([], [])
    if raw_strike:
        strike, notices = sanitize_strike(raw_strike, unlocked, message, pawn_names,
                                          aliases=_PAWN_ALIASES,
                                          keep=_held_by_type(armies, _strike_uids(cfg)))
    notices = list(notices) + dis_notes + move_notes
    if strike:
        # Names the player gave belong to the NEW group (renamed once it's assembled),
        # not to whichever existing armies the LLM guessed.
        renames, question = [], ""
    elif spelled:
        question = ""  # every army was named by the player: nothing to disambiguate
    elif missing:
        # the player named armies that don't exist (e.g. the composer renamed 'Đội 2' to
        # its goal name) — say so plainly instead of the generic 'which army?'
        renames = []
        shown = ", ".join(f"\"{n}\"" for n in dict.fromkeys(missing))
        question = (f"Không có đội nào tên {shown}. Các đội hiện có:\n"
                    + "\n".join(f"• {a['name']} — {a['troops']}" for a in info))
    else:
        guard_q = rename_ambiguity(message, renames, info,
                                   aliases=[a for v in _PAWN_ALIASES.values() for a in v])
        if guard_q:
            renames, question = [], guard_q
    proposal = []
    for r in renames:
        a = by_uid.get(r["uid"], {})
        comp = Counter(str(p.get("id")) for p in (a.get("pawns") or []))
        proposal.append({"uid": r["uid"], "name": r["name"],
                         "current_name": a.get("name", ""),
                         "troops": _troops_label(dict(comp), names)})
    return {"ok": True, "applied": clean, "rationale": (edits or {}).get("rationale", ""),
            "applied_text": describe_edits(clean),
            "strike": ({"targets": strike, "summary": strike_summary(strike)}
                       if strike else None),
            "notices": notices,
            "renames": proposal, "dismissals": dismissals, "pawn_moves": pawn_moves,
            "needs_confirm": (bool(proposal) or bool(strike) or bool(dismissals)
                              or bool(pawn_moves)),
            "question": question,
            "active": profile.army.get("active", ""),
            "presets": list(profile.army.get("presets") or {}),
            "notes": profile.notes}


def confirm_renames(cfg, renames):
    """Execute confirmed renames: re-validate against the CURRENT armies, then queue
    the rename_army commands for the hands. Pure of HTTP."""
    from nta_agent.brain.guard import sanitize_renames
    armies = _armies_from_disk(cfg)
    valid = {str(a.get("uid")) for a in armies}
    clean = sanitize_renames({"army_renames": renames}, valid, _dominant_by_uid(armies))
    idx_by_uid = {str(a.get("uid")): int(a.get("index", 0) or 0) for a in armies}
    for r in clean:
        append_command(cfg.commands_path, {"action": "rename_army",
                                           "index": idx_by_uid.get(r["uid"], 0),
                                           "uid": r["uid"], "name": r["name"]})
    return {"ok": True, "queued": clean}


def _valid_build_ids():
    try:
        from nta_agent.data.config import GameConfig
        return set(GameConfig.load().in_city_build_ids())
    except Exception:
        return None


def read_profile_view(cfg) -> dict:
    """Current profile plus building-name map + in-city catalogue (for the editor),
    filtered to the current game mode (room_type from the snapshot)."""
    from nta_agent.dashboard.names import load_build_names
    from nta_agent.execution.profile import active_formation, load_profile
    profile = load_profile(cfg.profile_path)
    names = load_build_names()
    room_type = read_state(cfg.snapshot_path).get("room_type")
    try:
        from nta_agent.data.config import GameConfig
        ids = GameConfig.load().in_city_build_ids(room_type)
    except Exception:
        ids = sorted(_valid_build_ids() or set())
    catalogue = [{"id": bid, "name": names.get(bid, f"#{bid}")} for bid in ids]
    return {"active": profile.army.get("active", ""),
            "presets": list(profile.army.get("presets") or {}),
            # effective farm group (active preset's, else flat) so FarmGroupPanel
            # can restore the saved selection after a reload.
            "army": {"group": active_formation(profile).get("group") or []},
            "notes": profile.notes,
            "build": profile.build,
            "leveling": getattr(profile, "leveling", {}),
            # the player's occupy switches the dashboard shows (Giữ biên)
            # and the loss they allow (why a cell was left alone)
            "occupy": {"defend_border": bool((profile.occupy or {}).get("defend_border", False)),
                       "max_loss": float((profile.occupy or {}).get("max_loss", 0) or 0)},
            "names": {str(k): v for k, v in names.items()},
            "catalogue": catalogue}


def read_territory_view(cfg) -> dict:
    """Own territory (main city, forts with pos + auto-support, garrisons) from the snapshot."""
    st = read_state(cfg.snapshot_path)
    mw = int(st.get("map_width") or 600)
    forts = [{"index": f["index"], "auto_support": f.get("auto_support", False),
              "x": f["index"] % mw, "y": f["index"] // mw}
             for f in (st.get("forts") or [])]
    return {"main_city": st.get("main_city_index", 0), "forts": forts,
            "garrisons": st.get("garrisons") or [], "map_width": mw}


LAND_MARGIN = 30       # cells around our land whose level the map shows
_LAND_CACHE: dict = {}  # {"key": (map, box), "view": {...}}


def read_land_view(cfg, world=None) -> dict:
    """Level and resource of every cell around our land, one character a cell (rows from
    ``y0`` up): '.' impassable, '0' no resource, 'A'.. = (type 0 food, 1 wood, 2 stone) * 5 +
    level - 1. Static map data shipped with the game: no request is sent."""
    f = read_forts_view(cfg)
    pts = [(int(c[0]), int(c[1])) for c in f["owned_cells"]]
    if not pts:
        return {"t": ""}
    mw = int(read_state(cfg.snapshot_path).get("map_width") or 600)
    edge = pts + [(int(c[0]), int(c[1])) for c in f["frontier"]]
    x0 = max(0, min(p[0] for p in edge) - LAND_MARGIN)
    x1 = min(mw - 1, max(p[0] for p in edge) + LAND_MARGIN)
    y0 = max(0, min(p[1] for p in edge) - LAND_MARGIN)
    y1 = min(mw - 1, max(p[1] for p in edge) + LAND_MARGIN)
    if world is None:
        from nta_agent.execution.worldmap import shared_world
        world = shared_world()
    owned = [y * mw + x for x, y in pts]
    if world.match_ratio(owned) < 0.9 and (not world.detect(owned)
                                           or world.match_ratio(owned) < 0.9):
        return {"t": ""}          # none of the shipped maps is this match's
    key = (world.name, x0, x1, y0, y1)
    if _LAND_CACHE.get("key") != key:
        out = []
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                row = world.land(y * mw + x)
                kind, lv = int(row.get("type", 0) or 0), int(row.get("lv", 0) or 0)
                if row.get("occupy") != 1:
                    out.append(".")
                elif kind in (3, 4, 5) and 1 <= lv <= 5:
                    out.append(chr(65 + (kind - 3) * 5 + lv - 1))
                else:
                    out.append("0")
        _LAND_CACHE.update(key=key, view={"x0": x0, "x1": x1, "y0": y0, "y1": y1,
                                          "t": "".join(out)})
    return _LAND_CACHE["view"]


def read_activity(cfg) -> dict:
    """What each army is doing (activity.json, written by the agent every tick)."""
    try:
        d = json.loads(Path(cfg.activity_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    base = {"updated_at": 0, "armies": {}, "marches": {}, "rally": None, "cells": {},
            "pick": None}
    return {**base, **d} if isinstance(d, dict) else base


def read_forts_view(cfg) -> dict:
    """Fort recommendations (owned count + recs) from forts.json, if present."""
    try:
        data = json.loads(Path(cfg.forts_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"owned_count": 0, "owned_cells": [],
                "enemy_cells": [], "enemy_cities": [], "frontier": [], "recommendations": [],
                "fort_zone": [], "fort_rich": [], "fort_count": 0, "forts": [], "fort_cap": 0,
                "threats": [], "threat_summary": {"count": 0}, "pending": [], "building": []}
    return {"owned_count": data.get("owned_count", 0),
            "owned_cells": data.get("owned_cells") or [],
            "enemy_cells": data.get("enemy_cells") or [],
            "enemy_cities": data.get("enemy_cities") or [],
            "frontier": data.get("frontier") or [],
            "ally_cells": data.get("ally_cells") or [],
            "ally_cities": data.get("ally_cities") or [],
            "recommendations": data.get("recommendations") or [],
            "fort_zone": data.get("fort_zone") or [],     # where a fort may stand
            "fort_rich": data.get("fort_rich") or [],     # rich cells served, same order
            "fort_count": data.get("fort_count", 0),
            "forts": data.get("forts") or [],
            "own_buildings": data.get("own_buildings") or [],   # [x, y, city byte]
            "fort_cap": data.get("fort_cap", 0),
            "threats": data.get("threats") or [],
            "threat_summary": data.get("threat_summary") or {"count": 0},
            "pending": _read_pending_forts(cfg),
            "res_sites": data.get("res_sites") or [],     # [x, y, building id, extra per hour]
            "res_count": data.get("res_count") or {}, "res_kinds": data.get("res_kinds") or {},
            "res_building": data.get("res_building") or [],
            "res_pending": [{**r, "x": r["index"] % 600, "y": r["index"] // 600}
                            for r in city_queue.load(cfg.pending_cities_path)],
            # forts under construction (sent, not built yet) + when that was read
            "building": data.get("building") or [], "scanned_at": data.get("scanned_at")}


def read_free_rewards(cfg) -> dict:
    """The free extras' schedule (agent-written): when each is next due and what was taken."""
    try:
        d = json.loads(Path(cfg.free_rewards_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"next": d.get("next") or {}, "claimed": d.get("claimed") or {},
            "last": d.get("last") or {}, "today": d.get("today") or {}}


def read_lobby(cfg) -> dict:
    """lobby.json (agent -> dashboard): waiting for a match / not applied / in game, plus a
    still-pending apply click."""
    try:
        out = json.loads(Path(cfg.lobby_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out = {"state": "unknown"}
    try:
        req = json.loads(Path(cfg.lobby_request_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        req = {}
    applied = out.get("apply") or {}
    if req.get("op") == "apply" and req.get("at", 0) > applied.get("at", 0):
        out["apply_pending"] = req.get("room_type")
    return out


def lobby_command(cfg, body: dict) -> dict:
    """Apply to a new match of ``room_type`` — the player's click; the waiting agent sends it."""
    import time as _time
    try:
        rt = int(body.get("room_type"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "chế độ trận không hợp lệ"}
    if rt not in (0, 1, 2):
        return {"ok": False, "error": "chế độ trận không hợp lệ"}
    cur = read_lobby(cfg)
    if cur.get("state") != "not_applied":
        return {"ok": False, "error": "agent không ở trạng thái chờ đăng ký trận"}
    if rt not in (cur.get("can_play") or []):
        return {"ok": False, "error": "máy chủ không mở chế độ này cho tài khoản"}
    p = Path(cfg.lobby_request_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"seq": _time.time_ns(), "op": "apply", "room_type": rt,
                             "at": _time.time()}), encoding="utf-8")
    return {"ok": True}


DIG_CARD_TTL_S = 30 * 60  # a finished (done / cancelled) dig card stays this long, then it is gone


def read_dig(cfg, now: float | None = None) -> dict:
    """The dig status (dig.json, written by the agent's DigService) + whether a
    dashboard request is still waiting for the agent to pick it up. A dig that finished
    (done / cancelled) is shown for DIG_CARD_TTL_S and then reads as idle — it must not
    sit on the map panel for ever; a failed one stays, the player has to look at it."""
    try:
        d = json.loads(Path(cfg.dig_state_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    try:
        req = json.loads(Path(cfg.dig_request_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        req = {}
    pending = bool(req.get("seq") is not None and req.get("seq") != d.get("seq"))
    out = {"state": "idle", **d, "pending": pending}
    if out["state"] in ("done", "cancelled") and not pending:
        import time as _time
        ended = d.get("done_at") or d.get("updated_at")
        if isinstance(ended, (int, float)) and (_time.time() if now is None else now) - ended > DIG_CARD_TTL_S:
            return {"state": "idle", "pending": False}
    if pending and req.get("op") == "dismiss" and out["state"] in ("done", "cancelled", "failed"):
        return {"state": "idle", "pending": False}
    if pending:
        out["pending_op"] = req.get("op")
        if req.get("op") == "cancel":  # show it at once: the agent stops digging on read
            out["state"] = "cancelled"
            out["cancel_pending"] = True
    return out


def dig_command(cfg, op: str, body: dict) -> dict:
    """request {index, buffer} | confirm | replan | cancel, and for a path the player
    DRAWS: evaluate {path, buffer} | confirm_path | set_forts {forts} | cancel_draft
    -> dig_request.json (a fresh seq), which the agent's DigService answers in dig.json."""
    import time as _time
    if op not in ("request", "confirm", "cancel", "replan", "evaluate", "confirm_path",
                  "set_forts", "cancel_draft", "dismiss"):
        return {"ok": False, "error": "thao tác không hợp lệ"}
    req = {"seq": _time.time_ns(), "op": op}
    if op in ("evaluate", "set_forts"):
        key = "path" if op == "evaluate" else "forts"
        raw = body.get(key)
        try:
            cells = [int(c) for c in raw] if isinstance(raw, list) else None
        except (TypeError, ValueError):
            cells = None
        if cells is None or (op == "evaluate" and not cells):
            return {"ok": False, "error": "cần vẽ ít nhất một ô" if op == "evaluate"
                    else "danh sách Cứ Điểm không hợp lệ"}
        if len(cells) > 300 or any(not 0 <= c < 600 * 600 for c in cells):
            return {"ok": False, "error": "đường vẽ quá dài hoặc có ô ngoài bản đồ"}
        req[key] = cells
        if op == "evaluate":
            try:
                req["buffer"] = max(0, min(6, int(body.get("buffer", 2))))
            except (TypeError, ValueError):
                req["buffer"] = 2
    if op == "request":
        try:
            idx = int(body["index"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "cần chọn ô đích"}
        if not 0 <= idx < 600 * 600:
            return {"ok": False, "error": "ô ngoài bản đồ"}
        try:
            buffer = int(body.get("buffer", 2))
        except (TypeError, ValueError):
            buffer = 2
        req.update(index=idx, buffer=max(0, min(6, buffer)))
    p = Path(cfg.dig_request_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(req), encoding="utf-8")
    swap_in(tmp, p)
    return {"ok": True, **read_dig(cfg)}


def read_leveling(cfg) -> dict:
    """Buffer leveling: the proposal (agent-written), its approval, each buffer's
    phase, and the configured leveling groups."""
    from nta_agent.execution.profile import load_profile
    from nta_agent.runtime import buffers
    st = buffers.load(cfg.buffers_path)
    groups = (load_profile(cfg.profile_path).leveling or {}).get("groups") or []
    return {**st, "groups": groups}


def confirm_leveling(cfg) -> dict:
    """The player approves the current proposal; the agent then runs its setup."""
    from nta_agent.runtime import buffers
    st = buffers.load(cfg.buffers_path)
    if not st.get("proposal"):
        return {"ok": False, "error": "chưa có đề xuất (agent phải đang chạy)"}
    buffers.approve(cfg.buffers_path)
    return {"ok": True, **read_leveling(cfg)}


def order_city(cfg, index) -> dict:
    """The player wants the resource building this cell's land takes: checked against the
    agent's last scan, then queued (the ``ResourceBuild`` rule sends it)."""
    fv = read_forts_view(cfg)
    site = next((s for s in fv["res_sites"] if int(s[1]) * 600 + int(s[0]) == index), None)
    if site is None:
        return {"ok": False, "error": "không xây được ở ô này: phải là ô trống của bạn, "
                                      "có tài nguyên và từ cấp 2"}
    bid = int(site[2])
    ordered = [r for r in fv["res_pending"] if r["id"] == bid and r["index"] != index]
    cap = int((fv["res_kinds"].get(str(bid)) or {}).get("cap") or 0)
    if cap and int(fv["res_count"].get(str(bid)) or 0) + len(ordered) >= cap:
        return {"ok": False, "error": f"đã đủ {cap} công trình loại này"}
    if any(p["index"] == index for p in fv["pending"]):
        return {"ok": False, "error": "ô này đang chờ xây Cứ Điểm"}
    city_queue.add(cfg.pending_cities_path, index, bid)
    return {"ok": True, "index": index, "id": bid}


def cancel_city(cfg, index) -> dict:
    """Drop a map building still waiting, or ask the agent to stop one under construction."""
    from nta_agent.runtime import fort_queue
    if city_queue.remove(cfg.pending_cities_path, index):
        return {"ok": True, "sent": False}
    if index in fort_queue.load(cfg.pending_forts_path):
        fort_queue.remove(cfg.pending_forts_path, index)
        return {"ok": True, "sent": False}
    fv = read_forts_view(cfg)
    if not any(b.get("index") == index for b in fv["building"] + fv["res_building"]):
        return {"ok": False, "error": "ô này không có công trình đang xây"}
    append_command(cfg.commands_path, {"action": "cancel_city", "index": index})
    return {"ok": True, "sent": True}


def read_build_queue(cfg) -> dict:
    """For the queue panel: what cancelling each running step gives back (the game's own
    rule: the price of the level before) and the buildings the player told to leave alone."""
    from nta_agent.data.config import GameConfig, parse_cost
    try:
        rows = GameConfig.load().table("buildAttr")
    except (OSError, ValueError):
        rows = {}
    refund = {}
    for q in read_state(cfg.snapshot_path).get("build_queue") or []:
        lv = int(q.get("lv", 0) or 0)
        row = rows.get(int(q.get("id", 0) or 0) * 1000 + lv - 2) if lv > 1 else None
        refund[str(q.get("uid"))] = parse_cost((row or {}).get("up_cost", ""))
    names = load_build_names()
    return {"refund": refund, "held": [{"id": i, "name": build_label(names, i)}
                                       for i in sorted(city_queue.held(cfg.held_builds_path))]}


def cancel_build(cfg, uid, lv) -> dict:
    """Ask the agent to stop one in-city construction, exactly the step the player saw."""
    q = next((q for q in read_state(cfg.snapshot_path).get("build_queue") or []
              if str(q.get("uid")) == uid and int(q.get("lv", 0) or 0) == lv), None)
    if q is None:
        return {"ok": False, "error": "công trình đã xong hoặc không còn trong hàng đợi"}
    main = int(read_state(cfg.snapshot_path).get("main_city_index") or 0)
    append_command(cfg.commands_path, {"action": "cancel_build", "uid": uid, "lv": lv,
                                       "build_id": int(q.get("id", 0) or 0),
                                       "index": int(q.get("index", 0) or 0) or main})
    return {"ok": True}


def read_heroes(cfg) -> dict:
    """The agent's hero view + the soldiers each ready hero could be given to."""
    from nta_agent.execution import heroes
    try:
        view = json.loads(Path(cfg.heroes_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"hall_lv": 0, "slots": [], "choices": [], "soldiers": {}}
    armies = _armies_from_disk(cfg)
    view["soldiers"] = {str(s["hero"]["id"]): heroes.soldiers_for(s["hero"]["pawn_id"], armies)
                        for s in view["slots"] if s["state"] == heroes.FREE}
    return view


def order_hero(cfg, what: str, body: dict) -> dict:
    """The player confirmed a hero for a slot / a soldier for a hero: checked, then sent to
    the agent, which checks again on the live state."""
    from nta_agent.execution import heroes
    view, hid = read_heroes(cfg), int(body["hero_id"])
    if what == "worship":
        cmd = {"action": "worship_hero", "slot": int(body["slot"]), "hero_id": hid}
        why = heroes.check_worship(view, cmd["slot"], hid)
    else:
        cmd = {"action": "avatar_hero", "hero_id": hid, "army_uid": str(body["army_uid"]),
               "pawn_uid": str(body["pawn_uid"])}
        why, _ = heroes.check_avatar(view, _armies_from_disk(cfg), hid, cmd["army_uid"],
                                     cmd["pawn_uid"])
    if why:
        return {"ok": False, "error": "Không làm được: " + why}
    append_command(cfg.commands_path, cmd)
    return {"ok": True}


def _talk_seen(cfg) -> dict:
    try:
        d = json.loads(Path(cfg.talk_read_path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def read_talk(cfg) -> dict:
    """Player chats + how many messages of each the player has not seen here."""
    from nta_agent.runtime.talk_service import alliance_on
    on = alliance_on(cfg)
    try:
        view = json.loads(Path(cfg.talk_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"channels": [], "unread": 0, "results": [], "alliance_on": on}
    view["alliance_on"] = on
    if not on:                            # at once, also while the agent is stopped
        view["channels"] = [c for c in view["channels"] if c["kind"] != "alli"]
    seen = _talk_seen(cfg)
    for c in view["channels"]:
        since = float(seen.get(c["id"]) or 0)
        new = sum(1 for m in c["msgs"] if not m["mine"] and m["at"] > since)
        if c["kind"] == "alli" and not since:
            new = 0                       # never opened here: its whole past is not "new"
        # friends: before their history is read only the server's count is known
        c["unread"] = max(new if since else 0, int(c.get("unread") or 0)) if c["kind"] == "friend" else new
    view["unread"] = sum(c["unread"] for c in view["channels"])
    return view


def talk_order(cfg, what: str, body: dict, running: bool) -> dict:
    """The player opened a chat, wrote a message, or wants a private chat with someone."""
    from nta_agent.runtime.talk_service import check_text
    if what == "alliance":
        path = Path(cfg.talk_settings_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"alliance": body["on"] is True}), encoding="utf-8")
        return {"ok": True}
    if what == "read":
        ch, view = str(body["channel"]), read_talk(cfg)
        c = next((c for c in view["channels"] if c["id"] == ch), None)
        if c is None:
            return {"ok": False, "error": "kênh này không còn"}
        last = max((m["at"] for m in c["msgs"]), default=0)
        seen = _talk_seen(cfg)
        if last > float(seen.get(ch) or 0):
            Path(cfg.talk_read_path).write_text(json.dumps({**seen, ch: last}), encoding="utf-8")
        if running and c["kind"] == "friend" and (not c.get("loaded") or c["unread"]):
            append_command(cfg.talk_commands_path, {"action": "open", "channel": ch})
        return {"ok": True}
    if not running:
        return {"ok": False, "error": "Agent chưa chạy nên không gửi được"}
    if what == "add":
        cmd = {"action": "add", "name": str(body["name"]).strip()}
        why = "" if cmd["name"] else "chưa nhập tên"
    else:
        cmd = {"action": "send", "channel": str(body["channel"]), "text": str(body["text"]).strip(),
               "reply": str(body.get("reply") or "")}
        why = check_text(cmd["text"], cmd["channel"].startswith("f_"))
    if why:
        return {"ok": False, "error": "Không gửi được: " + why}
    return {"ok": True, "id": append_command(cfg.talk_commands_path, cmd)}


def read_errand(cfg, what: str) -> dict:
    """The mailbox or the market as the agent last wrote it."""
    try:
        view = json.loads(Path(getattr(cfg, f"{what}_path")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"results": []}
    if what == "mail":
        view["unread"] = sum(1 for m in view["mails"] if m["state"] != 2)
    return view


def errand_order(cfg, what: str, action: str, body: dict, running: bool) -> dict:
    """Queue what the player confirmed; the agent checks it again before sending."""
    fields = ERRANDS[what].get(action)
    if fields is None:
        raise ValueError(action)
    if not running:
        return {"ok": False, "error": "Agent chưa chạy nên không làm được"}
    cmd = {"action": action, **{k: conv(body[k]) for k, conv in fields.items()}}
    return {"ok": True, "id": append_command(getattr(cfg, f"{what}_commands_path"), cmd)}


def _uids(v) -> list[str]:
    if not isinstance(v, list):
        raise TypeError("uids")
    return [str(u) for u in v]


ERRANDS = {
    "mail": {"refresh": {}, "read": {"uid": str}, "claim": {"uid": str}, "delete": {"uid": str},
             "delete_read": {"uids": _uids}},
    "market": {"refresh": {}, "cancel": {"uid": str}, "buy": {"uid": str}, "find": {"name": str},
               "sell": {"sell": int, "count": int, "buy": int, "price": int, "only_alliance": bool},
               "exchange": {"sell": int, "count": int, "buy": int, "get": int},
               "give": {"to": str, "res": int, "count": int}},
}


def _read_pending_forts(cfg) -> list:
    """Fort cells queued to build (waiting on resources), as [{index, x, y}]."""
    from nta_agent.runtime import fort_queue
    out = []
    for idx in fort_queue.load(cfg.pending_forts_path):
        out.append({"index": idx, "x": idx % 600, "y": idx // 600})
    return out


def read_failures(cfg) -> dict:
    """Recent failure-ledger events (failures.json) for the learning panel."""
    try:
        rows = json.loads(Path(cfg.failures_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    return {"failures": list(reversed(rows))[:30] if isinstance(rows, list) else []}


def read_lessons(cfg) -> dict:
    """Distilled lessons (lessons.json) for the learning panel."""
    try:
        rows = json.loads(Path(cfg.lessons_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    return {"lessons": rows if isinstance(rows, list) else []}


def read_health(cfg) -> dict:
    """Connection-health telemetry (health.json) for the status header (F1)."""
    try:
        return json.loads(Path(cfg.health_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"connected": False, "last_activity_age": 0, "recover_count": 0,
                "degraded": False}


def read_settings() -> dict:
    from nta_agent import settings
    return settings.view()


def update_settings(body: dict) -> dict:
    from nta_agent import settings
    if not isinstance(body, dict) or not body:
        return {"ok": False, "error": "không có gì để lưu"}
    gv = str(body.get("game_version") or "").strip()
    if gv and not re.fullmatch(r"\d+(\.\d+){1,3}", gv):
        return {"ok": False, "error": "phiên bản khai báo phải dạng số, ví dụ 4.4.8"}
    serial = str(body.get("adb_serial") or "").strip()
    if serial.isdigit():  # issue #79: "5555" is not a serial adb knows
        return {"ok": False, "error": f"serial '{serial}' không hợp lệ — dùng emulator-5554 "
                                      f"hoặc 127.0.0.1:{serial}"}
    try:
        settings.set_values(body)
    except KeyError as e:
        return {"ok": False, "error": f"khoá không hợp lệ: {e.args[0]}"}
    return {"ok": True, "settings": settings.view()}


def _key_problem(key: str) -> str:
    """Why a key can't be an OpenAI key (they start with "sk-"), else ""."""
    return "" if key.startswith("sk-") else (
        f"giá trị không giống OpenAI key (bắt đầu bằng '{key[:3]}…', OpenAI key bắt đầu bằng 'sk-')")


def _denied(settings) -> str:
    """401 message that names where the key came from (issue #80)."""
    if settings.source("openai_api_key") == "env":
        return ("key bị từ chối (401) — đang dùng key từ biến môi trường OPENAI_API_KEY "
                "của Windows; nhập key trong Cài đặt để thay")
    return "key bị từ chối (401)"


def test_openai_key(opener=None) -> dict:
    """Probe the stored key with GET /v1/models (free). Never echoes the key."""
    import urllib.error
    import urllib.request

    from nta_agent import settings
    key = settings.get("openai_api_key")
    if not key:
        return {"ok": False, "error": "chưa nhập OpenAI API key"}
    if _key_problem(key):
        return {"ok": False, "error": _key_problem(key)}
    req = urllib.request.Request("https://api.openai.com/v1/models",
                                 headers={"Authorization": "Bearer " + key})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=8) as r:
            return {"ok": 200 <= r.status < 300}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": _denied(settings) if e.code == 401 else f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "error": f"không kết nối được: {e}"}


_CHAT_PREFIXES = ("gpt-", "chatgpt-", "o1", "o3", "o4")
_NOT_CHAT = ("audio", "realtime", "tts", "transcribe", "image", "search", "embedding",
             "instruct", "moderation", "whisper", "dall-e",
             "codex", "-pro", "gpt-live")  # Responses-API-only / non-chat families
_SNAPSHOT = re.compile(r"-\d{4}-\d{2}-\d{2}$|-\d{4}$")


def list_openai_models(opener=None) -> dict:
    """Chat-capable models the stored key can use (GET /v1/models), for the Settings
    dropdown. Dated snapshots and non-chat families are hidden to keep it short."""
    import urllib.error
    import urllib.request

    from nta_agent import settings
    key = settings.get("openai_api_key")
    if not key:
        return {"ok": False, "models": [], "error": "chưa nhập OpenAI API key"}
    if _key_problem(key):
        return {"ok": False, "models": [], "error": _key_problem(key)}
    req = urllib.request.Request("https://api.openai.com/v1/models",
                                 headers={"Authorization": "Bearer " + key})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "models": [],
                "error": _denied(settings) if e.code == 401 else f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "models": [], "error": f"không lấy được danh sách: {e}"}
    ids = sorted({m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)})
    models = [i for i in ids if i.startswith(_CHAT_PREFIXES)
              and not any(x in i for x in _NOT_CHAT) and not _SNAPSHOT.search(i)]
    return {"ok": True, "models": models}


def read_app_info() -> dict:
    from nta_agent import paths
    return {"version": paths.app_version(), "packaged": paths.is_packaged(),
            "data_dir": str(paths.data_dir())}


def read_forge_view(cfg) -> dict:
    """Recast panel: agent-written forge.json rows, with targets re-read FRESH from
    forge_targets.json so an edit shows immediately (not on the next agent tick)."""
    from nta_agent.runtime import forge_targets
    try:
        data = json.loads(Path(cfg.forge_view_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    targets = forge_targets.load(cfg.forge_targets_path)
    equips = [{**e, "target": targets.get(str(e.get("uid")))}
              for e in (data.get("equips") or []) if isinstance(e, dict)]
    return {"equips": equips, "busy": data.get("busy"), "iron": data.get("iron", 0),
            "smelting": data.get("smelting"), "fixator": data.get("fixator", 0),
            "craft_waiting": data.get("craft_waiting") or [],
            "recast_held": bool(data.get("recast_held")),
            "busy_craft": bool(data.get("busy_craft")), "busy_name": data.get("busy_name") or ""}


def _smelt_raw(cfg) -> dict:
    try:
        return json.loads(Path(cfg.smelt_view_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read_smelt_view(cfg) -> dict:
    """Smelting tab (agent-written smelt.json), without the raw EquipInfo."""
    data = _smelt_raw(cfg)
    return {k: v for k, v in data.items() if k != "raw"} or {"mains": [], "slots": 0}


def _smelt_pick(data: dict, body: dict):
    """(main row, [vice candidate rows], error) for a {main_uid, vice_ids} choice."""
    uid = str((body or {}).get("main_uid") or "")
    main = next((m for m in data.get("mains") or [] if m.get("uid") == uid), None)
    if main is None:
        return None, [], "không thấy trang bị chuyên dụng này"
    try:
        ids = [int(i) for i in (body or {}).get("vice_ids") or []]
    except (TypeError, ValueError):
        return main, [], "món phụ không hợp lệ"
    by_id = {int(c["id"]): c for c in main.get("candidates") or []}
    if len(set(ids)) != len(ids):
        return main, [], "một món phụ chỉ chọn một lần"
    missing = [i for i in ids if i not in by_id]
    if missing:
        return main, [], f"món không dung luyện được vào món này: {missing}"
    return main, [by_id[i] for i in ids], ""


def smelt_preview_for(cfg, body: dict) -> dict:
    """What smelting ``vice_ids`` into ``main_uid`` would give (no game call)."""
    from nta_agent.execution.exclusive import smelt_preview
    from nta_agent.runtime import world_random
    data = _smelt_raw(cfg)
    main, vices, err = _smelt_pick(data, body)
    if err:
        return {"ok": False, "error": err}
    raw = data.get("raw") or {}
    pool = world_random.load(cfg.world_random_path).get(int(main["id"])) or main.get("pool") or []
    p = smelt_preview(raw.get(main["uid"]) or {},
                      [(int(v["id"]), raw.get(v["uid"]) or {}) for v in vices], pool)
    texts = {(int(v["id"]), int(x["type"])): x.get("text") for v in vices for x in v["effects"]}
    for a in p["added"]:
        a["text"] = texts.get((a["from"], a["type"])) or f"hiệu ứng #{a['type']}"
        a["in_pool"] = a["type"] in pool
    return {"ok": True, **p}


def queue_smelt(cfg, body: dict) -> dict:
    """Validate a confirmed smelt / restore from the dashboard and queue it for the
    agent (the agent NEVER smelts or restores on its own)."""
    data = _smelt_raw(cfg)
    action = (body or {}).get("action")
    if data.get("smelting"):
        return {"ok": False, "error": "đang dung luyện — chờ xong đã"}
    if data.get("forging"):
        return {"ok": False, "error": "đang rèn — không dung luyện được lúc này"}
    main, vices, err = _smelt_pick(data, {**(body or {}),
                                          "vice_ids": (body or {}).get("vice_ids") or []})
    if err:
        return {"ok": False, "error": err}
    if action == "restore_smelt":
        if not main.get("smelted_from"):
            return {"ok": False, "error": "món này chưa dung luyện gì"}
        cid = append_command(cfg.commands_path, {"action": "restore_smelt",
                                                 "main_uid": main["uid"]})
        return {"ok": True, "id": cid}
    if action != "smelt":
        return {"ok": False, "error": "bad action"}
    if not vices:
        return {"ok": False, "error": "chọn ít nhất một món phụ"}
    if len(vices) > int(data.get("slots") or 0):
        return {"ok": False, "error": f"Tiệm Rèn mới mở {int(data.get('slots') or 0)} ô dung luyện"}
    if int(data.get("fixator") or 0) < len(vices):
        return {"ok": False, "error": f"cần {len(vices)} máy cố định"}
    cid = append_command(cfg.commands_path, {"action": "smelt", "main_uid": main["uid"],
                                             "vice_ids": [int(v["id"]) for v in vices]})
    return {"ok": True, "id": cid}


def set_forge_target(cfg, body: dict) -> dict:
    """Set/remove one equip's recast target. Either per-stat minimums
    ``{uid, budget, mins: {"<effectType>.value"|"<effectType>.odds": min}}`` (blank =
    don't care), ``{uid, budget, recasts}`` for an equip the game limits to N recasts,
    or the legacy ``{uid, budget, threshold_pct}``; ``{uid, remove}``."""
    import re as _re

    from nta_agent.runtime import forge_targets
    uid = str((body or {}).get("uid") or "").strip()
    if not uid:
        return {"ok": False, "error": "thiếu uid"}
    if body.get("remove"):
        forge_targets.remove(cfg.forge_targets_path, uid)
        return {"ok": True}
    try:
        budget = int(body.get("budget"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "ngân sách không hợp lệ"}
    if budget < 0:
        return {"ok": False, "error": "ngân sách ≥ 0"}
    try:  # exclusive equips: per-item fixator budget (optional)
        fix_budget = int(body.get("fixator_budget") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "ngân sách máy cố định không hợp lệ"}
    if fix_budget < 0:
        return {"ok": False, "error": "ngân sách máy cố định ≥ 0"}
    equip = next((e for e in read_forge_view(cfg)["equips"] if str(e.get("uid")) == uid), None)
    limit = int((equip or {}).get("recast_limit") or 0)
    if limit:  # each recast only adds to it: the goal is a count, never a stat minimum
        try:
            recasts = int(body.get("recasts"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "số lần rèn không hợp lệ"}
        if not 1 <= recasts <= limit:
            return {"ok": False, "error": f"số lần rèn phải từ 1 đến {limit}"}
        forge_targets.set_target(cfg.forge_targets_path, uid, 1.0, budget, recasts=recasts)
        return {"ok": True}
    if "mins" in body:
        # The rollable range of each effect number (from the agent's forge view): a
        # minimum above the best roll can never be met — the agent would burn the whole
        # iron budget — and one below the worst roll means nothing. Unknown -> unchecked.
        bounds = {}
        for p in (equip or {}).get("possible") or []:
            for part in ("value", "odds"):
                bounds[f"{p.get('type')}.{part}"] = (list(p.get(f"{part}_range") or []),
                                                     p.get("label") or "")
        mins = {}
        for k, v in (body.get("mins") or {}).items():
            if v in ("", None):
                continue  # blank = don't care about this stat
            if not _re.fullmatch(r"\d+\.(value|odds)", str(k)):
                return {"ok": False, "error": f"chỉ số không hợp lệ: {k}"}
            try:
                fv = float(v)
            except (TypeError, ValueError):
                return {"ok": False, "error": f"mức tối thiểu không hợp lệ: {k}"}
            if fv < 0:
                return {"ok": False, "error": "mức tối thiểu ≥ 0"}
            if str(k) in bounds:
                rng, label = bounds[str(k)]
                what = ("tỉ lệ" if str(k).endswith(".odds") else "giá trị") + f" của «{label}»"
                if len(rng) < 2:
                    return {"ok": False, "error": f"{what} không có số để đặt mức"}
                lo, hi = float(rng[0]), float(rng[1])
                if not lo <= fv <= hi:
                    return {"ok": False,
                            "error": f"{what} chỉ roll được {rng[0]}–{rng[1]}; "
                                     f"mức {v} nằm ngoài khoảng"}
            mins[str(k)] = fv
        if not mins:
            return {"ok": False, "error": "đặt ít nhất một mức tối thiểu"}
        forge_targets.set_target(cfg.forge_targets_path, uid, 1.0, budget, mins=mins,
                                 fixator_budget=fix_budget)
        return {"ok": True}
    try:
        pct = float(body.get("threshold_pct"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "ngưỡng không hợp lệ"}
    if not 0 <= pct <= 100:
        return {"ok": False, "error": "ngưỡng 0–100%"}
    forge_targets.set_target(cfg.forge_targets_path, uid, pct / 100.0, budget)
    return {"ok": True}


_BUILD_ECODE = {"500013": "đã có trong hàng đợi xây", "500014": "hàng đợi xây đã đầy",
                "500034": "đã có công trình cùng loại chưa max cấp"}


def read_build_rejections(cfg, n: int = 5) -> list[dict]:
    """The latest build_rejected events (issue #82): what the server refused and why,
    newest first, with the building's name."""
    names = load_build_names()
    out: list[dict] = []
    for e in reversed(tail_events(cfg.event_log_path, n, only="build_rejected")):
        d = e.get("detail") or {}
        bid = int(d.get("build_id") or 0)
        out.append({"ts": e.get("ts"), "kind": d.get("kind"), "build_id": bid,
                    "name": build_label(names, bid), "ecode": d.get("ecode"),
                    "reason": _BUILD_ECODE.get(str(d.get("ecode")), "")})
    return out


def login_block(event_log_path) -> dict | None:
    """Why the agent cannot log in, from the latest events: ``security`` (ecode 500114 —
    the server may now require the secure-login / anti-bot fields) or ``version`` (ecode
    500060 and the game data could not be updated yet). None once it logged in again."""
    from nta_agent.dashboard.data import tail_events
    block = None
    for e in tail_events(Path(event_log_path), 300):
        kind, d = e.get("kind"), e.get("detail")
        if kind == "login_security_required":
            block = {"reason": "security", "ts": e.get("ts"), "detail": str(d or "")}
        elif kind == "game_update" and isinstance(d, dict) and not d.get("ok"):
            block = {"reason": "version", "ts": e.get("ts"), "detail": str(d.get("detail") or "")}
        elif kind == "maintenance":
            d = d if isinstance(d, dict) else {}
            block = {"reason": "maintenance", "ts": e.get("ts"), "detail": "",
                     "starts": d.get("starts"), "until": d.get("until")}
        elif kind in ("maintenance_over", "server_kicked", "login_elsewhere", "other_banned",
                      "emulator_busy"):
            block = {"reason": kind, "ts": e.get("ts"), "detail": str(d or "")}
        elif kind in ("started", "recovered", "game_updated", "emulator_free"):
            block = None
    return block


def read_alerts(cfg) -> dict:
    """Early-warning state (alerts.json): capture / incoming enemy marches / approach,
    plus ``login_block`` (derived from the event log: the agent cannot log in)."""
    try:
        out = json.loads(Path(cfg.alerts_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out = {"level": "ok", "captured": None, "incoming": [], "approach": {}}
    if isinstance(out, dict):
        from nta_agent.io.api.gate import read_ban
        ban = read_ban(cfg.ban_path)
        out["login_block"] = (login_block(cfg.event_log_path) if ban is None else
                              {"reason": "banned", "ts": ban.get("at"), "detail": "",
                               "type": ban.get("type"), "until": ban.get("until")})
    return out


def read_errors(cfg) -> dict:
    """Structured error summary (errors.jsonl) for a post-run review."""
    from nta_agent.runtime.errorlog import ErrorLog
    try:
        from nta_agent.data.config import GameConfig
        config = GameConfig.load()
    except Exception:
        config = None
    return ErrorLog(cfg.errors_path, config).summary()


def read_intel(cfg) -> dict:
    """Assemble the intel & advisory report (Phase I) from snapshot + forts.json,
    plus the brain's human-facing advice (Phase B)."""
    from nta_agent.execution.intel import build_report
    try:
        advice = json.loads(Path(cfg.brain_advice_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        advice = []
    report = build_report(read_state(cfg.snapshot_path), read_forts_view(cfg),
                          brain_advice=advice)
    try:  # spare armies: ok / stuck (SpareArmies rule)
        report["spares"] = json.loads(Path(cfg.spare_advice_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report["spares"] = None
    from nta_agent.runtime.config import brain_auto
    report["brain_auto"] = brain_auto()      # off: its lessons are not used, so not shown
    return report


def handle_profile_edit(cfg, edits: dict) -> dict:
    """Apply a structured (non-LLM) profile edit: sanitize -> persist -> queue command."""
    from nta_agent.brain.guard import sanitize_edits
    from nta_agent.execution.profile import apply_edits, load_profile, save_profile
    profile = load_profile(cfg.profile_path)
    # army.group is validated against real army uids; without them a group edit
    # (farm-group picker) would be filtered to empty. Read them from armies.json.
    try:
        armies = json.loads(Path(cfg.armies_path).read_text(encoding="utf-8"))
        valid_uids = {str(a.get("uid")) for a in armies if isinstance(a, dict)}
    except (OSError, ValueError):
        valid_uids = set()
    clean = sanitize_edits(edits, profile, valid_uids, valid_build_ids=_valid_build_ids())
    apply_edits(profile, clean)
    save_profile(profile, cfg.profile_path)
    append_command(cfg.commands_path, {"action": "profile_edit", "edits": clean})
    return {"ok": True, "applied": clean, "build": profile.build}


def accounts_order(hub, slot, action: str, body: dict) -> dict:
    """What the accounts panel asks for. ``slot`` = the account of the request."""
    import base64
    import binascii

    from nta_agent import account_data, accounts
    busy = {"ok": False, "error": "Đang làm việc khác với LDPlayer, chờ xong đã."}
    acc_id = slot.cfg.account
    try:
        if action == "scan":
            return {"ok": True} if hub.scan() else busy
        if action == "add":
            return {"ok": True, "id": hub.add(int(body["android_user"])).id}
        if action == "rename":
            return {"ok": True, "name": accounts.rename(acc_id, body.get("name")).name or accounts.who(acc_id)["name"]}
        if action == "remove":
            hub.remove(acc_id)
            return {"ok": True}
        if action == "open":
            if slot.running and not body.get("force"):
                return {"ok": False, "confirm": True,
                        "error": "Agent của tài khoản này đang chạy. Mở game sẽ làm agent dừng."}
            return {"ok": True} if hub.open_game(acc_id) else busy
        if action == "import":
            if slot.running:
                return {"ok": False, "error": "Dừng agent của tài khoản này trước khi nhập."}
            raw = base64.b64decode(str(body.get("data") or ""), validate=True)
            others = [s.cfg for s in hub.slots() if s is not slot]
            return {"ok": True, "files": account_data.import_(
                slot.cfg, raw, others=others, force=bool(body.get("force")))}
    except account_data.OtherCity as e:
        return {"ok": False, "confirm": True, "error": f"Không nhập: {e}."}
    except (binascii.Error, KeyError, TypeError):
        return {"ok": False, "error": "yêu cầu không hợp lệ"}
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "không có việc này"}


class DashboardServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR lets a SECOND server bind a port already in use; both then
    # answer at random (2026-12-20: an old dashboard kept running the agent on stale
    # code). Bind exclusively so a second start fails instead.
    allow_reuse_address = os.name != "nt"
    # The page loads ~25 modules at once. With the default queue of 5 Windows refuses the
    # overflow, one module goes missing and the page stays blank (11 of 20 loads measured).
    request_queue_size = 128

    def server_bind(self):
        import socket
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, addr, handler, cfg: RuntimeConfig):
        super().__init__(addr, handler)
        self.build_names = load_build_names()
        from nta_agent.dashboard.accounts_hub import AccountHub
        self.hub = AccountHub(cfg)
        from nta_agent.gameupdate import GameUpdateService
        self.game_update = GameUpdateService(cfg.log_dir / "gameupdate.json")


    # the first account, for whoever does not say which one
    @property
    def cfg(self):
        return self.hub.main.cfg

    @property
    def supervisor(self):
        return self.hub.main.supervisor

    @supervisor.setter
    def supervisor(self, value):
        self.hub.main.supervisor = value


class Handler(BaseHTTPRequestHandler):
    def _slot(self, parsed):
        """The account the page is showing (``?account=``), or None after answering 400:
        an unknown one never falls back to the first account."""
        from nta_agent.accounts import UnknownAccount
        try:
            return self.server.hub.slot(parse_qs(parsed.query).get("account", [""])[0])
        except UnknownAccount as e:
            self._drain()
            self._json(400, {"ok": False, "error": str(e), "unknown_account": True})
            return None

    def _drain(self):
        """Read a request body nobody needs: answering with it unread resets the connection
        on Windows."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
        except (ValueError, TypeError):
            pass

    def log_message(self, *a):  # silence stderr access logs
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _body(self):
        """Parsed JSON object body, or None (after replying 400) when malformed."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            body = None
        if not isinstance(body, dict):
            self._json(400, {"ok": False, "error": "bad json"})
            return None
        return body

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/accounts":
            self._json(200, self.server.hub.view(read_alerts))
            return
        slot = self._slot(parsed)
        if slot is None:
            return
        cfg = slot.cfg
        if parsed.path == "/api/accounts/export":
            from nta_agent import account_data
            data = account_data.export(cfg)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="NTA-{cfg.account}.zip"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif parsed.path == "/api/state":
            state = read_state(cfg.snapshot_path)
            if state.get("ok"):
                for b in state.get("builds", []):
                    b["name"] = build_label(self.server.build_names, b.get("id", 0))
            self._json(200, state)
        elif parsed.path == "/api/gameupdate":
            q = parse_qs(parsed.query)
            svc = self.server.game_update
            d = svc.check() if q.get("refresh", ["0"])[0] == "1" else svc.state()
            self._json(200, {**d, "agent_running": self.server.hub.any_running()})
        elif parsed.path == "/api/chat/notices":
            q = parse_qs(parsed.query)
            try:
                since = float(q.get("since", ["0"])[0])
            except ValueError:
                since = 0.0
            self._json(200, chat_notices(cfg.event_log_path, since))
        elif parsed.path == "/api/events":
            q = parse_qs(parsed.query)
            try:
                n = int(q.get("n", ["50"])[0])
            except ValueError:
                n = 50
            n = max(1, min(n, 500))
            skip = [k for k in q.get("skip", [""])[0].split(",") if k]
            self._json(200, tail_events(cfg.event_log_path, n, skip))
        elif parsed.path == "/api/update/log":
            from nta_agent import paths
            try:
                lines = (paths.run_dir() / "updater.log").read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            self._json(200, {"lines": lines[-15:]})
        elif parsed.path == "/api/build/rejections":
            self._json(200, read_build_rejections(cfg))
        elif parsed.path == "/api/decisions":
            self._json(200, read_json_array(cfg.decisions_path))
        elif parsed.path in ("/api/mail", "/api/market"):
            self._json(200, read_errand(cfg, parsed.path[5:]))
        elif parsed.path == "/api/talk":
            self._json(200, read_talk(cfg))
        elif parsed.path == "/api/heroes":
            self._json(200, read_heroes(cfg))
        elif parsed.path == "/api/equipment":
            self._json(200, read_json_array(cfg.equipment_path))
        elif parsed.path == "/api/armies":
            self._json(200, read_json_array(cfg.armies_path))
        elif parsed.path == "/api/profile":
            self._json(200, read_profile_view(cfg))
        elif parsed.path == "/api/territory":
            self._json(200, read_territory_view(cfg))
        elif parsed.path == "/api/activity":
            self._json(200, read_activity(cfg))
        elif parsed.path == "/api/build/queue":
            self._json(200, read_build_queue(cfg))
        elif parsed.path == "/api/land":
            self._json(200, read_land_view(cfg))
        elif parsed.path == "/api/forts":
            self._json(200, read_forts_view(cfg))
        elif parsed.path == "/api/lobby":
            self._json(200, {**read_lobby(cfg),
                             "agent_running": slot.running})
        elif parsed.path == "/api/dig":
            self._json(200, read_dig(cfg))
        elif parsed.path == "/api/free-rewards":
            self._json(200, read_free_rewards(cfg))
        elif parsed.path == "/api/leveling":
            self._json(200, read_leveling(cfg))
        elif parsed.path == "/api/intel":
            self._json(200, read_intel(cfg))
        elif parsed.path == "/api/errors":
            self._json(200, read_errors(cfg))
        elif parsed.path == "/api/failures":
            self._json(200, read_failures(cfg))
        elif parsed.path == "/api/lessons":
            self._json(200, read_lessons(cfg))
        elif parsed.path == "/api/health":
            self._json(200, read_health(cfg))
        elif parsed.path == "/api/alerts":
            self._json(200, read_alerts(cfg))
        elif parsed.path == "/api/forge":
            self._json(200, read_forge_view(cfg))
        elif parsed.path == "/api/smelt":
            self._json(200, read_smelt_view(cfg))
        elif parsed.path == "/api/agent/status":
            self._json(200, slot.supervisor.status())
        elif parsed.path == "/api/setup":
            from nta_agent.setup import steps
            self._json(200, steps.status())
        elif parsed.path == "/api/settings":
            self._json(200, read_settings())
        elif parsed.path == "/api/settings/models":
            self._json(200, list_openai_models())
        elif parsed.path == "/api/app":
            self._json(200, read_app_info())
        elif parsed.path == "/api/update/check":
            from nta_agent import updater
            force = parse_qs(parsed.query).get("force", ["0"])[0] == "1"
            self._json(200, updater.cached_check(force=force))
        elif parsed.path.startswith("/static/"):
            code, ctype, body = serve_static(parsed.path[len("/static/"):])
            self._send(code, body, ctype)
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        slot = self._slot(parsed)
        if slot is None:
            return
        cfg = slot.cfg
        if parsed.path.startswith("/api/accounts/"):
            body = self._body()
            if body is None:
                return
            r = accounts_order(self.server.hub, slot, parsed.path[len("/api/accounts/"):], body)
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path.startswith("/api/agent/"):
            try:  # drain any request body FIRST — replying before reading it lets the
                length = int(self.headers.get("Content-Length", "0"))  # client socket
                if length:                                             # reset (Windows
                    self.rfile.read(length)                           # ConnectionAborted)
            except (ValueError, TypeError):
                pass
            action = parsed.path[len("/api/agent/"):]
            sup = slot.supervisor
            fn = {"start": sup.start, "stop": sup.stop,
                  "pause": sup.pause, "resume": sup.resume,
                  "clear-ban": getattr(sup, "clear_ban", None)}.get(action)
            if fn is None:
                self._json(404, {"ok": False, "error": "unknown agent action"})
                return
            self._json(200, fn())
            return
        if parsed.path == "/api/lobby/apply":
            body = self._body()
            if body is None:
                return
            r = lobby_command(cfg, body)
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path == "/api/gameupdate/apply":
            if self._body() is None:   # read the request first: answering with it unread resets the connection on Windows
                return
            if self.server.hub.any_running():
                # would swap config tables / schema / engine under a running agent
                self._json(409, {"ok": False, "error": "Dừng agent của mọi tài khoản trước khi cập nhật dữ liệu game."})
                return
            self._json(200, {"ok": bool(self.server.game_update.apply())})
            return
        if parsed.path in ("/api/setup/run", "/api/setup/override"):
            body = self._body()
            if body is None:
                return
            from nta_agent.setup import steps
            name = str(body.get("step", ""))
            if name not in steps.STEPS:
                self._json(400, {"ok": False, "error": "bước không hợp lệ"})
                return
            if parsed.path.endswith("override"):
                if name not in steps.OVERRIDABLE:
                    self._json(400, {"ok": False, "error": "bước này không bỏ qua được"})
                    return
                self._json(200, steps.override(name))
                return
            if name in steps.NEEDS_STOPPED and self.server.hub.any_running():
                # would swap config tables / the token file under a running agent
                self._json(409, {"ok": False, "error": "Dừng agent trước khi chạy bước này."})
                return
            self._json(200, steps.run_step(name))
            return
        if parsed.path == "/api/settings":
            body = self._body()
            if body is None:
                return
            r = update_settings(body)
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path in ("/api/update/apply", "/api/update/rollback"):
            if self._body() is None:
                return
            from nta_agent import paths, updater
            if not paths.is_packaged():
                self._json(400, {"ok": False, "error": "chỉ dùng được ở bản đóng gói"})
                return
            info = updater.cached_check()
            if parsed.path.endswith("apply") and not info.get("update"):
                self._json(400, {"ok": False, "error": "không có bản cập nhật"})
                return
            self.server.hub.stop_all()
            port = self.server.server_address[1]
            try:
                if parsed.path.endswith("apply"):
                    updater.spawn(port, assets=info["update"]["assets"])
                else:
                    updater.spawn(port, rollback_=True)
            except OSError as e:
                self._json(500, {"ok": False, "error": f"không chạy được updater: {e}"})
                return
            self._json(200, {"ok": True, "restarting": True})
            import os
            import threading
            threading.Timer(0.5, lambda: os._exit(0)).start()  # updater waits for our exit
            return
        if parsed.path in ("/api/app/quit", "/api/app/restart"):
            # issue #81: the dashboard ran in the background with no way to close or
            # restart it (env changes need a restart). Stop the agent, then exit.
            import os
            import threading
            self.server.hub.stop_all()
            if parsed.path.endswith("restart"):
                from nta_agent import app as _app
                try:
                    _app.relaunch(self.server.server_address[1])
                except OSError as e:
                    self._json(500, {"ok": False, "error": f"không khởi động lại được: {e}"})
                    return
            self._json(200, {"ok": True})
            threading.Timer(0.5, lambda: os._exit(0)).start()
            return
        if parsed.path == "/api/settings/test-key":
            if self._body() is None:
                return
            self._json(200, test_openai_key())
            return
        if parsed.path in ("/api/lessons/retire", "/api/lessons/pin"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                lid = str(body["id"])
            except (ValueError, TypeError, KeyError):
                self._json(400, {"ok": False, "error": "need id"})
                return
            from nta_agent.brain.lessons import LessonStore
            store = LessonStore(cfg.lessons_path)
            if parsed.path.endswith("retire"):
                store.retire(lid)
            else:
                store.pin(lid)
            self._json(200, read_lessons(cfg))
            return
        if parsed.path in ("/api/smelt/preview", "/api/smelt/command"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, TypeError):
                self._json(400, {"ok": False, "error": "bad json"})
                return
            body = body if isinstance(body, dict) else {}
            r = (smelt_preview_for(cfg, body) if parsed.path.endswith("preview")
                 else queue_smelt(cfg, body))
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path == "/api/forge/target":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, TypeError):
                self._json(400, {"ok": False, "error": "bad json"})
                return
            r = set_forge_target(cfg, body if isinstance(body, dict) else {})
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path == "/api/leveling/confirm":
            try:  # drain an optional body
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
            except (ValueError, TypeError):
                pass
            r = confirm_leveling(cfg)
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path.startswith("/api/dig/"):
            # pick a target / confirm the previewed path / cancel — the agent's
            # DigService does the work (a preview never sends a game command)
            op = parsed.path[len("/api/dig/"):]
            body = {}
            if op in ("request", "evaluate", "set_forts"):
                body = self._body()
                if body is None:
                    return
            else:
                try:  # drain an optional body (see /api/agent/)
                    length = int(self.headers.get("Content-Length", "0"))
                    if length:
                        self.rfile.read(length)
                except (ValueError, TypeError):
                    pass
            r = dig_command(cfg, op, body)
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path.startswith(("/api/mail/", "/api/market/")):
            body = self._body()
            if body is None:
                return
            running = slot.supervisor.status().get("engine") in ("RUNNING", "PAUSED")
            what, action = parsed.path[5:].split("/", 1)
            try:
                r = errand_order(cfg, what, action, body, running)
            except (ValueError, TypeError, KeyError):
                r = {"ok": False, "error": "yêu cầu không hợp lệ"}
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path in ("/api/talk/read", "/api/talk/send", "/api/talk/add", "/api/talk/alliance"):
            body = self._body()
            if body is None:
                return
            running = slot.supervisor.status().get("engine") in ("RUNNING", "PAUSED")
            try:
                r = talk_order(cfg, parsed.path.rsplit("/", 1)[1], body, running)
            except (ValueError, TypeError, KeyError):
                r = {"ok": False, "error": "yêu cầu không hợp lệ"}
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path in ("/api/heroes/worship", "/api/heroes/avatar"):
            body = self._body()
            if body is None:
                return
            try:
                r = order_hero(cfg, parsed.path.rsplit("/", 1)[1], body)
            except (ValueError, TypeError, KeyError):
                r = {"ok": False, "error": "yêu cầu không hợp lệ"}
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path in ("/api/city/build", "/api/city/cancel", "/api/build/cancel",
                           "/api/build/release"):
            body = self._body()
            if body is None:
                return
            try:
                if parsed.path == "/api/city/build":
                    r = order_city(cfg, int(body["index"]))
                elif parsed.path == "/api/city/cancel":
                    r = cancel_city(cfg, int(body["index"]))
                elif parsed.path == "/api/build/cancel":
                    r = cancel_build(cfg, str(body["uid"]), int(body["lv"]))
                else:
                    city_queue.release(cfg.held_builds_path, int(body["id"]))
                    r = {"ok": True}
            except (ValueError, TypeError, KeyError):
                r = {"ok": False, "error": "yêu cầu không hợp lệ"}
            self._json(200 if r["ok"] else 400, r)
            return
        if parsed.path == "/api/forts/build":
            # User picked an owned cell a fort may stand on -> enqueue it (validated
            # against the precomputed zone + cap). The FortBuild rule builds it when
            # resources allow, holding normal construction until then.
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                idx = int(body["index"])
            except (ValueError, TypeError, KeyError):
                self._json(400, {"ok": False, "error": "need index"})
                return
            fv = read_forts_view(cfg)
            mw = int(read_territory_view(cfg).get("map_width") or 600)
            zone = {int(y) * mw + int(x) for x, y in (fv.get("fort_zone") or [])}
            cap = int(fv.get("fort_cap") or 0)
            if cap and int(fv.get("fort_count") or 0) >= cap:
                self._json(400, {"ok": False, "error": "đã đủ số Cứ Điểm (đạt giới hạn)"})
                return
            if idx not in zone:
                self._json(400, {"ok": False,
                                 "error": "không xây được ở ô này: phải là đất của bạn và chưa có công trình"})
                return
            from nta_agent.runtime import fort_queue
            fort_queue.add(cfg.pending_forts_path, idx)   # persistent queue, retried
            self._json(200, {"ok": True, "index": idx, "xy": [idx % mw, idx // mw],
                             "queued": True})
            return
        if parsed.path == "/api/chat":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, TypeError):
                self._json(400, {"ok": False, "error": "bad json"})
                return
            msg = str(body.get("message", "")).strip()
            if not msg:
                self._json(400, {"ok": False, "error": "empty message"})
                return
            hist = slot.chat_history
            out = handle_chat(cfg, msg, history=hist)
            # Keep BOTH sides: user-only history showed the LLM the same request again,
            # unanswered — live 2026-09-25 it then asked back or mapped IMP to the
            # wrong pawn type 5/5 times.
            slot.chat_history = (hist + [{"role": "user", "content": msg},
                                         {"role": "assistant",
                                          "content": chat_reply_summary(out)}])[-8:]
            self._json(200 if out.get("ok") else 503, out)
            return
        if parsed.path == "/api/chat/confirm":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                renames = body.get("renames") or []
                strike = body.get("strike_target") or []
                dismissals = body.get("dismissals") or []
                pawn_moves = body.get("pawn_moves") or []
            except (ValueError, TypeError, AttributeError):
                self._json(400, {"ok": False, "error": "bad json"})
                return
            if pawn_moves:
                self._json(200, confirm_pawn_moves(cfg, pawn_moves))
                return
            if dismissals:
                self._json(200, confirm_dismissals(cfg, dismissals))
                return
            if strike:
                self._json(200, confirm_strike(cfg, strike))
                return
            self._json(200, confirm_renames(cfg, renames))
            return
        if parsed.path == "/api/profile":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, TypeError):
                self._json(400, {"ok": False, "error": "bad json"})
                return

            def _ints(v):
                out = []
                for x in v if isinstance(v, list) else []:
                    try:
                        out.append(int(x))
                    except (TypeError, ValueError):
                        pass
                return out

            # Build the edit from what the panel actually sent. The BuildOrderPanel
            # posts {order, skip} at top level; other panels post a nested section
            # ({leveling:{...}}, {logistics:{...}}, ...). Previously this hardcoded
            # edits={build:{order,skip}} for EVERY post — so a leveling/logistics
            # save was dropped AND it wiped build.order/skip to empty.
            edits: dict = {}
            if "order" in body or "skip" in body:
                edits["build"] = {"order": _ints(body.get("order", [])),
                                  "skip": _ints(body.get("skip", []))}
            for key in ("build", "leveling", "logistics", "occupy", "army",
                        "revive", "forge", "notes"):
                if key in body:
                    edits[key] = body[key]
            self._json(200, handle_profile_edit(cfg, edits))
            return
        if parsed.path != "/api/command":
            self._json(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self._json(400, {"ok": False, "error": "bad json"})
            return
        action = body.get("action")
        if action == "equip":
            if (not body.get("pawn_id") and body.get("pawn_id") != 0) or not body.get("equip_uid"):
                self._json(400, {"ok": False, "error": "equip needs pawn_id + equip_uid"})
                return
            cmd = {"action": "equip", "pawn_id": int(body["pawn_id"]),
                   "equip_uid": str(body["equip_uid"]),
                   "skin_id": int(body.get("skin_id", 0) or 0),
                   "attack_speed": int(body.get("attack_speed", 0) or 0)}
            cid = append_command(cfg.commands_path, cmd)
            self._json(200, {"ok": True, "id": cid})
            return
        track = body.get("track")
        if action not in ("select", "reroll") or track not in _VALID_TRACK:
            self._json(400, {"ok": False, "error": "bad action/track"})
            return
        if action == "select" and "ceri_id" not in body:
            self._json(400, {"ok": False, "error": "select needs ceri_id"})
            return
        cmd = {"action": action, "track": track, "lv": int(body.get("lv", 0) or 0)}
        if action == "select":
            cmd["ceri_id"] = int(body["ceri_id"])
        cid = append_command(cfg.commands_path, cmd)
        self._json(200, {"ok": True, "id": cid})


def serve(cfg: RuntimeConfig, port: int, *, host: str = "127.0.0.1") -> DashboardServer:
    return DashboardServer((host, port), Handler, cfg)
