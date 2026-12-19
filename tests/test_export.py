"""Exporting books as CSV or JSON."""

import csv
import io
import json

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, export
from shelfmark.core.catalogue import BookInput, SetInput, save_book, save_set
from shelfmark.web import create_app


@pytest.fixture
def web(tmp_path):
    app = create_app(tmp_path)
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    codes = [
        save_book(conn, paths, BookInput(title="Good Omens", authors=["Terry Pratchett", "Neil Gaiman"],
                                         publisher="Gollancz", publication_year=1990, location="Study", signed=True)),
        save_book(conn, paths, BookInput(title="Gardens of the Moon", authors=["Steven Erikson"], isbn13="9781787637511",
                                         publisher="Transworld", imprint="Bantam", publication_year=2024,
                                         first_published_year=1999, story_series="Malazan Book of the Fallen",
                                         story_number="1", publisher_series="The Broken Binding", location="Hall")),
        save_book(conn, paths, BookInput(title="Caravaggio", authors=["Gilles Lambert"], illustrators=["Gustave Doré"],
                                         location="Study")),
    ]
    save_set(conn, paths, SetInput(title="Myths"), members=[codes[2]])
    yield app.test_client(), codes, conn
    conn.close()


def read_csv(body: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))


def test_defaults_whole_library(web):
    c, codes, _ = web
    r = c.get("/export/download?format=csv&excel=1")
    assert r.headers["Content-Disposition"].startswith('attachment; filename="shelfmark-')
    assert r.data.startswith("\ufeff".encode())                     # Excel-friendly
    rows = read_csv(r.data)
    assert list(rows[0]) == [export.LABELS[k] for k in export.DEFAULTS]
    assert [row["Title"] for row in rows] == ["Caravaggio", "Gardens of the Moon", "Good Omens"]   # by title
    gardens = rows[1]
    assert (gardens["Publisher"], gardens["Imprint"], gardens["Publisher series"], gardens["First published"]) == \
        ("Transworld", "Bantam", "The Broken Binding", "1999")
    assert rows[2]["Authors"] == "Terry Pratchett; Neil Gaiman"


def test_chosen_columns_separator_and_no_bom(web):
    c, codes, _ = web
    r = c.get("/export/download?format=csv&col=title&col=authors&col=signed&col=set_title&sep=%20%7C%20")
    assert not r.data.startswith("\ufeff".encode())
    rows = read_csv(r.data)
    assert list(rows[0]) == ["Title", "Authors", "Box set", "Signed"]          # always in the form's order
    omens = [row for row in rows if row["Title"] == "Good Omens"][0]
    assert omens["Authors"] == "Terry Pratchett | Neil Gaiman" and omens["Signed"] == "yes"
    assert [row["Box set"] for row in rows if row["Title"] == "Caravaggio"] == ["Myths"]


def test_filters_and_selection(web):
    c, codes, _ = web
    rows = read_csv(c.get("/export/download?location=Study&excel=1").data)
    assert sorted(row["Title"] for row in rows) == ["Caravaggio", "Good Omens"]
    rows = read_csv(c.get(f"/export/download?code={codes[1]}&code={codes[0]}").data)
    assert [row["Title"] for row in rows] == ["Gardens of the Moon", "Good Omens"]     # order kept


def test_json(web):
    c, codes, _ = web
    data = json.loads(c.get(f"/export/download?format=json&code={codes[0]}&col=title&col=authors&col=photos").data)
    assert data["count"] == 1 and data["columns"] == ["title", "authors", "photos"]
    assert data["books"] == [{"title": "Good Omens", "authors": ["Terry Pratchett", "Neil Gaiman"], "photos": []}]


def test_accents_survive(web):
    c, *_ = web
    rows = read_csv(c.get("/export/download?col=title&col=illustrators&excel=1").data)
    assert [row["Illustrators"] for row in rows if row["Title"] == "Caravaggio"] == ["Gustave Doré"]


def test_export_page_and_links(web):
    c, codes, _ = web
    page = c.get("/export?location=Study").get_data(as_text=True)
    assert "Export 2 books" in page and "location “Study”" in page
    assert 'name="col" value="imprint" checked' in page and 'name="col" value="notes" >' in page
    assert '<input type="hidden" name="location" value="Study">' in page
    assert "Your whole library" in c.get("/export").get_data(as_text=True)
    assert "The books you selected" in c.get(f"/export?code={codes[0]}").get_data(as_text=True)
    library = c.get("/?location=Study").get_data(as_text=True)
    assert "Export these 2 books" in library and "/export?" in library
    assert 'id="select-export"' in c.get("/").get_data(as_text=True)
