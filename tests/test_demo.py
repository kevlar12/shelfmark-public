"""The demo catalogue: built offline from books.toml, with covers drawn by code."""

import io

import pytest
from PIL import Image, ImageFont
from typer.testing import CliRunner

from shelfmark import demo
from shelfmark.cli import app
from shelfmark.config import get_paths
from shelfmark.core import db

SMALL = """
[[book]]
title = "Os Lusíadas"
authors = ["Luís de Camões"]
language = "por"
place = "Home"
location = "Study"
read = true
synopsis = ""

[[book]]
title = "Dracula"
authors = ["Bram Stoker"]
language = "eng"
lent_to = "Ana"
format = "hardback"

[[set]]
title = "A Box"
place = "Home"
location = "Hall"
books = ["Dracula"]
"""


@pytest.fixture()
def catalogue(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    with db.connect(paths.db) as conn:
        db.migrate(conn)
        yield conn, paths


def test_shipped_list_uses_only_known_fields():
    data = demo.load()
    assert len(data["book"]) >= 10 and data["set"]
    titles = {b["title"] for b in data["book"]}
    for book in data["book"]:
        assert set(book) <= set(demo.BOOK_FIELDS), set(book) - set(demo.BOOK_FIELDS)
        assert book.get("format", "paperback") in ("hardback", "paperback", "mass_market", "trade_paperback", "other")
        assert "isbn13" not in book                     # real ISBNs belong to real editions
    for box in data["set"]:
        assert set(box["books"]) <= titles


def test_shipped_synopses_are_left_for_a_person():
    """The synopses are written by hand, not generated: the shipped file starts with them empty
    or filled in by a person; this only checks they are plain strings."""
    for book in demo.load()["book"]:
        assert isinstance(book.get("synopsis", ""), str)


def test_build(catalogue):
    conn, paths = catalogue
    assert demo.build(conn, paths, demo.load(SMALL)) == (2, 1)
    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT e.title, e.publisher, e.format, c.place, c.location, c.status, c.lent_to, c.read "
        "FROM copy c JOIN edition e USING (edition_id)")}
    assert rows["Os Lusíadas"] == ("Demo Press", "paperback", "Home", "Study", "owned", None, 1)
    assert rows["Dracula"][:2] == ("Demo Press", "hardback") and rows["Dracula"][4:6] == ("lent", "Ana")
    assert conn.execute("SELECT count(*) FROM image").fetchone()[0] == 5      # 2 books x 2 + the set
    assert conn.execute("SELECT count(*) FROM work_synopsis").fetchone()[0] == 0   # empty ones aren't stored


def test_build_refuses_a_catalogue_with_books(catalogue):
    conn, paths = catalogue
    demo.build(conn, paths, demo.load(SMALL))
    with pytest.raises(ValueError, match="already has books"):
        demo.build(conn, paths, demo.load(SMALL))


def test_covers_are_the_same_every_time():
    a = demo.front_cover("Os Lusíadas", "Luís de Camões", colours=3)
    assert a == demo.front_cover("Os Lusíadas", "Luís de Camões", colours=3)
    assert a != demo.front_cover("Os Lusíadas", "Luís de Camões", colours=4)
    assert Image.open(io.BytesIO(a)).size == demo.COVER
    assert Image.open(io.BytesIO(demo.back_cover(3))).size == demo.COVER


def test_font_has_the_accents():
    """Pillow's built-in font draws boxes for í, ã, ç: the bundled one must not."""
    font = demo._font(40)
    missing = ImageFont.truetype(io.BytesIO(demo.FONT.read_bytes()), 40).getmask("\uffff").getbbox()
    for letter in "íãçóéêõàÁÉ":
        assert font.getmask(letter).getbbox() != missing, letter


def test_command(tmp_path):
    first = CliRunner().invoke(app, ["demo", "--data-dir", str(tmp_path)])
    assert first.exit_code == 0, first.output
    assert "15 books, 1 box set" in first.output
    again = CliRunner().invoke(app, ["demo", "--data-dir", str(tmp_path)])
    assert again.exit_code == 1 and "already has books" in again.output
