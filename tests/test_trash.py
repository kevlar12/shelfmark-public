"""The recycle bin: deleting, restoring exactly what was there, and removing for good."""

import io
import json

import pytest
from PIL import Image

from shelfmark.config import get_paths
from shelfmark.core import blurbs, db, people, trash
from shelfmark.core.catalogue import (BookInput, SetInput, Upload, book_input_from, list_authors,
                                      list_books, list_series, load_book, load_set, prune_orphans, save_book,
                                      save_set, update_book)
from shelfmark.web import create_app

ISBN = "9780575094185"


def jpeg(colour="navy") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 90), colour).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def full_book(conn, paths, **extra):
    values = dict(title="Ubik", subtitle="A novel", authors=["Philip K. Dick"], translators=["T"], isbn13=ISBN,
                  isbn_method="barcode", story_series="Story", story_number="2", publisher_series="SF Masterworks",
                  publisher_number="26", publisher="Gollancz", language="eng", synopsis="Half-life.", about="Blurb",
                  place="Home", location="Study", notes="From Ana", price_paid=4.5, signed=True, read=True,
                  status="lent", lent_to="Rui", lent_since="2026-12")
    values.update(extra)
    return save_book(conn, paths, BookInput(**values), {"front": Upload(jpeg()), "back": Upload(jpeg("red"))})


def dump(conn):
    """Every row that belongs to books, without image ids (they may change)."""
    tables = ("copy", "edition", "work", "contributor", "work_contributor", "edition_contributor", "series",
              "series_entry", "work_synopsis", "field_provenance", "isbn_capture", "box_set")
    out = {t: sorted(map(repr, map(dict, conn.execute(f"SELECT * FROM {t}")))) for t in tables}
    out["image"] = sorted(repr({k: v for k, v in dict(r).items() if k != "image_id"})
                          for r in conn.execute("SELECT * FROM image"))
    return out


def test_restoring_brings_back_every_row_and_photo(env):
    conn, paths = env
    code = full_book(conn, paths)
    save_set(conn, paths, SetInput(title="Box"), members=[code])
    before, book = dump(conn), load_book(conn, code)
    assert trash.move(conn, code) == "Ubik"
    prune_orphans(conn)                                   # as every save does
    assert load_book(conn, code) is None and trash.count(conn) == 1
    assert (paths.images / code / "front.jpg").exists()
    assert trash.restore(conn, code) == "Ubik"
    assert dump(conn) == before and load_book(conn, code) == book
    assert trash.count(conn) == 0


def test_a_book_in_the_bin_is_out_of_every_list(env):
    conn, paths = env
    code = full_book(conn, paths)
    author = list_authors(conn)[0]["contributor_id"]
    conn.execute("INSERT INTO source_record (source, query_isbn13, found, raw_json) VALUES ('googlebooks', ?, 1, ?)",
                 (ISBN, json.dumps({"description": "x"})))
    conn.execute("UPDATE edition SET about = NULL")
    conn.commit()
    assert blurbs.maybe_count(conn) == 1
    trash.move(conn, code)
    assert list_books(conn) == [] and list_authors(conn) == [] and list_series(conn) == []
    assert people.page(conn, author)["books"] == {} and blurbs.maybe_count(conn) == 0


def test_new_books_do_not_take_the_code_of_one_in_the_bin(env):
    conn, paths = env
    first, last = full_book(conn, paths), save_book(conn, paths, BookInput(title="Last"))
    trash.move(conn, last)
    new = save_book(conn, paths, BookInput(title="New"), {"front": Upload(jpeg())})
    assert (last, new) == ("B000002", "B000003")
    trash.restore(conn, last)
    assert [b["copy_code"] for b in list_books(conn)] == [new, last, first]


def test_restoring_after_the_same_isbn_was_added_again(env):
    conn, paths = env
    old = full_book(conn, paths)
    trash.move(conn, old)
    new = full_book(conn, paths)
    trash.restore(conn, old)
    assert conn.execute("SELECT count(*) FROM edition").fetchone()[0] == 1
    assert {b["copy_code"] for b in list_books(conn)} == {old, new}


def test_restoring_into_a_set_that_changed(env):
    conn, paths = env
    a, b, c = (save_book(conn, paths, BookInput(title=t, location="Own shelf")) for t in "ABC")
    box = save_set(conn, paths, SetInput(title="Box", place="Home", location="Hall"), members=[a, b])
    trash.move(conn, a)
    conn.execute("UPDATE copy SET set_position = 1 WHERE copy_code = ?", (b,))
    conn.commit()
    trash.restore(conn, a)                                 # its position was taken: goes last
    assert [x["copy_code"] for x in load_set(conn, box)["books"]] == [b, a]

    trash.move(conn, a)
    conn.execute("UPDATE box_set SET created_at = '2020-01-01 00:00:00'")
    conn.execute("UPDATE trash SET data_json = replace(data_json, '\"created_at\": \"' || "
                 "json_extract(data_json, '$.set.created_at') || '\", \"place\"', '\"created_at\": \"2020-01-01 00:00:00\", \"place\"')")
    conn.commit()
    trash.move_set(conn, box)
    trash.purge_sets(conn, paths, [box])
    assert save_set(conn, paths, SetInput(title="Another"), members=[c]) == box     # same id, another set
    trash.restore(conn, a)
    book = load_book(conn, a)
    assert (book["set_code"], book["place"], book["location"]) == (None, "Home", "Hall")


def test_purge_removes_everything_it_used(env):
    conn, paths = env
    code, other = full_book(conn, paths), save_book(conn, paths, BookInput(title="Other"))
    assert trash.purge(conn, paths, [code, other]) == 0     # not in the bin: left alone
    trash.move(conn, code)
    assert trash.purge(conn, paths, [code]) == 1
    assert not (paths.images / code).exists()
    assert [r[0] for r in conn.execute("SELECT title FROM edition")] == ["Other"]
    assert conn.execute("SELECT count(*) FROM contributor").fetchone()[0] == 0
    with pytest.raises(KeyError):
        trash.restore(conn, code)


def test_expires_after_30_days(env):
    conn, paths = env
    old, recent = full_book(conn, paths), save_book(conn, paths, BookInput(title="Recent"))
    for code, days in ((old, 30), (recent, 29)):
        trash.move(conn, code)
        conn.execute("UPDATE trash SET deleted_at = datetime('now', ?) WHERE copy_code = ?", (f"-{days} days", code))
    conn.commit()
    assert trash.purge_expired(conn, paths) == 1
    assert [(i["copy_code"], i["days_left"]) for i in trash.items(conn)] == [(recent, 1)]
    assert not (paths.images / old).exists()


def test_restart_keeps_the_bin_and_clears_what_expired(env, tmp_path):
    conn, paths = env
    code = full_book(conn, paths)
    trash.move(conn, code)
    create_app(tmp_path, lookup_client=object())
    assert trash.count(conn) == 1 and conn.execute("SELECT count(*) FROM edition").fetchone()[0] == 1
    conn.execute("UPDATE trash SET deleted_at = datetime('now', '-31 days')")
    conn.commit()
    create_app(tmp_path, lookup_client=object())
    assert trash.count(conn) == 0 and conn.execute("SELECT count(*) FROM edition").fetchone()[0] == 0


def test_an_older_catalogue_gets_the_bin(tmp_path, monkeypatch):
    """A catalogue from 0.3.0 (schema 11), with a book in it, is upgraded and can use the bin."""
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    every = db.available_migrations()
    conn = db.connect(paths.db)
    monkeypatch.setattr(db, "available_migrations", lambda: every[:11])
    db.migrate(conn)
    conn.executescript("INSERT INTO work (title) VALUES ('Old'); INSERT INTO edition (work_id, title) VALUES (1, 'Old');"
                       "INSERT INTO copy (copy_code, edition_id) VALUES ('B000001', 1);")
    monkeypatch.setattr(db, "available_migrations", lambda: every)
    assert db.migrate(conn)[0] == "0012_trash.sql"
    trash.move(conn, "B000001")
    trash.restore(conn, "B000001")
    assert load_book(conn, "B000001")["title"] == "Old"


def test_isbn_already_used_says_where(env):
    conn, paths = env
    code, other = full_book(conn, paths), save_book(conn, paths, BookInput(title="Other"))
    data = {**load_book(conn, other), "isbn13": ISBN}
    with pytest.raises(ValueError, match="already belongs to “Ubik” \\(B000001\\)"):
        update_book(conn, paths, other, book_input_from(data))
    trash.move(conn, code)
    with pytest.raises(ValueError, match="in the recycle bin"):
        update_book(conn, paths, other, book_input_from(data))
    trash.purge(conn, paths, [code])
    update_book(conn, paths, other, book_input_from(data))
    assert load_book(conn, other)["isbn13"] == ISBN


def test_pages(env, tmp_path):
    conn, paths = env
    code = full_book(conn, paths, title="<b>Ubik</b>")
    client = create_app(tmp_path, lookup_client=object()).test_client()
    get = lambda url: client.get(url).get_data(as_text=True)
    assert "Recycle bin" not in get("/") and "The recycle bin is empty" in get("/bin")
    page = get(f"/book/{code}")
    assert f'data-confirm="Move “&lt;b&gt;Ubik&lt;/b&gt;” ({code}) to the recycle bin? You can restore it for 30 days."' in page

    page = client.post(f"/book/{code}/delete", follow_redirects=True).get_data(as_text=True)
    assert 'to the <a href="/bin">recycle bin</a>' in page and "<b>Ubik" not in page and "Recycle bin (1)" in page
    page = get("/bin")
    assert "&lt;b&gt;Ubik" in page and "Philip K. Dick" in page and "30 days left" in page
    assert f"/images/{code}/front.thumb.jpg" in page and client.get(f"/images/{code}/front.thumb.jpg").status_code == 200

    r = client.post(f"/bin/{code}/restore")
    assert r.headers["Location"].endswith(f"/book/{code}") and "Ubik" in get(f"/book/{code}")

    client.post(f"/book/{code}/delete")
    assert "Deleted 1 book for good" in client.post("/bin/delete", data={"code": code}, follow_redirects=True).get_data(as_text=True)
    for url in (f"/book/{code}/delete", f"/bin/{code}/restore"):
        assert client.post(url).status_code == 404


def test_edit_form_keeps_what_was_typed_when_the_isbn_is_taken(env, tmp_path):
    conn, paths = env
    full_book(conn, paths)
    other = save_book(conn, paths, BookInput(title="Other"), {"front": Upload(jpeg())})
    client = create_app(tmp_path, lookup_client=object()).test_client()
    r = client.post(f"/book/{other}/edit", data={"title": "Changed", "authors": "One\nTwo", "isbn13": ISBN, "status": "owned"})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "Not saved. ISBN" in page and 'value="Changed"' in page
    assert "One\nTwo" in page and f"/images/{other}/front.thumb.jpg" in page
    assert load_book(conn, other)["title"] == "Other"


def test_deleting_and_restoring_several(env, tmp_path):
    conn, paths = env
    a, b, c = (save_book(conn, paths, BookInput(title=t)) for t in "ABC")
    box = save_set(conn, paths, SetInput(title="Box"), members=[a, b])
    client = create_app(tmp_path, lookup_client=object()).test_client()
    post = lambda url, *codes, **data: client.post(url, data={"code": list(codes), **data}, follow_redirects=True).get_data(as_text=True)
    assert 'id="select-delete"' in client.get("/").get_data(as_text=True)

    page = post("/delete-selected", a, b, a, "B999999")      # twice, and one that isn't there
    assert 'Moved 2 books to the <a href="/bin">recycle bin</a>. You can restore them' in page
    assert [x["copy_code"] for x in list_books(conn)] == [c]
    assert "Restore all 2" in client.get("/bin").get_data(as_text=True)
    assert "Restored 2 books." in post("/bin/restore", a, b)
    assert [x["copy_code"] for x in load_set(conn, box)["books"]] == [a, b]

    assert "Moved “C” to the" in post("/delete-selected", c) and "Restore all" not in client.get("/bin").get_data(as_text=True)
    assert "No books selected." in post("/delete-selected") and "Nothing to restore." in post("/bin/restore")
    for back, to in (("/?q=x", "/?q=x"), ("//evil.example", "/"), ("https://evil.example", "/")):
        assert client.post("/delete-selected", data={"back": back}).headers["Location"] == to
    assert client.get("/delete-selected").status_code == 405


# ---------------------------------------------------------------- box sets

def boxed(conn, paths, **extra):
    """A set of three books, each with a shelf of its own from before."""
    books = [save_book(conn, paths, BookInput(title=t, place="Old", location=f"Shelf {t}")) for t in "ABC"]
    box = save_set(conn, paths, SetInput(**{"title": "Box", "isbn13": ISBN, "notes": "Gift", "location": "Hall", **extra}),
                   {"front": Upload(jpeg()), "spine": Upload(jpeg("red"))}, books)
    return box, books


def members(conn, box):
    return [(b["copy_code"], b["set_position"]) for b in load_set(conn, box)["books"]]


def test_restoring_a_set_brings_back_every_row_and_photo(env):
    conn, paths = env
    box, (a, b, c) = boxed(conn, paths)
    before = dump(conn)
    assert trash.move_set(conn, box) == "Box"
    assert load_set(conn, box) is None and trash.count(conn) == 1
    assert (paths.images / box / "front.jpg").exists()
    book = load_book(conn, a)
    assert (book["set_code"], book["place"], book["location"]) == (None, "Old", "Hall")
    assert trash.restore_set(conn, box) == "Box"
    assert dump(conn) == before and trash.count(conn) == 0
    with pytest.raises(KeyError):
        trash.restore_set(conn, box)
    with pytest.raises(KeyError):
        trash.move_set(conn, "S0099")


def test_restoring_a_set_leaves_books_that_moved_on(env):
    conn, paths = env
    box, (a, b, c) = boxed(conn, paths)
    trash.move_set(conn, box)
    other = save_set(conn, paths, SetInput(title="Other"), members=[a])
    assert other == "S0002"                                       # the code in the bin is not given away
    conn.execute("UPDATE copy SET location = 'New shelf' WHERE copy_code = ?", (b,))
    conn.commit()
    trash.move(conn, c)
    trash.purge(conn, paths, [c])
    new = save_book(conn, paths, BookInput(title="New"))
    assert new == c                                               # the code of a book gone for good
    conn.execute("UPDATE copy SET created_at = '2040-01-01 00:00:00' WHERE copy_code = ?", (new,))
    conn.commit()
    trash.restore_set(conn, box)
    assert members(conn, box) == [(b, 2)] and [x for x, _ in members(conn, other)] == [a]
    assert conn.execute("SELECT location FROM copy WHERE copy_code = ?", (b,)).fetchone()[0] == "New shelf"


@pytest.mark.parametrize("set_first_in", [True, False])
@pytest.mark.parametrize("set_first_out", [True, False])
def test_a_set_and_its_book_both_deleted_in_any_order(env, set_first_in, set_first_out):
    conn, paths = env
    box, (a, b, c) = boxed(conn, paths)
    before = dump(conn)
    steps = [lambda: trash.move_set(conn, box), lambda: trash.move(conn, b)]
    for step in steps if set_first_in else steps[::-1]:
        step()
    steps = [lambda: trash.restore_set(conn, box), lambda: trash.restore(conn, b)]
    for step in steps if set_first_out else steps[::-1]:
        step()
    assert members(conn, box) == [(a, 1), (b, 2), (c, 3)]
    assert dump(conn) == before and trash.count(conn) == 0


def test_sets_expire_and_are_removed_for_good(env):
    conn, paths = env
    box, books = boxed(conn, paths)
    trash.move_set(conn, box)
    conn.execute("UPDATE trash_set SET deleted_at = datetime('now', '-29 days')")
    conn.commit()
    assert trash.purge_expired(conn, paths) == 0 and trash.sets(conn)[0]["days_left"] == 1
    conn.execute("UPDATE trash_set SET deleted_at = datetime('now', '-30 days')")
    conn.commit()
    assert trash.purge_expired(conn, paths) == 1 and trash.sets(conn) == []
    assert not (paths.images / box).exists() and len(list_books(conn)) == 3


def test_sets_on_the_bin_page(env, tmp_path):
    conn, paths = env
    box, (a, b, c) = boxed(conn, paths)
    client = create_app(tmp_path, lookup_client=object()).test_client()
    post = lambda url, **data: client.post(url, data=data, follow_redirects=True).get_data(as_text=True)
    page = post(f"/set/{box}/delete")
    assert "Moved the box set “Box” to the" in page and "still in the library" in page
    assert "Recycle bin (1)" in client.get("/").get_data(as_text=True)
    page = client.get("/bin").get_data(as_text=True)
    assert "Box set" in page and f"{box}/front.thumb.jpg" in page and "30 days left" in page and "Restore all" not in page
    assert client.get(f"/images/{box}/front.jpg").status_code == 200
    assert "Restored the box set “Box”." in post(f"/bin/set/{box}/restore") and len(members(conn, box)) == 3
    assert client.post(f"/bin/set/{box}/restore").status_code == 404

    post(f"/set/{box}/delete"), post(f"/book/{a}/delete")
    assert "Restore all 2" in client.get("/bin").get_data(as_text=True)
    assert "Restored 1 book and 1 box set." in post("/bin/restore", code=a, set=box) and len(members(conn, box)) == 3
    post(f"/set/{box}/delete")
    assert "Deleted 1 box set for good." in post("/bin/delete", set=box)
    assert "The recycle bin is empty." in client.get("/bin").get_data(as_text=True) and len(list_books(conn)) == 3
