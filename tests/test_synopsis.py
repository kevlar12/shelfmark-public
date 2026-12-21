"""Synopsis (per work and language), About this edition, and stored publisher blurbs."""

import json

import pytest

from shelfmark.config import get_paths
from shelfmark.core import blurbs, db
from shelfmark.core.catalogue import BookInput, load_book, save_book, update_book, book_input_from
from shelfmark.core.lookup import clean_text, google_description, parse_google_books
from shelfmark.web import create_app

FAGLES = "9780140268867"
POPE = "9781840221510"


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths, tmp_path
    conn.close()


def google(isbn, description, other_first=False):
    item = {"volumeInfo": {"title": "The Odyssey", "description": description,
                           "industryIdentifiers": [{"type": "ISBN_13", "identifier": isbn}]}}
    other = {"volumeInfo": {"title": "Study guide", "description": "Not this one.",
                            "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9780000000002"}]}}
    return {"items": [other, item] if other_first else [item]}


def store(conn, isbn, raw):
    conn.execute("INSERT INTO source_record (source, query_isbn13, found, raw_json) VALUES ('googlebooks', ?, 1, ?)",
                 (isbn, json.dumps(raw)))
    conn.commit()


def test_clean_text_keeps_paragraphs_and_drops_html():
    assert clean_text("<p>Sing, <b>Muse</b>&mdash;of the man</p><p>of twists</p>") == "Sing, Muse—of the man\n\nof twists"
    assert clean_text("one<br>two  \n three") == "one\n\ntwo three"
    assert clean_text("") is None and clean_text("<p></p>") is None


def test_description_of_the_item_for_this_isbn():
    raw = google(FAGLES, "Fagles's translation.", other_first=True)
    assert google_description(raw, FAGLES) == "Fagles's translation."
    assert parse_google_books(raw, FAGLES)["about"] == "Fagles's translation."


def test_synopsis_is_shared_by_editions_in_the_same_language(env):
    conn, paths, _ = env
    a = save_book(conn, paths, BookInput(title="The Odyssey", authors=["Homer"], isbn13=FAGLES, language="eng",
                                         synopsis="Odysseus sails home.", about="Fagles, 1996."))
    work = load_book(conn, a)["work_id"]
    b = save_book(conn, paths, BookInput(title="The Odyssey", authors=["Homer"], language="eng"))
    conn.execute("UPDATE edition SET work_id = ? WHERE edition_id = ?", (work, load_book(conn, b)["edition_id"]))
    conn.commit()
    assert load_book(conn, b)["synopsis"] == "Odysseus sails home."
    assert load_book(conn, b)["about"] is None            # About belongs to one edition
    assert load_book(conn, a)["about"] == "Fagles, 1996."


def test_languages_are_kept_apart_and_listed(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="Odisseia", language="por", synopsis="Ulisses regressa."))
    book = load_book(conn, code)
    book.update(language="eng", synopsis="Odysseus returns.")
    # changing the language and the text: a new English synopsis, the Portuguese one stays
    update_book(conn, paths, code, book_input_from(book))
    names = [(s["language"], s["text"]) for s in load_book(conn, code)["synopses"]]
    assert names == [("eng", "Odysseus returns."), ("por", "Ulisses regressa.")]


def test_language_set_later_moves_an_untouched_synopsis(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="Odisseia", synopsis="Ulisses regressa."))
    book = load_book(conn, code)
    book["language"] = "por"
    update_book(conn, paths, code, book_input_from(book))
    assert [s["language"] for s in load_book(conn, code)["synopses"]] == ["por"]


def test_clearing_the_box_removes_the_synopsis(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="Odisseia", language="por", synopsis="Ulisses regressa."))
    book = load_book(conn, code)
    book["synopsis"] = ""
    update_book(conn, paths, code, book_input_from(book))
    assert load_book(conn, code)["synopses"] == []


def test_stored_blurbs_offered_and_saved(env):
    conn, paths, _ = env
    fagles = save_book(conn, paths, BookInput(title="The Odyssey", isbn13=FAGLES, language="eng"))
    pope = save_book(conn, paths, BookInput(title="The Odyssey", isbn13=POPE, language="eng",
                                            about="Pope's verse, illustrated."))
    store(conn, FAGLES, google(FAGLES, "<p>The epic of Odysseus' return.</p>"))
    store(conn, POPE, google(POPE, "Not offered: this edition already has its own text."))
    assert blurbs.maybe_count(conn) == 1
    found = blurbs.candidates(conn)
    assert [(f["copy_code"], f["text"]) for f in found] == [(fagles, "The epic of Odysseus' return.")]
    eid = found[0]["edition_id"]
    assert blurbs.apply(conn, {eid: {"about", "synopsis"}}) == (1, 1)
    book = load_book(conn, fagles)
    assert book["about"] == book["synopsis"] == "The epic of Odysseus' return."
    assert book["synopses"][0]["source"] == "googlebooks"
    assert blurbs.candidates(conn) == [] and load_book(conn, pope)["about"] == "Pope's verse, illustrated."


def test_blurbs_page_and_book_page(env):
    conn, paths, data = env
    code = save_book(conn, paths, BookInput(title="The Odyssey", isbn13=FAGLES, language="eng"))
    store(conn, FAGLES, google(FAGLES, "The epic of Odysseus' return."))
    c = create_app(data).test_client()
    assert "1 edition has a publisher" in c.get("/").get_data(as_text=True)
    page = c.get("/blurbs").get_data(as_text=True)
    eid = load_book(conn, code)["edition_id"]
    assert f'name="about:{eid}" checked' in page and f'name="synopsis:{eid}"' in page
    c.post("/blurbs", data={f"about:{eid}": "on"})
    page = c.get(f"/book/{code}").get_data(as_text=True)
    assert "The epic of Odysseus" in page and "<h2>Synopsis</h2>" not in page
    form = c.get(f"/book/{code}/edit").get_data(as_text=True)
    assert 'name="synopsis"' in form and 'name="about"' in form
