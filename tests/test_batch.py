"""Editing series (rename, merge, change kind) and editing several books at once."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db
from shelfmark.core.catalogue import (BatchChange, BookInput, batch_update, edit_series, get_series,
                                      list_books, list_series, load_book, save_book)
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def sid(conn, name):
    return conn.execute("SELECT series_id FROM series WHERE name = ?", (name,)).fetchone()[0]


def malazan(conn, paths):
    a = save_book(conn, paths, BookInput(title="Gardens of the Moon", story_series="Malazan Book of the Fallen",
                                         story_number="1"))
    b = save_book(conn, paths, BookInput(title="Deadhouse Gates", story_series="Malazan Book of the Falen",
                                         story_number="2"))
    return a, b


# ---------------------------------------------------------------- series

def test_rename_series(env):
    conn, paths = env
    a, _ = malazan(conn, paths)
    edit_series(conn, sid(conn, "Malazan Book of the Fallen"), "Malazan", "narrative")
    assert load_book(conn, a)["story_series"] == "Malazan"


def test_merge_misspelled_series_keeps_numbers(env):
    conn, paths = env
    a, b = malazan(conn, paths)
    typo = sid(conn, "Malazan Book of the Falen")
    kept = edit_series(conn, typo, "Malazan Book of the Fallen", "narrative")
    assert kept == sid(conn, "Malazan Book of the Fallen") != typo
    assert get_series(conn, typo) is None
    assert [(s["name"], s["copies"]) for s in list_series(conn)] == [("Malazan Book of the Fallen", 2)]
    assert [b["series_position"] for b in list_books(conn, series="Malazan Book of the Fallen")] == ["1", "2"]


def test_change_kind_both_ways(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Dune", story_series="SF Masterworks", story_number="7"))
    s = sid(conn, "SF Masterworks")
    edit_series(conn, s, "SF Masterworks", "publisher")
    data = load_book(conn, code)
    assert (data["publisher_series"], data["publisher_number"], data["story_series"]) == ("SF Masterworks", "7", None)
    assert conn.execute("SELECT count(*) FROM series_entry WHERE work_id IS NOT NULL").fetchone()[0] == 0
    edit_series(conn, s, "SF Masterworks", "narrative")
    assert load_book(conn, code)["story_series"] == "SF Masterworks"
    assert conn.execute("SELECT count(*) FROM series_entry").fetchone()[0] == 1


def test_empty_series_name_refused(env):
    conn, paths = env
    malazan(conn, paths)
    with pytest.raises(ValueError):
        edit_series(conn, sid(conn, "Malazan Book of the Fallen"), " ", "narrative")


# ---------------------------------------------------------------- batch

def three_books(conn, paths):
    return [save_book(conn, paths, BookInput(title=t, location="Living room", story_series=s, story_number=p))
            for t, s, p in [("Leviathan Wakes", "The Expanse", "1"), ("Caliban's War", "Expanse", "2"),
                            ("Dune", None, None)]]


def test_batch_location_only_touches_selected(env):
    conn, paths = env
    a, b, c = three_books(conn, paths)
    assert batch_update(conn, [a, b], BatchChange(location="Study, shelf 3")) == 2
    assert [load_book(conn, x)["location"] for x in (a, b, c)] == ["Study, shelf 3", "Study, shelf 3", "Living room"]
    assert load_book(conn, a)["story_series"] == "The Expanse"      # untouched


def test_batch_move_to_series_keeps_numbers_and_tidies(env):
    conn, paths = env
    a, b, c = three_books(conn, paths)
    batch_update(conn, [b], BatchChange(series_name="The Expanse"))
    assert [s["name"] for s in list_series(conn)] == ["The Expanse"]          # "Expanse" is gone
    assert [x["series_position"] for x in list_books(conn, series="The Expanse")] == ["1", "2"]


def test_batch_remove_from_series(env):
    conn, paths = env
    a, b, c = three_books(conn, paths)
    batch_update(conn, [a, b], BatchChange(remove_from_series=True))
    assert list_series(conn) == []
    assert load_book(conn, a)["story_series"] is None


def test_batch_status_and_publisher(env):
    conn, paths = env
    a, b, c = three_books(conn, paths)
    batch_update(conn, [a, c], BatchChange(status="lent", publisher="Orbit"))
    assert [load_book(conn, x)["status"] for x in (a, b, c)] == ["lent", "owned", "lent"]
    assert load_book(conn, c)["publisher"] == "Orbit"
    rule = conn.execute("SELECT rule FROM field_provenance WHERE field = 'publisher'").fetchall()
    assert [r[0] for r in rule] == ["manual", "manual"]
    with pytest.raises(ValueError):
        batch_update(conn, [a], BatchChange(status="stolen"))


def test_batch_unknown_codes_ignored(env):
    conn, paths = env
    a, *_ = three_books(conn, paths)
    assert batch_update(conn, [a, "B999999"], BatchChange(location="Box 1")) == 1
    assert batch_update(conn, [], BatchChange(location="Box 1")) == 0


# ---------------------------------------------------------------- pages

@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path)
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    codes = three_books(conn, paths)
    conn.close()
    return app.test_client(), codes, paths


def test_library_has_select_mode(client):
    c, codes, _ = client
    page = c.get("/").get_data(as_text=True)
    assert 'id="select-toggle"' in page and 'action="/batch"' in page
    assert f'name="code" value="{codes[0]}"' in page


def test_batch_page_and_apply(client):
    c, (a, b, cc), paths = client
    page = c.get(f"/batch?code={a}&code={b}&back=/?q=expanse").get_data(as_text=True)
    assert "Edit 2 books" in page and "Leviathan Wakes" in page
    r = c.post("/batch", data={"code": [a, b], "location": "Study", "back": "/?q=expanse"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/?q=expanse")
    conn = db.connect(paths.db)
    assert load_book(conn, a)["location"] == "Study" and load_book(conn, cc)["location"] == "Living room"


def test_batch_nothing_filled_or_nothing_selected(client):
    c, (a, *_), _ = client
    r = c.post("/batch", data={"code": [a]})
    assert "Nothing to change" in r.get_data(as_text=True)
    assert c.get("/batch").status_code == 302


def test_series_edit_page_merges(client):
    c, (a, b, _), paths = client
    conn = db.connect(paths.db)
    typo = sid(conn, "Expanse")
    assert f"/series/{typo}/edit" in c.get("/series").get_data(as_text=True)
    r = c.post(f"/series/{typo}/edit", data={"name": "The Expanse", "kind": "narrative"}, follow_redirects=True)
    assert "Merged into The Expanse." in r.get_data(as_text=True)
    assert [s["name"] for s in list_series(conn)] == ["The Expanse"]
    assert c.get("/series/9999/edit").status_code == 404
