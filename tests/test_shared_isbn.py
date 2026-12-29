"""Two editions with one ISBN: asked about when adding, never overwritten, and separable later."""

import pytest
from test_web import ISBN, client, save, start  # noqa: F401  (client is a fixture)

from shelfmark.config import get_paths
from shelfmark.core import blurbs, db, trash
from shelfmark.core.catalogue import (BookInput, SharedIsbn, book_input_from, editions_with_isbn, load_book,
                                      save_book, shares_edition_with, update_book)

OLD = dict(title="Dune", authors=["Frank Herbert"], isbn13=ISBN, publisher="NEL", publication_year=1984,
           story_series="Dune", story_number="1", synopsis="Sand.", language="eng")
NEW = dict(title="Dune", authors=["Frank Herbert"], isbn13=ISBN, publisher="Hodder", publication_year=2015, language="eng")


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def without_ids(book):
    return {k: v for k, v in book.items() if k not in ("copy_id", "copy_code", "edition_id", "work_id")}


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_someone_has_to_say_and_nothing_changes_until_then(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**OLD))
    before = load_book(conn, a)
    with pytest.raises(SharedIsbn, match="B000001"):
        save_book(conn, paths, BookInput(**NEW))
    with pytest.raises(SharedIsbn):                              # an edition with another ISBN is no answer
        save_book(conn, paths, BookInput(**NEW), edition=999)
    assert load_book(conn, a) == before and count(conn, "copy") == 1


def test_a_different_edition_leaves_the_first_alone(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**OLD))
    before = load_book(conn, a)
    b = save_book(conn, paths, BookInput(**NEW), new_edition=True)
    assert load_book(conn, a) == before
    assert load_book(conn, b)["publisher"] == "Hodder" and load_book(conn, b)["publication_year"] == 2015
    assert [e["copies"] for e in editions_with_isbn(conn, ISBN)] == [[a], [b]]
    # A third copy, identical to the second, finds the right one of the two.
    c = save_book(conn, paths, BookInput(**NEW))
    assert shares_edition_with(conn, c) == [b]


def test_another_copy_keeps_details_and_fills_gaps(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**OLD))
    edition = editions_with_isbn(conn, ISBN)[0]["edition_id"]
    b = save_book(conn, paths, BookInput(**{**NEW, "pages": 600, "synopsis": "Other.", "story_series": "Else",
                                            "story_number": "9", "authors": ["Someone"], "notes": "mine"}),
                  edition=edition)
    first, second = load_book(conn, a), load_book(conn, b)
    for book in (first, second):
        assert (book["publisher"], book["publication_year"], book["pages"]) == ("NEL", 1984, 600)
        assert (book["authors"], book["synopsis"]) == (["Frank Herbert"], "Sand.")
        assert (book["story_series"], book["story_number"]) == ("Dune", "1")
    assert second["notes"] == "mine" and first["notes"] is None and count(conn, "edition") == 1


def test_separating_a_copy(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**{**OLD, "translators": ["T"], "publisher_series": "SF Masterworks"}))
    b = save_book(conn, paths, BookInput(**{**OLD, "translators": ["T"], "publisher_series": "SF Masterworks"}))
    conn.execute("UPDATE work SET wikidata_id = 'Q1'")
    conn.execute("UPDATE edition SET wikidata_id = 'Q2'")
    conn.commit()
    before = load_book(conn, a)
    update_book(conn, paths, b, book_input_from(load_book(conn, b)), separate=True)
    assert without_ids(load_book(conn, b)) == without_ids(before)          # starts the same
    assert shares_edition_with(conn, a) == shares_edition_with(conn, b) == []
    assert [tuple(r) for r in conn.execute("SELECT w.wikidata_id, e.wikidata_id FROM edition e JOIN work w "
                                           "USING (work_id) ORDER BY edition_id")] == [("Q1", "Q2"), ("Q1", None)]
    assert count(conn, "field_provenance") % 2 == 0

    update_book(conn, paths, b, BookInput(title="Dune Messiah", authors=["F. H."], isbn13=ISBN, publisher="Hodder"))
    assert load_book(conn, a) == before
    # On a book that shares nothing, the tick box changes nothing.
    update_book(conn, paths, a, book_input_from(before), separate=True)
    assert load_book(conn, a) == before


def test_editing_to_an_isbn_in_use(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**OLD))
    b = save_book(conn, paths, BookInput(**{**NEW, "isbn13": None}))
    with pytest.raises(SharedIsbn):
        update_book(conn, paths, b, BookInput(**NEW))
    update_book(conn, paths, b, BookInput(**NEW), share_isbn=True)
    update_book(conn, paths, b, BookInput(**NEW, notes="later edits don't ask"))
    assert load_book(conn, a)["publisher"] == "NEL" and load_book(conn, b)["isbn13"] == ISBN


def test_an_edition_in_the_recycle_bin(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(**OLD))
    before = load_book(conn, a)
    trash.move(conn, a)
    assert editions_with_isbn(conn, ISBN)[0]["copies"] == []
    with pytest.raises(SharedIsbn, match="recycle bin"):
        save_book(conn, paths, BookInput(**NEW))
    b = save_book(conn, paths, BookInput(**NEW), new_edition=True)
    trash.restore(conn, a)
    assert load_book(conn, a) == before and load_book(conn, b)["publisher"] == "Hodder"
    trash.move(conn, b)
    trash.purge(conn, paths, [b])
    assert load_book(conn, a) == before


def test_blurbs_with_a_shared_isbn(env):
    conn, paths = env
    save_book(conn, paths, BookInput(**OLD))
    save_book(conn, paths, BookInput(**NEW), new_edition=True)
    conn.execute("INSERT INTO source_record (source, query_isbn13, found, raw_json) VALUES ('googlebooks', ?, 1, ?)",
                 (ISBN, '{"items": [{"volumeInfo": {"description": "Blurb"}}]}'))
    assert blurbs.maybe_count(conn) == len(blurbs.candidates(conn)) == 2


def test_upgrade_keeps_every_edition(tmp_path, monkeypatch):
    every = db.available_migrations()
    monkeypatch.setattr(db, "available_migrations", lambda: every[:13])
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    full = dict(OLD, translators=["T"], publisher_series="SF", about="About", printing="5th", edition_statement="First",
                sort_title="dune", pages=5, format="paperback", imprint="I", subtitle="S")
    codes = [save_book(conn, paths, BookInput(**full)), save_book(conn, paths, BookInput(title="No ISBN"))]
    conn.execute("UPDATE edition SET wikidata_id = 'Q2', isbn10 = '1', notes = 'n' WHERE edition_id = 1")
    conn.commit()
    books = [load_book(conn, c) for c in codes]
    rows = [dict(r) for r in conn.execute("SELECT * FROM edition")]
    view = [tuple(r) for r in conn.execute("SELECT * FROM catalogue")]
    monkeypatch.setattr(db, "available_migrations", lambda: every)
    db.migrate(conn)
    assert [load_book(conn, c) for c in codes] == books
    assert [dict(r) for r in conn.execute("SELECT * FROM edition")] == rows
    assert [tuple(r) for r in conn.execute("SELECT * FROM catalogue")] == view
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    save_book(conn, paths, BookInput(**NEW), new_edition=True)


def test_adding_in_the_browser(client):  # noqa: F811
    page = start(client, isbn=ISBN).get_data(as_text=True)
    assert "same-isbn\"" not in page
    save(client, page, publisher="NEL", publication_year="1984")

    page = start(client, isbn=ISBN).get_data(as_text=True)
    assert "Is this the same edition?" in page and "NEL · 1984" in page and "(B000001)" in page
    r = save(client, page, authors="A\nB")                       # no answer: asked again, nothing lost
    again = r.get_data(as_text=True)
    assert r.status_code == 400 and "Not saved yet" in again and "A\nB" in again and 'value="Little, Brown"' in again

    assert save(client, page, same_edition="new").status_code == 302
    assert "NEL" in client.get("/book/B000001").get_data(as_text=True)
    assert "Little, Brown" in client.get("/book/B000002").get_data(as_text=True)

    page = start(client, isbn=ISBN).get_data(as_text=True)
    assert page.count('name="same_edition"') == 3
    r = save(client, page, same_edition="1", publisher="Typed")
    book = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "were kept where yours were different: publisher, publication year." in book and "Typed" not in book


def test_isbn_changed_to_one_in_use_while_reviewing(client):  # noqa: F811
    save(client, start(client, isbn=ISBN).get_data(as_text=True))
    page = start(client).get_data(as_text=True)                  # no ISBN yet
    assert "Is this the same edition?" not in page
    r = save(client, page, publisher="Other")
    assert r.status_code == 400 and "Is this the same edition?" in r.get_data(as_text=True)


def test_editing_in_the_browser(client):  # noqa: F811
    save(client, start(client, isbn=ISBN).get_data(as_text=True))
    save(client, start(client, isbn=ISBN).get_data(as_text=True), same_edition="1")
    assert "B000001 is a copy of this same edition" in client.get("/book/B000002/edit").get_data(as_text=True)
    form = {"title": "Consider Phlebas", "isbn13": ISBN, "status": "owned", "publisher": "Orbit", "separate": "on"}
    assert client.post("/book/B000002/edit", data=form).status_code == 302
    assert "Little, Brown" in client.get("/book/B000001").get_data(as_text=True)
    assert "Orbit" in client.get("/book/B000002").get_data(as_text=True)
    assert "same edition" not in client.get("/book/B000002/edit").get_data(as_text=True)

    save(client, start(client).get_data(as_text=True), isbn13="", title="Third")
    form = {"title": "Third", "isbn13": ISBN, "status": "owned"}
    r = client.post("/book/B000003/edit", data=form)
    assert r.status_code == 400 and 'name="share_isbn"' in r.get_data(as_text=True)
    assert client.post("/book/B000003/edit", data={**form, "share_isbn": "on"}).status_code == 302


def test_only_the_publisher_series_differs(env):
    """The City and the Stars: SF Masterworks #39, and the later unnumbered one with another cover."""
    conn, paths = env
    book = dict(title="The City and the Stars", authors=["Arthur C. Clarke"], isbn13=ISBN,
                publisher="Gollancz", publisher_series="SF Masterworks")
    a = save_book(conn, paths, BookInput(**book, publisher_number="39"))
    with pytest.raises(SharedIsbn):
        save_book(conn, paths, BookInput(**book))
    b = save_book(conn, paths, BookInput(**book), new_edition=True)
    assert load_book(conn, a)["publisher_number"] == "39" and load_book(conn, b)["publisher_number"] is None
