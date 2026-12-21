"""Place and shelf, loans (borrower and optional date), and the read flag."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, export
from shelfmark.core.catalogue import (BatchChange, BookInput, SetInput, batch_update, book_input_from,
                                      list_books, load_book, save_book, save_set, update_book)
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths, tmp_path
    conn.close()


def titles(books):
    return sorted(b["title"] for b in books)


def test_place_and_shelf_filter_separately(env):
    conn, paths, _ = env
    save_book(conn, paths, BookInput(title="Dune", place="Glasgow", location="Study"))
    save_book(conn, paths, BookInput(title="Mensagem", place="Coimbra", location="Study"))
    save_book(conn, paths, BookInput(title="Hyperion", location="Hall"))       # no place yet
    assert titles(list_books(conn, place="Glasgow")) == ["Dune"]
    assert titles(list_books(conn, location="Study")) == ["Dune", "Mensagem"]
    assert titles(list_books(conn, place="Coimbra", location="Study")) == ["Mensagem"]


def test_box_set_place_and_shelf_win(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="The Hobbit", place="Glasgow", location="Study"))
    save_set(conn, paths, SetInput(title="Tolkien set", place="Coimbra", location="Bookcase 2"), members=[code])
    book = load_book(conn, code)
    assert (book["place"], book["location"]) == ("Coimbra", "Bookcase 2")
    assert titles(list_books(conn, place="Coimbra")) == ["The Hobbit"]
    assert list_books(conn, place="Glasgow") == []


def test_a_borrower_means_lent_and_returning_clears_it(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="A Torre Negra", lent_to="Rita"))   # no date: fine
    book = load_book(conn, code)
    assert (book["status"], book["lent_to"], book["lent_since"]) == ("lent", "Rita", None)
    assert titles(list_books(conn, show="lent")) == ["A Torre Negra"]
    book["status"] = "owned"
    update_book(conn, paths, code, book_input_from(book))
    assert (load_book(conn, code)["status"], load_book(conn, code)["lent_to"]) == ("owned", None)
    book = load_book(conn, code)
    book["lent_to"] = "Rui"                      # a name typed later lends it again
    update_book(conn, paths, code, book_input_from(book))
    assert (load_book(conn, code)["status"], load_book(conn, code)["lent_to"]) == ("lent", "Rui")


def test_lend_and_return_a_series_in_one_go(env):
    conn, paths, _ = env
    codes = [save_book(conn, paths, BookInput(title=f"Sandman {n}", story_series="Sandman", story_number=str(n),
                                              place="Glasgow", location="Lounge")) for n in (1, 2)]
    batch_update(conn, codes, BatchChange(lent_to="Ana", lent_since="2018"))
    assert {(load_book(conn, c)["status"], load_book(conn, c)["lent_to"], load_book(conn, c)["lent_since"])
            for c in codes} == {("lent", "Ana", "2018")}
    assert load_book(conn, codes[0])["place"] == "Glasgow"          # still knows where it lives
    batch_update(conn, codes, BatchChange(status="owned"))
    assert {load_book(conn, c)["lent_to"] for c in codes} == {None}


def test_read_flag(env):
    conn, paths, _ = env
    a = save_book(conn, paths, BookInput(title="Read one", read=True))
    b = save_book(conn, paths, BookInput(title="Unread one"))
    assert titles(list_books(conn, show="read")) == ["Read one"]
    assert titles(list_books(conn, show="unread")) == ["Unread one"]
    batch_update(conn, [a, b], BatchChange(read="no"))
    assert list_books(conn, show="read") == []
    with pytest.raises(ValueError):
        batch_update(conn, [a], BatchChange(read="maybe"))
    assert export.rows(conn, [a])[0]["read"] is False


def test_pages(env):
    conn, paths, data = env
    code = save_book(conn, paths, BookInput(title="Dune", place="Glasgow", location="Study", lent_to="Ana",
                                            lent_since="2019", read=True))
    c = create_app(data).test_client()
    page = c.get(f"/book/{code}").get_data(as_text=True)
    assert "Glasgow</a> › <a" in page and "to Ana, since 2019" in page
    library = c.get("/?show=lent").get_data(as_text=True)
    assert "On loan to Ana" in library and "Showing: On loan" in library
    form = c.get(f"/book/{code}/edit").get_data(as_text=True)
    assert 'name="place"' in form and 'name="lent_to"' in form and 'name="read" checked' in form
    c.post(f"/book/{code}/edit", data={"title": "Dune", "place": "Glasgow", "location": "Study", "status": "owned"})
    book = load_book(conn, code)
    assert (book["status"], book["lent_to"], book["read"]) == ("owned", None, False)


def test_read_toggle_on_the_book_page_changes_only_that(env):
    conn, paths, data = env
    code = save_book(conn, paths, BookInput(title="Cenas de uma infância", place="Glasgow", location="Living Room"))
    c = create_app(data).test_client()
    page = c.get(f"/book/{code}?sort=title").get_data(as_text=True)
    assert f'action="/book/{code}/read"' in page and 'name="read" value="1"' in page
    r = c.post(f"/book/{code}/read", data={"read": "1", "back": f"/book/{code}?sort=title"})
    assert r.headers["Location"].endswith(f"/book/{code}?sort=title")        # same list, same place
    book = load_book(conn, code)
    assert book["read"] is True and (book["place"], book["location"]) == ("Glasgow", "Living Room")
    c.post(f"/book/{code}/read", data={"read": "0", "back": "https://example.com/"})
    assert load_book(conn, code)["read"] is False
    assert c.post("/book/B999999/read", data={"read": "1"}).status_code == 404


def test_mark_the_same_book_read_across_editions_and_translations(env):
    conn, paths, data = env
    from shelfmark.core.catalogue import same_book
    pt = save_book(conn, paths, BookInput(title="Odisseia", authors=["Homero"], language="por"))
    en = save_book(conn, paths, BookInput(title="The Odyssey", authors=["Homer"], language="eng"))
    other = save_book(conn, paths, BookInput(title="Dune"))
    assert same_book(conn, pt) == []                          # separate works, not linked yet
    conn.execute("UPDATE work SET wikidata_id = 'Q35160' WHERE title IN ('Odisseia', 'The Odyssey')")
    conn.commit()
    assert [b["copy_code"] for b in same_book(conn, pt)] == [en]
    c = create_app(data).test_client()
    c.post(f"/book/{pt}/read", data={"read": "1"})
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    assert "Also mark these as read" in page and f"({en})" in page and f"({other})" not in page
    assert f'name="other" value="{en}" checked' in page
    c.post(f"/book/{pt}/read-all", data={"back": f"/book/{pt}"})               # all unticked: nothing
    assert load_book(conn, en)["read"] is False
    c.post(f"/book/{pt}/read-all", data={"other": [en, other], "back": f"/book/{pt}"})
    assert load_book(conn, en)["read"] is True
    assert load_book(conn, other)["read"] is False            # not the same book: ignored even if sent
    assert "Also mark as" not in c.get(f"/book/{pt}").get_data(as_text=True)     # all agree now


def test_a_different_text_can_be_left_out(env):
    conn, paths, data = env
    now = save_book(conn, paths, BookInput(title="The Hobbit", read=True))
    work = load_book(conn, now)["work_id"]
    facsimile = save_book(conn, paths, BookInput(title="The Hobbit (1937 facsimile)"))
    second = save_book(conn, paths, BookInput(title="The Hobbit (illustrated)"))
    conn.execute("UPDATE edition SET work_id = ? WHERE title LIKE 'The Hobbit (%'", (work,))
    conn.commit()
    c = create_app(data).test_client()
    c.post(f"/book/{now}/read-all", data={"other": [second]})           # facsimile unticked
    assert load_book(conn, second)["read"] is True and load_book(conn, facsimile)["read"] is False
