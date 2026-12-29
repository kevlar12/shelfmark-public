"""The collectible flag: a tick box on each copy, also set for several books at once."""

import json
import sqlite3

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, export, trash
from shelfmark.core.catalogue import (BatchChange, BookInput, batch_update, list_books, load_book, save_book)
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths, tmp_path
    conn.close()


def marked(conn):
    return sorted(b["title"] for b in list_books(conn, show="collectible"))


def test_flag_belongs_to_the_copy_not_the_edition(env):
    conn, paths, _ = env
    a = save_book(conn, paths, BookInput(title="Dune", isbn13="9780441013593", collectible=True))
    b = save_book(conn, paths, BookInput(title="Dune", isbn13="9780441013593"))
    assert (load_book(conn, a)["collectible"], load_book(conn, b)["collectible"]) == (True, False)
    assert [x["copy_code"] for x in list_books(conn, show="collectible")] == [a]


def test_batch_marks_unmarks_and_otherwise_leaves_it(env):
    conn, paths, _ = env
    a, b, c = (save_book(conn, paths, BookInput(title=t, read=True)) for t in ("A one", "B two", "C three"))
    batch_update(conn, [a, b], BatchChange(collectible="yes"))
    assert marked(conn) == ["A one", "B two"]
    batch_update(conn, [a, b, c], BatchChange(location="Study"))        # not mentioned: unchanged
    assert marked(conn) == ["A one", "B two"]
    batch_update(conn, [a], BatchChange(collectible="no"))
    assert marked(conn) == ["B two"] and load_book(conn, a)["read"] is True
    with pytest.raises(ValueError):
        batch_update(conn, [a], BatchChange(collectible="maybe"))


def test_pages(env):
    conn, paths, data = env
    code = save_book(conn, paths, BookInput(title="Dune", location="Study", notes="Folio"))
    c = create_app(data).test_client()
    assert "· collectible" not in c.get("/").get_data(as_text=True)
    r = c.post(f"/book/{code}/collectible", data={"collectible": "1", "back": f"/book/{code}?sort=title"})
    assert r.headers["Location"].endswith(f"/book/{code}?sort=title")
    book = load_book(conn, code)
    assert (book["collectible"], book["location"], book["notes"]) == (True, "Study", "Folio")
    library = c.get("/?show=collectible").get_data(as_text=True)
    assert "· collectible" in library and "Showing: Collectibles" in library
    assert 'name="collectible" checked' in c.get(f"/book/{code}/edit").get_data(as_text=True)
    c.post(f"/book/{code}/edit", data={"title": "Dune", "collectible": "on"})
    assert load_book(conn, code)["collectible"] is True
    c.post(f"/book/{code}/edit", data={"title": "Dune"})                # unticked in the form
    assert load_book(conn, code)["collectible"] is False
    assert 'name="collectible"' in c.get(f"/batch?code={code}").get_data(as_text=True)
    c.post("/batch", data={"code": [code], "collectible": "yes"})       # the only field filled in
    assert load_book(conn, code)["collectible"] is True
    c.post(f"/book/{code}/collectible", data={"collectible": "0", "back": "https://example.com/"})
    assert load_book(conn, code)["collectible"] is False
    assert c.post("/book/B999999/collectible", data={"collectible": "1"}).status_code == 404


def test_export(env):
    conn, paths, _ = env
    code = save_book(conn, paths, BookInput(title="Dune", collectible=True))
    assert b"Collectible\r\nyes" in export.to_csv(export.rows(conn, [code]), ["collectible"])


def test_recycle_bin_keeps_it_and_accepts_books_deleted_before_it_existed(env):
    conn, paths, _ = env
    a = save_book(conn, paths, BookInput(title="Marked", collectible=True))
    b = save_book(conn, paths, BookInput(title="Old"))
    trash.move(conn, a)
    trash.move(conn, b)
    data = json.loads(conn.execute("SELECT data_json FROM trash WHERE copy_code = ?", (b,)).fetchone()[0])
    del data["copy"]["collectible"]                 # as saved by the version before
    with conn:
        conn.execute("UPDATE trash SET data_json = ? WHERE copy_code = ?", (json.dumps(data), b))
    trash.restore(conn, a)
    trash.restore(conn, b)
    assert load_book(conn, a)["collectible"] is True and load_book(conn, b)["collectible"] is False


def test_an_existing_catalogue_is_upgraded_with_nothing_marked(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "old.db")
    everything = db.available_migrations()
    monkeypatch.setattr(db, "available_migrations", lambda: [m for m in everything if m[0] < 13])
    db.migrate(conn)
    conn.execute("INSERT INTO work (title) VALUES ('Dune')")
    conn.execute("INSERT INTO edition (work_id, title) VALUES (1, 'Dune')")
    conn.execute("INSERT INTO copy (copy_code, edition_id, read) VALUES ('B000001', 1, 1)")
    conn.commit()
    monkeypatch.setattr(db, "available_migrations", lambda: everything)
    assert "0013_collectible.sql" in db.migrate(conn)
    assert tuple(conn.execute("SELECT read, collectible FROM copy").fetchone()) == (1, 0)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE copy SET collectible = 2")
    conn.close()
