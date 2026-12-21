"""The search boxes on the Series, Authors and Box sets pages."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db
from shelfmark.core.catalogue import BookInput, SetInput, list_authors, list_series, list_sets, save_book, save_set
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    save_book(conn, paths, BookInput(title="Odisseia", authors=["Homero"], story_series="Épicos gregos",
                                     publisher_series="Clássicos"))
    save_book(conn, paths, BookInput(title="Gardens of the Moon", authors=["Steven Erikson"],
                                     story_series="Malazan Book of the Fallen"))
    save_set(conn, paths, SetInput(title="Alan Lee slipcase", location="Study"))
    save_set(conn, paths, SetInput(title="Myths and tales", location="Attic"))
    conn.execute("INSERT INTO contributor_name (contributor_id, name, source) "
                 "SELECT contributor_id, 'Homer', 'wikidata' FROM contributor WHERE name = 'Homero'")
    conn.commit()
    yield conn, paths, tmp_path
    conn.close()


def test_series_ignore_case_and_accents(env):
    conn, _, _ = env
    assert [s["name"] for s in list_series(conn, "epicos")] == ["Épicos gregos"]
    assert [s["name"] for s in list_series(conn, "book fallen")] == ["Malazan Book of the Fallen"]
    assert len(list_series(conn, "")) == 3


def test_authors_match_other_names(env):
    conn, _, _ = env
    assert [a["name"] for a in list_authors(conn, "homer")] == ["Homero"]
    assert [a["name"] for a in list_authors(conn, "eriks")] == ["Steven Erikson"]
    assert list_authors(conn, "tolkien") == []


def test_sets_by_title_or_location(env):
    conn, _, _ = env
    assert [s["title"] for s in list_sets(conn, "attic")] == ["Myths and tales"]
    assert [s["title"] for s in list_sets(conn, "lee")] == ["Alan Lee slipcase"]
    assert [s["title"] for s in list_sets(conn, "S0001")] == ["Alan Lee slipcase"]


def test_pages_have_a_search_box_and_count(env):
    _, _, data = env
    c = create_app(data).test_client()
    for path in ("/series", "/authors", "/sets"):
        assert 'name="q"' in c.get(path).get_data(as_text=True)
    page = c.get("/authors?q=homer").get_data(as_text=True)
    assert "Homero" in page and "Erikson" not in page and "1 of 2" in page
    page = c.get("/series?q=zzz").get_data(as_text=True)
    assert "No series match." in page
    assert "ShelfMark" in c.get("/").get_data(as_text=True)
