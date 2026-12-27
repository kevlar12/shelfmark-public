"""Tidying up leftovers, searching, filtering and the Series and Authors pages."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, trash
from shelfmark.core.catalogue import (BookInput, book_input_from, list_authors,
                                      list_books, list_series, load_book, save_book, update_book)
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def delete_book(conn, paths, code):
    """Delete for good: to the recycle bin, then out of it."""
    trash.move(conn, code)
    trash.purge(conn, paths, [code])


# ---------------------------------------------------------------- tidying up

def test_corrected_series_name_leaves_nothing_behind(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Gardens of the Moon", story_series="Malzan"))
    data = load_book(conn, code)
    data["story_series"] = "Malazan Book of the Fallen"
    update_book(conn, paths, code, book_input_from(data))
    assert [r[0] for r in conn.execute("SELECT name FROM series")] == ["Malazan Book of the Fallen"]


def test_corrected_author_name_leaves_nothing_behind(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Consider Phlebas", authors=["Iain Banks"]))
    data = load_book(conn, code)
    data["authors"] = ["Iain M. Banks"]
    update_book(conn, paths, code, book_input_from(data))
    assert [r[0] for r in conn.execute("SELECT name FROM contributor")] == ["Iain M. Banks"]


def test_deleting_the_last_copy_removes_everything_it_used(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="T", authors=["A"], isbn13="9780575094185",
                                            publisher_series="S"))
    delete_book(conn, paths, code)
    assert [count(conn, t) for t in ("edition", "work", "series", "contributor")] == [0, 0, 0, 0]
    assert count(conn, "source_record") > 0          # kept, as a lookup cache


def test_deleting_one_of_two_copies_keeps_the_edition(env):
    conn, paths = env
    book = BookInput(title="Piranesi", authors=["Susanna Clarke"], isbn13="9781526622426")
    first = save_book(conn, paths, book)
    save_book(conn, paths, book)
    delete_book(conn, paths, first)
    assert count(conn, "edition") == 1 and count(conn, "contributor") == 1


def test_app_start_clears_old_leftovers(env, tmp_path):
    conn, paths = env
    with conn:
        conn.execute("INSERT INTO series (name, kind) VALUES ('Mispelled', 'narrative')")
    create_app(tmp_path)
    assert count(conn, "series") == 0


def test_misspelling_is_gone_from_the_form_suggestions(env, tmp_path):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="T", story_series="The Cultre"))
    data = load_book(conn, code)
    data["story_series"] = "The Culture"
    update_book(conn, paths, code, book_input_from(data))
    page = create_app(tmp_path).test_client().get(f"/book/{code}/edit").get_data(as_text=True)
    assert "The Cultre" not in page and '"name": "The Culture"' in page


# ---------------------------------------------------------------- search and filters

@pytest.fixture
def shelf(env):
    conn, paths = env
    add = lambda **kw: save_book(conn, paths, BookInput(**kw))
    add(title="La Sombra del Viento", authors=["Carlos Ruiz Zafón"], story_series="Cemetery of Forgotten Books",
        story_number="1", location="Shelf A")
    add(title="El Juego del Ángel", authors=["Carlos Ruiz Zafón"], story_series="Cemetery of Forgotten Books",
        story_number="2", location="Shelf A")
    add(title="El Laberinto de los Espíritus", authors=["Carlos Ruiz Zafón"],
        story_series="Cemetery of Forgotten Books", story_number="4", location="Shelf B")
    add(title="Consider Phlebas", authors=["Iain M. Banks"], isbn13="9780356521633",
        story_series="The Culture", story_number="1", publisher="Orbit", location="Shelf B")
    add(title="The Shadow and the Claw", authors=["Gene Wolfe"], publisher_series="SF Masterworks")
    return conn


def titles(rows):
    return [r["title"] for r in rows]


def test_search_ignores_case_and_accents(shelf):
    assert len(list_books(shelf, q="zafon")) == 3
    assert titles(list_books(shelf, q="angel")) == ["El Juego del Ángel"]


def test_search_covers_series_publisher_and_isbn(shelf):
    assert titles(list_books(shelf, q="culture")) == ["Consider Phlebas"]
    assert titles(list_books(shelf, q="orbit")) == ["Consider Phlebas"]
    assert titles(list_books(shelf, q="52163")) == ["Consider Phlebas"]


def test_every_word_must_match(shelf):
    assert titles(list_books(shelf, q="zafon laberinto")) == ["El Laberinto de los Espíritus"]
    assert list_books(shelf, q="zafon phlebas") == []


def test_series_filter_follows_series_order(shelf):
    rows = list_books(shelf, series="Cemetery of Forgotten Books", sort="title")
    assert [r["series_position"] for r in rows] == ["1", "2", "4"]


def test_author_and_location_filters(shelf):
    assert len(list_books(shelf, author="Carlos Ruiz Zafón")) == 3
    assert len(list_books(shelf, author="Carlos Ruiz Zafón", location="Shelf B")) == 1


def test_sort_by_title(shelf):
    assert titles(list_books(shelf, sort="title"))[0] == "Consider Phlebas"


def test_series_and_authors_indexes(shelf):
    assert {(s["name"], s["copies"]) for s in list_series(shelf)} == {
        ("Cemetery of Forgotten Books", 3), ("The Culture", 1), ("SF Masterworks", 1)}
    assert [a["name"] for a in list_authors(shelf)] == ["Iain M. Banks", "Gene Wolfe", "Carlos Ruiz Zafón"]


def test_pages_and_links(shelf, tmp_path):
    client = create_app(tmp_path).test_client()
    assert "3 of 5 books" in client.get("/?q=zafon").get_data(as_text=True)
    assert "Cemetery of Forgotten Books" in client.get("/series").get_data(as_text=True)
    assert "Gene Wolfe" in client.get("/authors").get_data(as_text=True)
    book = client.get("/book/B000004").get_data(as_text=True)
    assert "/people/find?name=Iain+M.+Banks" in book and "/?series=The+Culture" in book and "/?location=Shelf+B" in book
