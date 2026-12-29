"""Light and dark: every colour has a name, defined for both."""

import re
from pathlib import Path

import shelfmark.web

TEMPLATES = Path(shelfmark.web.__file__).parent / "templates"


def test_every_colour_has_a_light_and_a_dark_value():
    css = re.search(r"<style>(.*?)</style>", (TEMPLATES / "base.html").read_text("utf-8"), re.S).group(1)
    light, dark = (set(re.findall(r"(--[\w-]+):", re.search(selector + r" \{(.*?)\}", css, re.S).group(1)))
                   for selector in (r":root", r":root\[data-theme=dark\]"))
    assert light == dark and set(re.findall(r"var\((--[\w-]+)\)", css)) <= light


def test_no_page_has_colours_of_its_own():
    """Apart from white text on buttons, the QR code's white, shadows, and the photo viewer."""
    for file in TEMPLATES.glob("*.html"):
        for line in re.sub(r":root.*?\}", "", file.read_text("utf-8"), flags=re.S).splitlines():
            if re.search(r"(?:color|background|border[\w-]*)\s*:[^;]*(?:#[0-9a-f]{3,6}\b|rgba?\()", line, re.I):
                assert re.search(r"[; ]color: #fff|\.viewer|\.qr|::backdrop", line), (file.name, line)
