"""The only module that talks to OpenAI. Injectable ``chat`` for tests."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from nta_agent import settings


class BrainUnavailable(Exception):
    """No API key / provider unreachable — the brain is skipped this tick."""


_SYSTEM = (
    "You tune a strategy game agent by editing its tactics PROFILE. You never "
    "control the game directly. Return ONLY a JSON object with the profile fields "
    "to change and a short 'rationale'. Schema:\n"
    '{"occupy":{"max_loss":0-100,"max_march_ms":int>=0,'
    '"expansion":"none|spiral|octopus|hybrid",'
    '"policy":{"order":"auto|tank_first|dps_first"},'
    '"loot":{"enabled":bool,"min_reward_per_chest":number>=0}},'
    '"revive":{"enabled":bool},'
    '"logistics":{"enabled":bool,"target":1-9,"redeploy":{armyUid:cellIndex}},'
    '"lessons":[{"trigger":{"kind":"battle_loss|res_depletion|stuck_goal",'
    '"match":{"monster_id":int?,"resource":str?,"goal":str?}},"diagnosis":"...",'
    '"resolution":{"lever_edits":{...}}|{"advice":"..."},"evidence":["<event id>"]}],'
    '"advice":[{"text":"...","why":"..."}]}\n'
    "Only include fields you want to change. max_loss is the max acceptable "
    "predicted troop-loss % for occupying a cell (0 = never lose troops).\n"
    "advice is human-facing recommendations the PLAYER acts on (you do not): "
    "which pending unlock/policy option to pick (see digest.decisions — reserved "
    "for the human), whether to upgrade storage/tech, attack/defend calls, etc. "
    "Keep each short with a concrete reason; omit advice when nothing is worth "
    "raising.\n"
    "occupy.expansion picks the territory-growth pattern: 'spiral' = each new cell "
    "touches one owned cell (single-file, low exposure, easy to defend — use when "
    "the enemy is near); 'octopus' = grab easy cells / reach toward resource-rich "
    "land fast; 'hybrid' = mix; 'none' = plain loot-first. Use territory.enemy_cells "
    "/ territory.nearest_enemy_dist to decide (near enemy -> spiral, safe -> octopus). "
    "The pattern is the PLAYER's choice: your occupy.expansion is NOT applied, it is "
    "shown to the player as a recommendation with your rationale — so set it only "
    "when a change is really worth it, and say why in 'rationale'.\n"
    "army.* (group/roles/composition/strike_target) is the HUMAN's — do not edit it here. "
    "If digest shows the strike-group goal is blocked (a pawn type isn't unlocked, or it "
    "exceeds the army cap), relay that to the player via advice.\n"
    "occupy.policy.order sets which army leads a multi-army attack (it fights the "
    "opening exchange ALONE at frame 0 before the others reinforce): 'tank_first' "
    "leads with melee/tank armies so they absorb the first hits (protect squishy "
    "archers); 'dps_first' leads with archers for max early damage (the 1-tile "
    "tactic); 'auto' lets the planner pick the lowest-predicted-loss ordering. "
    "Prefer tank_first when the target out-levels you or losses appear; the "
    "max_loss cap still gates every attack.\n"
    "digest.failures are REAL outcomes the hands recorded (not guesses): "
    "'battle_loss' (we lost troops — see self_dead, enemy_ids, aoe, and "
    "counterfactual.best_order = the army order the engine says would have lost "
    "the fewest), 'res_depletion' (a rule kept hitting insufficient-resources), "
    "'stuck_goal' (a goal can't progress). Learn from them: if a battle_loss has "
    "counterfactual.best_order, set occupy.policy.order to it. digest.res_pressure "
    "is {resource: count} of recent shortage back-offs — when high, don't push "
    "recruit/build harder; advise the player (e.g. build storage, sell surplus).\n"
    "lessons: distil a durable lesson from a failure so you don't repeat it. Each "
    "lesson MUST cite evidence = one or more event ids taken from digest.failures "
    "(a lesson with no real evidence is discarded). trigger.match keys allowed: "
    "monster_id, resource, goal. resolution is EITHER lever_edits (a safe profile "
    "change the hands auto-apply, same fields you may edit above — NOT max_loss/"
    "build/army.group) OR advice (a human-owned or judgement fix). digest.lessons "
    "shows what you already learned — reuse them, don't duplicate.\n"
    "revive.enabled: auto-reviving dead pawns is the player's choice — you may switch it ON "
    "but never OFF (see digest.injured for the dead-pawn count).\n"
    "army.presets is a map of named formations you can create/recall; set "
    "army.active to a preset name to make it the active formation. notes is a "
    "list of durable free-form strategy reminders you should keep and consider.\n"
    "build.order/build.skip is the HUMAN's build plan (shown in the digest for "
    "context) — do NOT edit it; if you think a building should be raised or skipped, "
    "say so in advice instead.\n"
    "logistics.enabled turns on auto-filling under-strength armies (consolidate "
    "pawns in the field, march short armies home to recruit). digest.ready_to_redeploy "
    "lists armies now full+idle at the city awaiting orders. Regroup logic: if farming "
    "continues, RALLY a ready army to the farm group — set logistics.redeploy[armyUid]="
    "index of a digest.rally_points entry that has free_slots>0 (that is where army.group "
    "sits); if it should join the farm roster too, also add its uid to army.group. If the "
    "enemy is near (territory.enemy_cells / nearest_enemy_dist) keep it home to defend — "
    "just leave it out of redeploy. The redeploy index MUST differ from the army's own "
    "index (digest.armies[].index) and from main_city_index, and MUST have free_slots>0 "
    "(<=5 armies/cell). If there is no rally_point with room, keep the army home."
)


_CHAT_TOOLS = (
    "You are now answering the PLAYER's direct chat request (human-in-the-loop), so "
    "besides profile edits you MAY perform actions on their behalf, in the SAME JSON:\n"
    "PAWN TYPES: GAME STATE.unlocked_pawns lists the pawn types the player has RIGHT NOW "
    "({id, name}); unlocks reset when the main city is re-created, so never assume an id "
    "from memory. Map the player's words to those names ('khiên lớn' = Lính Khiên Lớn, "
    "'đao khiên' = Lính Đao Khiên, ...) or to an entry's `aliases` (the player's "
    "nicknames, e.g. 'IMP'). If the word matches no unlocked type, say so in `question` "
    "instead of guessing.\n"
    "- strike group, as NESTED JSON {\"army\":{\"strike_target\":[{\"pawn_id\":<id from "
    "unlocked_pawns>,\"armies\":n,\"size\":9,\"names\":[\"...\"]}]}} — use it when the "
    "player asks to BUILD/CREATE a group of armies "
    "(e.g. '1 đội khiên lớn và 4 đội IMP'). 'armies' armies each of 'size' pawns of that ONE "
    "type ('armies' = the number written before \"đội\" for THAT type: '1 đội đao khiên và 4 đội IMP' = "
    "[{đao khiên, armies 1}, {IMP, armies 4}] in that order); size = 9 (a full army) unless the player states a soldier count. The hands "
    "rally, pull matching pawns, recruit the deficit and dismiss low-level leftovers, then "
    "clear the goal (ONE-SHOT). If the player names the new armies ('đặt tên Đội 1 đến Đội "
    "5'), put those names IN ORDER in each entry's `names` (entry order = the player's "
    "order) — they are applied once the group is assembled; do NOT use army_renames for "
    "armies that don't exist yet. Set [] to cancel the goal. The group is shown to the "
    "player for CONFIRMATION before anything happens. For a BUILD request (strike group) "
    "do NOT ask which existing armies to use — the hands pick and rearrange them; just "
    "propose the group. (This is ONLY for building groups: for RENAMES below, keep "
    "asking whenever the target army is unclear.) Earlier chat turns (if any) show what "
    "you already answered.\n"
    "- army_renames: [{\"uid\":\"<army uid>\",\"name\":\"<new name>\",\"pawn\":<pawn id>}] "
    "— only to rename EXISTING armies. YOU pick which army each new name goes to by "
    "matching the player's description to each army's `troops` field in GAME STATE (a "
    "readable list of its pawn types), NOT by the army's current name or list position. "
    "Set `pawn` to the NUMERIC id (from unlocked_pawns) of the type you matched — verified "
    "against the army's real composition; a mismatch is dropped. Use the EXACT names the player gives (e.g. \"Đội 1\"..\"Đội "
    "5\") — never invent your own. Name <= 12 chars, no newline.\n"
    "- army_dismissals: [{\"uid\":\"<army uid>\",\"scope\":\"army\"}] to dismiss a WHOLE "
    "army, or [{\"uid\":\"<army uid>\",\"scope\":\"pawns\",\"pawn_id\":<pawn id or omit>,"
    "\"count\":n}] to dismiss n soldiers of one army (the LOWEST-level ones, of pawn_id if "
    "given — you do NOT pick the soldiers). Use it ONLY when the player EXPLICITLY asks to "
    "dismiss/release armies or soldiers ('giải tán', 'cho nghỉ', 'bỏ'). It is IRREVERSIBLE: "
    "it is always shown to the player for CONFIRMATION first. Pick the army from GAME STATE "
    "by its `troops` like renames do, and ASK via `question` if it is unclear which army "
    "they mean — never guess. Never dismiss because of your own strategy; only on request.\n"
    "- pawn_moves: a LIST under the key \"pawn_moves\" (never a bare op at the top level), e.g. "
    "{\"pawn_moves\":[{\"op\":\"swap\",\"army_a\":\"<uid>\",\"pawn_a\":3305,\"army_b\":\"<uid>\","
    "\"pawn_b\":3201,\"count\":1,\"pos_b\":\"last\"}]}. Use it to rearrange soldiers on the "
    "player's EXPLICIT request ('đổi', 'tráo', 'chuyển lính', 'đưa lên trước'). The two sides of a "
    "swap are two DIFFERENT armies. Entries: {\"op\":\"swap\",\"army_a\":uid,\"pawn_a\":<pawn id>,"
    "\"army_b\":uid,\"pawn_b\":<pawn id>,\"count\":n,\"pos_a\":\"last\"|\"first\" (optional),"
    "\"pos_b\":... (optional)} swaps n soldiers of type pawn_a from army_a with n of type pawn_b "
    "from army_b — add pos_a / pos_b ONLY on the side the player described, when they say the soldier at the END ('cuối đội' = "
    "\"last\") or START ('đầu đội' = \"first\") of that army, otherwise the lowest-level ones are "
    "taken; {\"op\":\"move\",\"army_from\":uid,\"army_to\":uid or \"new\",\"pawn_id\":<pawn id>,"
    "\"count\":n,\"pos\":\"last\"|\"first\" (optional)} moves n soldiers into another (or a NEW) army; "
    "{\"op\":\"reorder\",\"army\":uid,\"order\":[pawn id,...]} puts those types first inside ONE "
    "army (front line = first slots). You name armies and TYPES only — the hands pick the "
    "soldiers (lowest level, never heroes). If the two armies are in different cells that is FINE — do NOT ask about it: the hands call them to a meeting cell first. It is "
    "shown for CONFIRMATION first; if it would break the active strike goal the player is "
    "told and the goal is cancelled on confirm. Match armies by `troops` like renames and "
    "ASK via `question` when unclear. Never rearrange on your own initiative.\n"
    "- question: when you are NOT sure which army matches, or MORE armies fit a type than "
    "the player asked for (e.g. they want ONE shield team but several armies are made of "
    "/ dominated by that shield type), ASK the player back and rename nothing — list the "
    "candidate armies (current name + troops) so they point to the right one. A 'team of "
    "X' should be a PURE-X army; if only mixed ones exist, ask rather than assume. Prefer "
    "asking over guessing.\n"
    "NOTE: renames, strike groups and dismissals are shown to the player for CONFIRMATION before "
    "anything happens, so propose your best mapping clearly; nothing is applied until "
    "they confirm."
)


def _parse_json(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t[3:]
        if t.lower().startswith("json"):
            t = t[4:]
        t = t.split("```", 1)[0]
    try:
        obj = json.loads(t.strip())
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


def propose(digest: dict, profile, chat=None, instruction=None, history=None) -> dict:
    chat = chat or default_chat()
    user = ("CURRENT PROFILE:\n"
            + json.dumps({"army": profile.army, "occupy": profile.occupy,
                          "notes": profile.notes})
            + "\n\nGAME STATE:\n" + json.dumps(digest))
    messages = [{"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user}]
    # Earlier chat turns go in ONE labelled context block next to the instruction, not
    # as raw turns: plain-text assistant turns between JSON replies made the model echo
    # nothing ({"army": {}}) for a repeated request (live 2026-09-25).
    earlier = [f"- {'Player' if h.get('role') == 'user' else 'You'}: {h['content']}"
               for h in (history or [])
               if isinstance(h, dict) and h.get("role") and h.get("content")]
    if instruction:
        # Chat mode (human-in-the-loop): expose action tools the autonomous loop
        # must NOT have. The brain loop calls propose() WITHOUT an instruction, so
        # it never sees these — actions stay human-initiated.
        messages.append({"role": "system", "content": _CHAT_TOOLS})
        context = ("EARLIER IN THIS CHAT (context only — nothing from it was applied "
                   "unless it says so; act on the INSTRUCTION below):\n"
                   + "\n".join(earlier) + "\n\n") if earlier else ""
        messages.append({"role": "user", "content": context + "INSTRUCTION: " + str(instruction)})
    return _parse_json(chat(messages))


def default_chat():
    # Read per call: a key entered in the dashboard Settings works without a restart.
    key = settings.get("openai_api_key")
    if not key:
        raise BrainUnavailable("OPENAI_API_KEY not set")
    model = settings.get("openai_model", "gpt-4o-mini")

    def post(payload: dict) -> dict:
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(messages):
        payload = {"model": model, "messages": messages, "temperature": 0.2,
                   "response_format": {"type": "json_object"}}
        try:
            data = post(payload)
        except urllib.error.HTTPError as e:
            # Some models (e.g. reasoning ones picked in Settings) only accept the
            # default temperature — retry once without it.
            detail = e.read().decode("utf-8", "ignore") if e.fp else ""
            if e.code != 400 or "temperature" not in detail:
                raise
            payload.pop("temperature")
            data = post(payload)
        return data["choices"][0]["message"]["content"]

    return chat
