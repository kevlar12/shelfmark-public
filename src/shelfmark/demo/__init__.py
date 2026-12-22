"""A demo catalogue, for trying ShelfMark and for the user guide's screenshots.

`shelfmark demo --data-dir <folder>` fills an empty catalogue from books.toml, with no
internet and no lookups. Each book gets a front and back cover drawn by plain code:
rectangles, lines and text, placed by the fixed rules below (Pillow's ImageDraw).
Nothing is photographed and no image model is involved; the same list gives the same
covers every time, on any computer, because the font comes with the demo
(DejaVu Serif, Latin letters only: see FONT-LICENSE.txt).
"""

from __future__ import annotations

import io
import textwrap
import tomllib
from importlib.resources import files

from PIL import Image, ImageDraw, ImageFont

from shelfmark.config import Paths
from shelfmark.core import catalogue
from shelfmark.core.catalogue import BookInput, SetInput, Upload

PUBLISHER = "Demo Press"
COVER = (600, 900)              # pixels, portrait, like a paperback
BOX = (900, 900)                # a box set's front

FONT = files(__package__).joinpath("DejaVuSerif-Latin.ttf")

# Background, band and text colours, used in turn down the list, so neighbours differ.
PALETTE = [
    ("#1f3a5f", "#d9a441", "#f4efe6"),    # navy, ochre, cream
    ("#6b2737", "#e8c39e", "#f7f1ea"),    # wine, sand
    ("#2f4f3a", "#c9b458", "#f2efe4"),    # forest, mustard
    ("#3d3a4b", "#b5838d", "#f5eff0"),    # slate, rose
    ("#7a4b2a", "#e3d5b8", "#fbf7ef"),    # walnut, parchment
    ("#264653", "#e9c46a", "#f1f5f4"),    # teal, gold
    ("#4a4e69", "#c9ada7", "#f2e9e4"),    # dusk, blush
    ("#5c3d2e", "#b8b08d", "#f4f1e8"),    # umber, sage
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    with FONT.open("rb") as f:
        return ImageFont.truetype(io.BytesIO(f.read()), size)


def _lines(draw: ImageDraw.ImageDraw, text: str, size: int, width: int) -> tuple[list[str], int]:
    """Wrap text to fit the width, shrinking the type until it does (four lines at most)."""
    while size > 18:
        font = _font(size)
        for chars in range(40, 4, -1):
            lines = textwrap.wrap(text, chars)
            if all(draw.textlength(line, font=font) <= width for line in lines):
                if len(lines) <= 4:
                    return lines, size
                break
        size -= 4
    return textwrap.wrap(text, 18), size


def _centred(draw, lines, size, top, colour, width) -> int:
    font = _font(size)
    for line in lines:
        draw.text(((width - draw.textlength(line, font=font)) / 2, top), line, font=font, fill=colour)
        top += int(size * 1.2)
    return top


def _jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def front_cover(title: str, author: str, subtitle: str | None = None, colours: int = 0, size=COVER) -> bytes:
    """Background, a frame, a band at the top, the title, the author, and a 'demo' mark.
    `colours` picks the palette entry (it wraps round)."""
    width, height = size
    background, band, ink = PALETTE[colours % len(PALETTE)]
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    margin = int(width * 0.06)
    draw.rectangle([margin, margin, width - margin, height - margin], outline=band, width=5)
    draw.rectangle([margin, margin, width - margin, int(height * 0.16)], fill=band)
    draw.line([margin * 2, int(height * 0.62), width - margin * 2, int(height * 0.62)], fill=band, width=3)
    lines, title_size = _lines(draw, title, 64, width - margin * 4)
    bottom = _centred(draw, lines, title_size, int(height * 0.24), ink, width)
    if subtitle:
        sub_lines, sub_size = _lines(draw, subtitle, 30, width - margin * 4)
        _centred(draw, sub_lines, sub_size, bottom + 12, band, width)
    author_lines, author_size = _lines(draw, author, 36, width - margin * 4)
    _centred(draw, author_lines, author_size, int(height * 0.68), ink, width)
    _centred(draw, ["ShelfMark demo"], 22, int(height * 0.88), band, width)
    return _jpeg(image)


def back_cover(colours: int = 0, size=COVER) -> bytes:
    """A light panel where a blurb would be, with grey bars for text, and the publisher."""
    width, height = size
    background, band, ink = PALETTE[colours % len(PALETTE)]
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    margin = int(width * 0.1)
    draw.rectangle([margin, margin, width - margin, int(height * 0.7)], fill=ink)
    top = margin * 2
    for n in range(9):                                   # 'lines of text', as plain bars
        right = width - margin * 2 - (90 if n % 4 == 3 else 0)
        draw.rectangle([margin * 2, top, right, top + 10], fill="#c8c2b8")
        top += 34
    _centred(draw, [PUBLISHER], 28, int(height * 0.8), band, width)
    _centred(draw, ["ShelfMark demo"], 20, int(height * 0.88), ink, width)
    return _jpeg(image)


def load(text: str | None = None) -> dict:
    """books.toml (or the given TOML text) as a dict with 'book' and 'set' lists."""
    data = tomllib.loads(text if text is not None else files(__package__).joinpath("books.toml").read_text("utf-8"))
    return {"book": data.get("book", []), "set": data.get("set", [])}


BOOK_FIELDS = ("title", "subtitle", "authors", "translators", "illustrators", "language", "original_title",
               "original_language", "first_published_year", "pages", "format", "story_series", "story_number",
               "place", "location", "lent_to", "lent_since", "read", "synopsis", "about")


def build(conn, paths: Paths, data: dict | None = None) -> tuple[int, int]:
    """Add the demo books and box sets to an empty catalogue. Returns (books, sets)."""
    if conn.execute("SELECT count(*) FROM copy").fetchone()[0]:
        raise ValueError("This catalogue already has books: the demo only goes into an empty one.")
    data = data or load()
    codes = {}
    for n, entry in enumerate(data["book"]):
        values = {k: entry[k] for k in BOOK_FIELDS if k in entry and entry[k] not in ("", None)}
        values.setdefault("format", "paperback")
        book = BookInput(publisher=PUBLISHER, **values)
        uploads = {"front": Upload(front_cover(book.title, ", ".join(book.authors), book.subtitle, n), "front.jpg"),
                   "back": Upload(back_cover(n), "back.jpg")}
        codes[book.title] = catalogue.save_book(conn, paths, book, uploads=uploads)
    for n, entry in enumerate(data["set"], start=len(data["book"])):
        members = [codes[t] for t in entry.get("books", []) if t in codes]
        box = SetInput(title=entry["title"], publisher=PUBLISHER, place=entry.get("place"), location=entry.get("location"))
        cover = front_cover(box.title, "Box set", colours=n, size=BOX)
        catalogue.save_set(conn, paths, box, uploads={"front": Upload(cover, "front.jpg")}, members=members)
    return len(codes), len(data["set"])
