import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


def test_frontend_never_uses_innerhtml():
    # Upstream strings (client names, torrent names, alert text) must never be parsed as HTML.
    for js in FRONTEND.rglob("*.js"):
        src = js.read_text()
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert banned not in src, f"{banned} in {js.name}"


def test_no_inline_script_or_style_attributes():
    # CSP is default-src 'self': inline scripts/styles would be blocked in production.
    html = (FRONTEND / "index.html").read_text()
    assert "<script>" not in html and "style=" not in html
    for js in FRONTEND.rglob("*.js"):
        assert 'setAttribute("style"' not in js.read_text()


def test_no_script_tag_without_src():
    html = (FRONTEND / "index.html").read_text()
    for tag in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in tag, f"script tag without src=: {tag}"


def test_no_inline_event_handler_attributes():
    html = (FRONTEND / "index.html").read_text()
    m = re.search(r"\son\w+=", html)
    assert m is None, f"inline event handler attribute found: {m.group(0) if m else ''}"


def test_v2_shell_ids_present():
    html = (FRONTEND / "index.html").read_text()
    for i in ("favicon", "pill", "c-up", "c-deg", "c-down", "utc", "kiosk-ind", "attention", "zones",
              "vitals-rail", "vitals", "sections", "utilities", "events-rail", "events"):
        assert f'id="{i}"' in html, i
    for f in ("area52-warn.svg", "area52-bad.svg"):
        assert (FRONTEND / "icons" / f).is_file()


def test_hidden_attribute_wins_over_display_rules():
    css = (FRONTEND / "app.css").read_text()
    assert "[hidden] { display: none !important; }" in css


def test_phone_header_and_dark_scrollbars():
    css = (FRONTEND / "app.css").read_text()
    assert "color-scheme: dark;" in css
    assert "scrollbar-width: none;" in css
    assert "@media (max-width: 600px) { .clocks { display: none; } }" in css
