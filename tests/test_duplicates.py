"""The Duplicates list: books I have more than once, but not different editions of one book."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, trash
from shelfmark.core.catalogue import BookInput, list_books, save_book
from shelfmark.web import create_app

ISBN, OTHER_ISBN = "9780441013593", "9780575079212"
DUNE = dict(title="Dune", authors=["Frank Herbert"])


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths, tmp_path
    conn.close()


def listed(conn, **filters):
    return [b["copy_code"] for b in list_books(conn, show="duplicates", **filters)]


def add(env, new_edition=False, **book):
    return save_book(env[0], env[1], BookInput(**{**DUNE, **book}), new_edition=new_edition)


def test_two_copies_of_one_edition(env):
    a = add(env, isbn13=ISBN)
    add(env, title="Emma", authors=["Jane Austen"])
    b = add(env, isbn13=ISBN)
    assert listed(env[0]) == [b, a]


def test_two_copies_without_an_isbn_have_editions_of_their_own(env):
    a = add(env, publisher="Gollancz", publication_year=1984)
    b = add(env, title="DUNE.", authors=["frank herbert"], publisher="Gollancz")     # typed a bit differently
    assert env[0].execute("SELECT count(*) FROM edition").fetchone()[0] == 2
    assert listed(env[0]) == [b, a]


def test_one_copy_with_an_isbn_and_one_without(env):
    a, b = add(env, isbn13=ISBN, publisher="Ace", pages=600), add(env, publisher="Ace")
    assert listed(env[0]) == [b, a]


@pytest.mark.parametrize("first, second", [
    (dict(isbn13=ISBN), dict(isbn13=OTHER_ISBN)),
    (dict(publication_year=1984), dict(publication_year=2015)),
    (dict(format="hardback"), dict(format="paperback")),
    (dict(language="eng"), dict(language="por")),
    (dict(story_series="Dune", story_number="1"), dict(story_series="Dune", story_number="2")),
    (dict(authors=["Frank Herbert"]), dict(authors=["Someone Else"])),
    (dict(authors=["Frank Herbert"]), dict(authors=[])),
    (dict(title="Dune"), dict(title="Dune Messiah")),
])
def test_different_books_and_editions_are_not_duplicates(env, first, second):
    add(env, **first)
    add(env, **second)
    assert listed(env[0]) == []


def test_two_editions_sharing_an_isbn(env):
    """The City and the Stars: one numbered 39 in SF Masterworks, the other not."""
    book = dict(isbn13=ISBN, publisher="Gollancz", publisher_series="SF Masterworks")
    add(env, **book, publisher_number="39")
    b = add(env, new_edition=True, **book)
    assert listed(env[0]) == []
    c = add(env, **book)                                         # a second copy of the unnumbered one
    assert listed(env[0]) == [c, b]


def test_gone_deleted_and_lent_books(env):
    add(env, isbn13=ISBN, status="gone")
    b = add(env, isbn13=ISBN)
    assert listed(env[0]) == []
    c = add(env, isbn13=ISBN, lent_to="Ana")
    assert listed(env[0]) == [c, b]
    trash.move(env[0], c)
    assert listed(env[0]) == []
    trash.restore(env[0], c)
    assert listed(env[0]) == [c, b]


def test_copies_stay_side_by_side_in_every_order(env):
    emma = dict(title="Emma", authors=["Jane Austen"])
    a, b, c, d = add(env), add(env, **emma), add(env), add(env, **emma)
    e = add(env)
    assert listed(env[0]) == [e, c, a, d, b]
    assert listed(env[0], sort="title") == [a, c, e, b, d]
    assert listed(env[0], sort="author") == [b, d, a, c, e]
    assert listed(env[0], q="emma") == [d, b]


def test_a_place_filter_still_knows_about_copies_elsewhere(env):
    a = add(env, place="Glasgow")
    add(env, place="Coimbra")
    assert listed(env[0], place="Glasgow") == [a]


def test_pages(env):
    c = create_app(env[2]).test_client()
    add(env)
    assert '<option value="duplicates" >Duplicates</option>' in c.get("/").get_data(as_text=True)
    assert "No duplicates found." in c.get("/?show=duplicates").get_data(as_text=True)
    add(env)
    page = c.get("/?show=duplicates").get_data(as_text=True)
    assert "2 of 2 books" in page and "Showing: Duplicates" in page and "side by side" in page
    book = c.get("/book/B000002?show=duplicates").get_data(as_text=True)
    assert "1 of 2" in book and "/book/B000001?show=duplicates" in book
    assert c.get("/export/download?show=duplicates").get_data(as_text=True).count("Dune") == 2


def test_a_books_page_links_to_its_other_copies(env):
    c = create_app(env[2]).test_client()
    page = lambda code, args="": c.get(f"/book/{code}{args}").get_data(as_text=True)
    a = add(env, isbn13=ISBN, place="Glasgow", location="Study")
    other_edition = add(env, isbn13=OTHER_ISBN)
    assert "of this book:" not in page(a) + page(other_edition)
    b = add(env, isbn13=ISBN)
    assert "There is another copy of this book:" in page(a) and f'<a href="/book/{b}">{b}</a>' in page(a)
    assert f'<a href="/book/{a}">{a}</a> (Glasgow › Study)' in page(b)
    assert f'<a href="/book/{a}?show=duplicates">{a}</a>' in page(b, "?show=duplicates")     # stays in the list
    assert "of this book:" not in page(other_edition)
    gone = add(env, isbn13=ISBN, status="gone")
    d = add(env, isbn13=ISBN)
    assert "There are 2 other copies of this book:" in page(a) and d in page(a) and gone not in page(a)
    assert "of this book:" not in page(gone)
