"""Looking up books again: what is offered, conflicts, and saving the chosen values."""

import json

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, refill
from shelfmark.core.catalogue import BookInput, load_book, save_book, update_book, book_input_from
from shelfmark.web import create_app

from test_lookup import GARDENS, GOOGLE_FOUND, NOT_FOUND, OPEN_LIBRARY_FOUND, fake_client
from test_web import FakeNls

ISBN = "9780593065068"


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def logged(conn, paths, **extra):
    """Gardens of the Moon (10th anniversary), as logged before NLS existed."""
    values = dict(title="Gardens of the Moon", authors=["Steven Erikson"], isbn13=ISBN,
                  publisher="Bantam Press", publication_year=2009)
    values.update(extra)
    return save_book(conn, paths, BookInput(**values))


def run(conn, code, nls_records=(GARDENS[1],), services=NOT_FOUND, refresh=False):
    return refill.review(conn, [code], client=fake_client(services),
                         nls_isbn=lambda isbn: list(nls_records), refresh=refresh)[0]


def test_compare_kinds():
    items = refill.compare({"title": "Gardens of the moon", "pages": 600, "subtitle": None, "authors": ["J.R.R. Tolkien"]},
                           {"title": "Gardens of the Moon", "pages": 523, "subtitle": "A tale", "authors": ["J. R. R. Tolkien"]})
    assert [(i["field"], i["kind"]) for i in items] == [("subtitle", "fill"), ("pages", "conflict")]


def test_review_offers_missing_fields(env):
    conn, paths = env
    code = logged(conn, paths)
    r = run(conn, code)
    kinds = {i["field"]: i["kind"] for i in r["items"]}
    assert kinds == {"subtitle": "fill", "first_published_year": "fill", "story_series": "fill",
                     "edition_statement": "fill", "pages": "fill", "language": "fill"}
    assert r["source_names"]["first_published_year"] == "nls"


def test_conflict_shows_both(env):
    conn, paths = env
    code = logged(conn, paths, pages=600)
    pages = [i for i in run(conn, code)["items"] if i["field"] == "pages"][0]
    assert (pages["kind"], pages["current"], pages["found"]) == ("conflict", 600, 523)


def test_apply_only_chosen_and_provenance(env):
    conn, paths = env
    code = logged(conn, paths, pages=600, location="Study")
    r = run(conn, code)
    assert refill.apply(conn, paths, code, ["first_published_year", "story_series"], r["values"], r["sources"]) == 2
    book = load_book(conn, code)
    assert book["first_published_year"] == 1999 and book["story_series"] == "Malazan Book of the Fallen"
    assert book["pages"] == 600 and book["subtitle"] is None and book["location"] == "Study"
    prov = dict(conn.execute("SELECT field, rule FROM field_provenance WHERE field IN "
                             "('first_published_year', 'title', 'pages')").fetchall())
    assert prov["first_published_year"] == "lookup"
    assert prov["title"] == "manual" and prov["pages"] == "manual"     # untouched by the apply


def test_apply_conflict_when_chosen(env):
    conn, paths = env
    code = logged(conn, paths, pages=600)
    r = run(conn, code)
    refill.apply(conn, paths, code, ["pages"], r["values"], r["sources"])
    assert load_book(conn, code)["pages"] == 523


def test_editing_one_field_keeps_other_provenance(env):
    conn, paths = env
    code = logged(conn, paths)
    r = run(conn, code)
    refill.apply(conn, paths, code, ["first_published_year"], r["values"], r["sources"])
    book = load_book(conn, code)
    book["location"] = "Hall"
    update_book(conn, paths, code, book_input_from(book))
    rule = conn.execute("SELECT rule FROM field_provenance WHERE field = 'first_published_year'").fetchone()[0]
    assert rule == "lookup"


def test_nothing_new_and_no_isbn(env):
    conn, paths = env
    code = logged(conn, paths, subtitle="A Tale of the Malazan Book of the Fallen", first_published_year=1999,
                  story_series="Malazan Book of the Fallen", edition_statement="10th anniversary ed", pages=523,
                  language="eng")
    assert run(conn, code)["items"] == []
    no_isbn = save_book(conn, paths, BookInput(title="Handmade"))
    assert "No ISBN" in refill.review(conn, [no_isbn])[0]["skipped"]


def test_cache_unless_refresh(env):
    conn, paths = env
    code = logged(conn, paths)
    run(conn, code, nls_records=[])                       # nothing at first
    assert run(conn, code)["items"] == []                 # saved empty answer reused
    assert run(conn, code, refresh=True)["items"]         # asked again: found now


def test_pages_flow(tmp_path):
    fake = FakeNls(isbn_records=[GARDENS[1]])
    app = create_app(tmp_path, lookup_client=fake_client(NOT_FOUND), nls=fake)
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    code = logged(conn, paths, pages=600)
    c = app.test_client()
    assert "Look up again" in c.get(f"/book/{code}").get_data(as_text=True)
    assert 'id="select-lookup"' in c.get("/").get_data(as_text=True)
    page = c.get(f"/lookup-again?code={code}&back=/book/{code}").get_data(as_text=True)
    assert "First published" in page and "differs" in page and "Yours:" in page
    assert f'name="use:{code}" value="first_published_year" checked' in page
    assert f'name="use:{code}" value="pages" >' in page                       # conflict not ticked
    found = page.split(f'name="found:{code}" value="')[1].split('"')[0]
    import html
    r = c.post("/lookup-again", data={"code": code, f"found:{code}": html.unescape(found), "back": f"/book/{code}",
                                      f"use:{code}": ["first_published_year", "story_series"]})
    assert r.headers["Location"].endswith(f"/book/{code}")
    book = load_book(conn, code)
    assert book["first_published_year"] == 1999 and book["pages"] == 600
    assert c.get("/lookup-again").status_code == 302
