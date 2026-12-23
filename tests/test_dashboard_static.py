from nta_agent.dashboard.server import serve_static


def test_serve_static_returns_js_and_type():
    code, ctype, body = serve_static("vendor/vue.global.prod.js")
    assert code == 200
    assert ctype.startswith("text/javascript")
    assert b"Vue" in body


def test_serve_static_blocks_traversal():
    for p in ("../server.py", "..%2fserver.py", "vendor/../../server.py", "/etc/passwd"):
        code, _ctype, _body = serve_static(p)
        assert code == 404


def test_serve_static_rejects_unknown_extension():
    code, _ctype, _body = serve_static("../server.py")  # .py not whitelisted anyway
    assert code == 404


def test_serve_static_missing_file_404():
    code, _ctype, _body = serve_static("nope-not-here.js")
    assert code == 404


def test_a_burst_of_module_requests_is_not_refused():
    # the page asks for ~25 files at once; the default queue of 5 lost some and left it blank
    from nta_agent.dashboard.server import DashboardServer
    assert DashboardServer.request_queue_size >= 64


def test_the_fonts_are_served_from_here_with_their_licences():
    import re

    from nta_agent.dashboard.server import _STATIC_DIR, serve_static
    css = (_STATIC_DIR / "fonts.css").read_text(encoding="utf-8")
    files = re.findall(r"url\(([^)]+)\)", css)
    assert files and "http" not in css
    for f in files:
        code, ctype, body = serve_static(f)
        assert (code, ctype, body[:4]) == (200, "font/woff2", b"wOF2"), f
    assert "family:'Be Vietnam Pro'" in css and "family:'Bricolage Grotesque'" in css
    assert len(list((_STATIC_DIR / "fonts").glob("OFL-*.txt"))) == 2
