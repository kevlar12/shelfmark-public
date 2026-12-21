"""Previous and next on book pages follow the list the book was opened from."""

import re

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db
from shelfmark.core.catalogue import BookInput, SetInput, save_book, save_set
from shelfmark.web import create_app


@pytest.fixture
def site(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    codes = {}
    for title, author, series, n in [("Gardens of the Moon", "Steven Erikson", "Malazan", "1"),
                                     ("Deadhouse Gates", "Steven Erikson", "Malazan", "2"),
                                     ("Anathem", "Neal Stephenson", None, None),
                                     ("Memories of Ice", "Steven Erikson", "Malazan", "3")]:
        codes[title] = save_book(conn, paths, BookInput(title=title, authors=[author], story_series=series,
                                                        story_number=n, translators=["Ana"] if n == "2" else []))
    set_code = save_set(conn, paths, SetInput(title="Malazan box"),
                        members=[codes["Memories of Ice"], codes["Gardens of the Moon"]])
    yield create_app(tmp_path).test_client(), conn, codes, set_code
    conn.close()


def arrows(page):
    find = lambda rel: (re.search(rf'href="/book/(B\d+)[^"]*" rel="{rel}"', page) or [None, None])[1]
    where = re.search(r'(\d+) of (\d+)</span>', page)
    return find("prev"), find("next"), where.groups() if where else None


def test_recent_order_by_default(site):
    c, _, codes, _ = site
    page = c.get(f"/book/{codes['Deadhouse Gates']}").get_data(as_text=True)
    assert arrows(page) == (codes["Anathem"], codes["Gardens of the Moon"], ("3", "4"))


def test_title_order_is_kept_from_the_library(site):
    c, _, codes, _ = site
    library = c.get("/?sort=title").get_data(as_text=True)
    assert f'/book/{codes["Anathem"]}?sort=title' in library
    page = c.get(f"/book/{codes['Deadhouse Gates']}?sort=title").get_data(as_text=True)
    prev, nxt, where = arrows(page)
    assert (prev, nxt, where) == (codes["Anathem"], codes["Gardens of the Moon"], ("2", "4"))
    assert f'/book/{nxt}?sort=title' in page            # the next link keeps the order


def test_series_filter_moves_in_series_order(site):
    c, _, codes, _ = site
    page = c.get(f"/book/{codes['Deadhouse Gates']}?series=Malazan").get_data(as_text=True)
    assert arrows(page) == (codes["Gardens of the Moon"], codes["Memories of Ice"], ("2", "3"))
    assert ">Malazan</a>" in page                      # back to the list it came from


def test_set_and_person_lists(site):
    c, conn, codes, set_code = site
    page = c.get(f"/book/{codes['Gardens of the Moon']}?set={set_code}").get_data(as_text=True)
    assert arrows(page) == (codes["Memories of Ice"], None, ("2", "2"))
    erikson = conn.execute("SELECT contributor_id FROM contributor WHERE name = 'Steven Erikson'").fetchone()[0]
    person = c.get(f"/people/{erikson}").get_data(as_text=True)
    assert f"person={erikson}&amp;role=author" in person
    page = c.get(f"/book/{codes['Anathem']}?person={erikson}&role=author").get_data(as_text=True)
    assert arrows(page)[2] is None                     # not in that list: no arrows, no position
    ana = conn.execute("SELECT contributor_id FROM contributor WHERE name = 'Ana'").fetchone()[0]
    page = c.get(f"/book/{codes['Deadhouse Gates']}?person={ana}&role=translator").get_data(as_text=True)
    assert arrows(page) == (None, None, ("1", "1"))


def test_photo_viewer_is_on_book_pages(site):
    c, _, codes, _ = site
    assert 'id="viewer"' in c.get(f"/book/{codes['Anathem']}").get_data(as_text=True)
