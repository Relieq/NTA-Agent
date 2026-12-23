from pathlib import Path

from nta_agent.dashboard.page import INDEX_HTML

STATIC = Path("nta_agent/dashboard/static")


def _read(rel):
    return (STATIC / rel).read_text(encoding="utf-8")


def test_shell_mounts_vue_app():
    assert 'id="app"' in INDEX_HTML
    assert "/static/vendor/vue.global.prod.js" in INDEX_HTML
    assert "/static/app.css" in INDEX_HTML
    assert 'type="module"' in INDEX_HTML and "/static/app.js" in INDEX_HTML


def test_app_module_imports_components():
    app = _read("app.js")
    assert "./components/App.js" in app
    assert "createApp" in app


def test_design_system_defines_tokens():
    css = _read("app.css")
    for tok in ("--bg", "--panel", "--border", "--accent", "--muted"):
        assert tok in css


def test_theme_is_set_before_the_first_paint():
    head = INDEX_HTML[:INDEX_HTML.index("app.css")]
    assert "nta.theme" in head and "prefers-color-scheme: dark" in head
    assert ":root.dark" in _read("app.css")


def test_every_css_variable_used_is_defined():
    import re
    css = _read("app.css")
    src = css + "".join(p.read_text(encoding="utf-8") for p in (STATIC / "components").glob("*.js"))
    assert set(re.findall(r"var\((--[\w-]+)", src)) <= set(re.findall(r"(--[\w-]+):", css))
