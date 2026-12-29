"""Every function of the dashboard stays reachable: the pages are mounted, call the right
endpoints and ask before anything that cannot be undone."""
import re
from pathlib import Path

import pytest

STATIC = Path("nta_agent/dashboard/static")
PAGES = {"OverviewPage": "Tổng quan", "ArmyPage": "Quân đội", "TerritoryPanel": "Lãnh thổ",
         "BuildOrderPanel": "Xây dựng", "ForgePanel": "Trang bị", "HeroPanel": "Tướng", "TalkPanel": "Trò chuyện",
         "MailPanel": "Hộp thư", "MarketPanel": "Chợ", "BrainChatPanel": "Ra lệnh",
         "IntelPanel": "Cố vấn", "EventsPanel": "Nhật ký", "SettingsPanel": "Cài đặt"}


def _s(rel):
    return (STATIC / rel).read_text(encoding="utf-8")


def _c(name):
    return _s(f"components/{name}.js")


def _has(src, *parts):
    missing = [p for p in parts if p not in src]
    assert not missing, missing


def test_every_page_is_mounted_and_has_a_tab():
    app = _c("App")
    for comp, label in PAGES.items():
        _has(app, f"<{comp}", f'label:"{label}"')
    for comp in ("AppHeader", "Banners", "CityPanel", "SmeltPanel", "EquipmentPanel", "SetupPanel"):
        assert f"<{comp}" in app, comp
    assert "<DecisionsPanel/>" in _c("OverviewPage")
    # the map keeps its view (and a drawing), the chat keeps its conversation, across tab switches
    _has(app, """v-show="activeTab==='territory'\"""", """v-show="activeTab==='chat'\"""", "nta.tab")
    _has(app, 'intel:"advice"', 'setup:"settings"')      # tab ids remembered by the old layout


def test_every_component_file_is_used():
    used = "".join(p.read_text(encoding="utf-8") for p in (STATIC / "components").glob("*.js"))
    for p in (STATIC / "components").glob("*.js"):
        assert p.name == "App.js" or f'"./{p.name}"' in used, p.name


@pytest.mark.parametrize("path", sorted((STATIC / "components").glob("*.js")), ids=lambda p: p.stem)
def test_imports_resolve_to_real_exports(path):
    for names, rel in re.findall(r'import \{([^}]+)\} from "([^"]+)"', path.read_text(encoding="utf-8")):
        target = (path.parent / rel).read_text(encoding="utf-8")
        for n in (x.strip() for x in names.split(",")):
            assert re.search(rf"export (async )?(function|const|let|class) {n}\b", target), (n, rel)


def test_shared_data_is_polled_once():
    live = _s("live.js")
    _has(live, "/api/state", "/api/armies", "/api/activity", "/api/forts", "/api/land", "/api/alerts",
         "/api/health", "/api/lobby", "/api/intel", "/api/profile", "/api/agent/status",
         "/api/heroes", "/api/talk", "/api/mail", "/api/market")


def test_header_controls_the_agent_and_the_app():
    h = _c("AppHeader")
    _has(h, "act('start')", "act('pause')", "act('resume')", "act('stop')", '"/api/agent/"',
         "RUNNING", "PAUSED", "STOPPED", "CRASHED")
    _has(h, "/api/app/", "'restart'", "'quit'", "window.confirm")
    _has(h, "prefers-color-scheme", "nta.theme")         # Windows decides until the player picks


def test_banners_cover_every_situation():
    b = _c("Banners")
    _has(b, "Thành chính đã bị chiếm", "Quân địch đang tiến vào", "Địch áp sát thành chính")
    _has(b, "login_block", "500114", "500060", "log_tail", "degraded")
    _has(b, "'banned'", "'maintenance'", "maintenance_over", "server_kicked", "/api/agent/clear-ban")
    _has(b, "/api/lobby/apply", "Đăng ký trận", "/api/update/apply", "/api/update/log", "confirm(")


def test_overview_answers_what_is_going_on():
    o = _c("OverviewPage")
    _has(o, "doing(", "granary_cap", "warehouse_cap", "production", "build_queue", "/api/free-rewards",
         "/api/events", "S.value.tasks", "Cần để ý")


def test_decisions_and_equipment():
    d = _c("DecisionsPanel")
    _has(d, "/api/decisions", "/api/command", "reroll", "canReroll", "REROLL_GOLD=50")
    e = _c("EquipmentPanel")
    _has(e, "/api/equipment", '"equip"', "o.desc", "current_equip_desc", "o.exclusive", "o.lines",
         "l.locked", "l.smelted")


def test_army_page_keeps_group_order_leveling_and_border():
    a = _c("ArmyPage")
    _has(a, "Thứ tự vào trận", "draggable", "onDrop", "move(", "{group:group.value}", "r.applied.army.group")
    _has(a, "target_lv", "max_leveling", 'value="direct"', 'value="buffer"', "/api/leveling/confirm",
         "books_needed", "dismiss", "Xác nhận đề xuất")
    _has(a, "defend_border:on")
    # editing before the saved choices are in would overwrite them with an empty group
    boxes = re.findall(r"<input[^>]*>", a)
    for b in boxes:
        assert "!ready" in b or "defend" in b, b


def test_map_keeps_its_marks_and_layers():
    m, t, lg = _s("map.js"), _c("TerritoryPanel"), _c("MapLegend")
    _has(m, "getContext", "setLineDash", "[1, 2, 5, 10, 20, 25, 50, 100]", "Math.min(60", "getBoundingClientRect")
    _has(m, "allyCities", "enemyCities", "wall(")         # only cities and forts are outlined
    _has(m, "marches(", "rally", "names(")
    _has(t, "owned_cells", "enemy_cells", "ally_cells", "frontier", "fort_zone", "own_buildings", "Xưởng Cưa")
    _has(t, " đang xây", " chờ xây", "/api/city/build", "/api/city/cancel", "Về thành chính", "site:true")
    _has(m, "d.sites", "on.rich")
    _has(t, "fort_rich", "mở hướng", "Nên xây tiếp ở đâu", "goSite(")
    _has(t, "/api/forts/build", "Xây Cứ Điểm ở đây", "whyCell(", "surplus_s")
    _has(lg, "6 ô", "đồng minh")


def test_marches_do_not_share_a_colour_with_the_territory_outline():
    m = _s("map.js")
    march = re.search(r'const MARCH = "(#\w+)"', m).group(1)
    assert m.count(march) == 1 or march == "#ffffff"
    assert march not in ("#39d0d8", "#58a6ff") and "strokeStyle = MARCH" in m
    legend = _c("MapLegend")
    assert march in legend[legend.index("Hành quân và ô giàu"):]


def test_map_dig_controls():
    t = _c("TerritoryPanel")
    for op in ('"request"', '"evaluate"', '"confirm_path"', '"set_forts"', '"cancel_draft"', '"confirm"',
               '"cancel"', '"replan"', '"dismiss"'):
        assert op in t, op
    _has(t, "Gợi ý đường tới đây", "Vẽ đường dig", "Đánh giá đường", "Xác nhận kế hoạch dig",
         "nta.digBuffer", "nta.digMarks", "dig.draft.group", "thứ tự vào trận")


def test_dig_suggestion_card_has_a_confirm_button():
    # the suggestion card once lost its confirm button (2026-10-03): it could never be started
    t = _c("TerritoryPanel")
    card = t[t.index("<h2>Dig tới"):]
    btn = card[:card.index("Hủy mục tiêu")]
    assert "Xác nhận dig" in btn and '@click="digConfirm"' in btn
    assert "dig.state==='preview'" in btn.split("Xác nhận dig")[0].rsplit("<button", 1)[1]


def test_build_page():
    _has(_c("BuildOrderPanel"), "/api/profile", "draggable", "Lưu thứ tự xây", "bỏ qua")
    _has(_c("CityPanel"), "Hàng đợi", "/api/build/rejections", "Công trình đã có")


def test_forge_budgets_and_wished_lines():
    f = _c("ForgePanel")
    _has(f, "/api/forge", "/api/forge/target", "mins", "possible", ".odds", "fixator_budget", "budget")
    _has(f, "lock_effect", "smelted", "pool_known", "blocked", "pawn_name", "yield_builds",
         "tạm dừng xây dựng", "recast_held")
    _has(f, "nta.forge.filter", "Chuyên dụng", "Đã đạt", "Tìm tên", "Thêm hiệu ứng mong muốn", "dropWish")


def test_smelt_is_confirmed_by_the_player():
    s = _c("SmeltPanel")
    _has(s, "/api/smelt", "/api/smelt/preview", "/api/smelt/command", "restore_smelt",
         "Xác nhận dung luyện", "window.confirm", "fixator_per_recast", "fixator_cost")


def test_chat_confirms_every_change():
    c = _c("BrainChatPanel")
    _has(c, "/api/chat", "/api/chat/confirm", "/api/chat/notices", "setInterval", "onUnmounted", "Gửi lệnh")
    _has(c, "strike_target:strike.value.targets", "confirmStrike", "confirmMoves", "dismissals",
         "Xác nhận giải tán", "window.confirm", "applied_text")
    assert "không hoàn tác" in c.lower() and "JSON.stringify(o.applied)" not in c


def test_advice_page():
    i = _c("IntelPanel")
    _has(i, "/api/failures", "/api/lessons", "'pin'", "'retire'", "r.value.spares", "Đội lẻ",
         "brain_advice", "forecasts_hours", "useHidden")


def test_log_page_can_show_the_ticks():
    _has(_c("EventsPanel"), "/api/events", "skip=tick", "LOG_KINDS")


def test_settings_and_setup():
    s = _c("SettingsPanel")
    _has(s, "/api/settings", "/api/settings/test-key", "/api/settings/models", "/api/gameupdate",
         "applyGu", "checkGu", "không cần bật giả lập", "/api/update/rollback")
    for key in ("openai_api_key", "openai_model", "brain_max_calls", "keep_awake", "auto_emulator",
                "xxtea_key", "update_token", "adb_path", "adb_serial", "game_version"):
        assert f'"{key}"' in s, key
    _has(_c("SetupPanel"), "/api/setup/run", "/api/setup/override", "runAll")
