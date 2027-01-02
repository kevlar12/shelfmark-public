"""Box sets, two series per book, and illustrators."""

import io

import pytest
from PIL import Image

from shelfmark.config import get_paths
from shelfmark.core import db, trash
from shelfmark.core.catalogue import (BatchChange, BookInput, SetInput, Upload, attach_to_set, batch_update,
                                      detach_from_set, edit_series, list_books, list_series,
                                      list_sets, load_book, load_set, reorder_set, save_book, save_set,
                                      update_set)
from shelfmark.web import create_app


def jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 90), "navy").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def tolkien(conn, paths):
    """The four books, as logged before box sets existed."""
    return [save_book(conn, paths, BookInput(title=t, authors=["J.R.R. Tolkien"], story_series=s,
                                             story_number=n, location="Hall"), {"front": Upload(jpeg())})
            for t, s, n in [("The Hobbit", None, None),
                            ("The Fellowship of the Ring", "The Lord of the Rings", "1"),
                            ("The Two Towers", "The Lord of the Rings", "2"),
                            ("The Return of the King", "The Lord of the Rings", "3")]]


# ---------------------------------------------------------------- upgrading

def test_upgrade_from_version_2_keeps_photos(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    conn.execute("PRAGMA foreign_keys = OFF")
    for version, _, sql in db.available_migrations():
        if version <= 2:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("PRAGMA foreign_keys = ON")
    with conn:
        work = conn.execute("INSERT INTO work (title) VALUES ('Dune')").lastrowid
        ed = conn.execute("INSERT INTO edition (work_id, title) VALUES (?, 'Dune')", (work,)).lastrowid
        copy = conn.execute("INSERT INTO copy (copy_code, edition_id) VALUES ('B000001', ?)", (ed,)).lastrowid
        conn.execute("INSERT INTO image (copy_id, view, path, sha256) VALUES (?, 'front', 'B000001/front.jpg', 'x')",
                     (copy,))
    assert db.migrate(conn) == ["0003_box_sets.sql", "0004_nls_source.sql", "0005_porbase_source.sql", "0006_people_authority.sql",
                                   "0007_synopsis_and_about.sql", "0008_place_loans_read.sql",
                                   "0009_work_wikidata.sql", "0010_edition_wikidata.sql",
                                   "0011_sort_title.sql", "0012_trash.sql", "0013_collectible.sql",
                                   "0014_shared_isbn.sql", "0015_wishlist.sql",
                                   "0016_trash_sets.sql", "0017_wish_sets.sql"]
    assert [tuple(r) for r in conn.execute("SELECT copy_id, set_id, view, path FROM image")] == \
        [(copy, None, "front", "B000001/front.jpg")]
    assert load_book(conn, "B000001")["photos"] == {"front": "B000001/front.jpg"}


# ---------------------------------------------------------------- two series, illustrators

def test_book_in_story_and_publisher_series(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="The Two Towers", story_series="The Lord of the Rings",
                                            story_number="2", publisher_series="Alan Lee illustrated",
                                            publisher_number="3"))
    data = load_book(conn, code)
    assert (data["story_series"], data["story_number"]) == ("The Lord of the Rings", "2")
    assert (data["publisher_series"], data["publisher_number"]) == ("Alan Lee illustrated", "3")
    assert {s["name"]: s["kind"] for s in list_series(conn)} == \
        {"The Lord of the Rings": "narrative", "Alan Lee illustrated": "publisher"}
    # the card shows the story series; both filters find it
    assert list_books(conn)[0]["series_name"] == "The Lord of the Rings"
    assert len(list_books(conn, series="Alan Lee illustrated")) == 1


def test_clearing_one_series_keeps_the_other(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Dune", story_series="Dune", story_number="1",
                                            publisher_series="SF Masterworks"))
    data = load_book(conn, code)
    data["publisher_series"] = None
    from shelfmark.core.catalogue import book_input_from, update_book
    update_book(conn, paths, code, book_input_from(data))
    assert load_book(conn, code)["story_series"] == "Dune"
    assert [s["name"] for s in list_series(conn)] == ["Dune"]


def test_neither_series_is_needed(env):
    conn, paths = env
    data = load_book(conn, save_book(conn, paths, BookInput(title="Standalone")))
    assert data["story_series"] is None and data["publisher_series"] is None


def test_series_kind_change_refused_when_a_book_has_both(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Dune", story_series="Dune", publisher_series="SF Masterworks"))
    sid = conn.execute("SELECT series_id FROM series WHERE name = 'SF Masterworks'").fetchone()[0]
    with pytest.raises(ValueError, match="already have a story series"):
        edit_series(conn, sid, "SF Masterworks", "narrative")


def test_illustrators(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="The Hobbit", authors=["J.R.R. Tolkien"],
                                            illustrators=["Alan Lee"]))
    assert load_book(conn, code)["illustrators"] == ["Alan Lee"]


# ---------------------------------------------------------------- box sets

def test_set_with_existing_books_in_order(env):
    conn, paths = env
    hobbit, fotr, tt, rotk = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Alan Lee slipcase", isbn13="9780007525546", location="Study"),
                    {"front": Upload(jpeg())}, [hobbit, fotr, tt, rotk])
    assert code == "S0001"
    box = load_set(conn, code)
    assert [(b["copy_code"], b["set_position"]) for b in box["books"]] == \
        [(hobbit, 1), (fotr, 2), (tt, 3), (rotk, 4)]
    assert box["photos"] == {"front": "S0001/front.jpg"}
    assert (paths.images / "S0001" / "front.jpg").exists()
    # each book still has its own photo, and knows its set
    data = load_book(conn, tt)
    assert data["photos"] == {"front": f"{tt}/front.jpg"}
    assert (data["set_code"], data["set_title"], data["set_position"], data["set_size"]) == \
        ("S0001", "Alan Lee slipcase", 3, 4)
    assert data["story_series"] == "The Lord of the Rings"       # series and set side by side


def test_set_location_is_the_books_location(env):
    conn, paths = env
    hobbit, *_ = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Set", location="Study"), members=[hobbit])
    assert load_book(conn, hobbit)["location"] == "Study"
    assert [b["title"] for b in list_books(conn, location="Study")] == ["The Hobbit"]
    assert "The Hobbit" not in [b["title"] for b in list_books(conn, location="Hall")]
    update_set(conn, paths, code, SetInput(title="Set", location="Attic"))
    assert load_book(conn, hobbit)["location"] == "Attic"
    # a set with no location leaves each book's own
    update_set(conn, paths, code, SetInput(title="Set"))
    assert load_book(conn, hobbit)["location"] == "Hall"


def test_empty_set_then_attach_later(env):
    conn, paths = env
    hobbit, fotr, *_ = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="The Old Myths"))
    assert load_set(conn, code)["books"] == []
    assert attach_to_set(conn, code, [fotr, hobbit, fotr, "B999999"]) == 2
    assert [b["copy_code"] for b in load_set(conn, code)["books"]] == [fotr, hobbit]
    reorder_set(conn, code, {hobbit: 1, fotr: 2})
    assert [b["copy_code"] for b in load_set(conn, code)["books"]] == [hobbit, fotr]
    assert list_sets(conn)[0]["books"] == 2


def test_new_book_logged_into_set_goes_last(env):
    conn, paths = env
    hobbit, *_ = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Set"), members=[hobbit])
    new = save_book(conn, paths, BookInput(title="Beowulf", set_code="S0001 · Set"))
    assert load_book(conn, new)["set_position"] == 2
    by_title = save_book(conn, paths, BookInput(title="Sellic Spell", set_code="Set"))
    assert load_book(conn, by_title)["set_code"] == code


def test_detach_and_delete_keep_books_and_location(env):
    conn, paths = env
    hobbit, fotr, *_ = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Set", location="Study"), {"front": Upload(jpeg())}, [hobbit, fotr])
    detach_from_set(conn, code, hobbit)
    assert load_book(conn, hobbit)["set_code"] is None
    assert load_book(conn, hobbit)["location"] == "Study"
    trash.move_set(conn, code)
    trash.purge_sets(conn, paths, [code])
    assert load_set(conn, code) is None and list_sets(conn) == []
    assert load_book(conn, fotr)["location"] == "Study"
    assert not (paths.images / code).exists()
    assert conn.execute("SELECT count(*) FROM image WHERE set_id IS NOT NULL").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM copy").fetchone()[0] == 4


def test_deleting_a_book_leaves_its_set(env):
    conn, paths = env
    hobbit, fotr, *_ = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Set"), members=[hobbit, fotr])
    trash.move(conn, hobbit)
    assert [b["copy_code"] for b in load_set(conn, code)["books"]] == [fotr]


def test_batch_put_in_set_and_take_out(env):
    conn, paths = env
    books = tolkien(conn, paths)
    code = save_set(conn, paths, SetInput(title="Alan Lee slipcase"))
    batch_update(conn, books, BatchChange(set_code=code))
    assert [b["set_position"] for b in load_set(conn, code)["books"]] == [1, 2, 3, 4]
    batch_update(conn, books[:2], BatchChange(remove_from_set=True))
    assert len(load_set(conn, code)["books"]) == 2
    with pytest.raises(ValueError):
        batch_update(conn, books, BatchChange(set_code="S9999"))


def test_batch_series_slots_are_separate(env):
    conn, paths = env
    hobbit, fotr, tt, rotk = tolkien(conn, paths)
    batch_update(conn, [fotr, tt, rotk], BatchChange(series_name="Alan Lee illustrated", series_kind="publisher"))
    data = load_book(conn, tt)
    assert data["story_series"] == "The Lord of the Rings" and data["story_number"] == "2"
    assert data["publisher_series"] == "Alan Lee illustrated"
    batch_update(conn, [tt], BatchChange(remove_from_series=True, series_kind="publisher"))
    assert load_book(conn, tt)["publisher_series"] is None
    assert load_book(conn, tt)["story_series"] == "The Lord of the Rings"


def test_search_finds_books_by_set_title(env):
    conn, paths = env
    hobbit, *_ = tolkien(conn, paths)
    save_set(conn, paths, SetInput(title="Alan Lee slipcase"), members=[hobbit])
    assert [b["title"] for b in list_books(conn, q="slipcase")] == ["The Hobbit"]


# ---------------------------------------------------------------- pages

@pytest.fixture
def web(tmp_path):
    app = create_app(tmp_path)
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    books = tolkien(conn, paths)
    conn.close()
    return app.test_client(), books, paths


def test_add_box_set_through_the_form(web):
    client, (hobbit, fotr, tt, rotk), paths = web
    assert 'name="is_set"' in client.get("/add").get_data(as_text=True)
    r = client.post("/add", data={"is_set": "1", "front": (io.BytesIO(jpeg()), "case.jpg")},
                    content_type="multipart/form-data")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "box set" in page and 'id="member-search"' in page
    assert '"code": "%s"' % hobbit in page                      # books offered for attaching
    token = page.split('name="token" value="')[1].split('"')[0]
    r = client.post("/set/save", data={"token": token, "title": "Alan Lee slipcase", "location": "Study",
                                       "member": [hobbit, fotr, tt, rotk]})
    assert r.headers["Location"].endswith("/set/S0001")
    page = client.get("/set/S0001").get_data(as_text=True)
    assert "Alan Lee slipcase" in page and "The Return of the King" in page and "S0001/front.thumb.jpg" in page
    assert "Part of the box set" in client.get(f"/book/{tt}").get_data(as_text=True)
    assert "Alan Lee slipcase" in client.get("/sets").get_data(as_text=True)


def test_box_set_needs_only_a_front_photo(web):
    client, *_ = web
    r = client.post("/add", data={"is_set": "1"}, content_type="multipart/form-data")
    assert r.status_code == 400 and "photo of the front." in r.get_data(as_text=True)


def test_set_page_actions(web):
    client, (hobbit, fotr, tt, rotk), paths = web
    conn = db.connect(paths.db)
    save_set(conn, paths, SetInput(title="Myths"))
    client.post("/set/S0001/attach", data={"member": [fotr, hobbit]})
    assert [b["copy_code"] for b in load_set(conn, "S0001")["books"]] == [fotr, hobbit]
    client.post("/set/S0001/order", data={f"pos_{hobbit}": "1", f"pos_{fotr}": "2"})
    assert [b["copy_code"] for b in load_set(conn, "S0001")["books"]] == [hobbit, fotr]
    client.post(f"/set/S0001/remove/{fotr}")
    assert [b["copy_code"] for b in load_set(conn, "S0001")["books"]] == [hobbit]
    r = client.post("/set/S0001/edit", data={"title": "The Old Myths", "location": "Study"})
    assert load_set(conn, "S0001")["title"] == "The Old Myths"
    assert "Log a new book into this set" in client.get("/set/S0001").get_data(as_text=True)
    assert 'name="set" value="S0001"' in client.get("/add?set=S0001").get_data(as_text=True)
    client.post("/set/S0001/delete")
    assert load_set(conn, "S0001") is None
    assert client.get("/set/S0001").status_code == 404


def test_logging_a_new_book_into_a_set(web):
    client, books, paths = web
    conn = db.connect(paths.db)
    save_set(conn, paths, SetInput(title="Myths"))
    r = client.post("/add", data={"set": "S0001", "front": (io.BytesIO(jpeg()), "f.jpg"),
                                  "back": (io.BytesIO(jpeg()), "b.jpg")}, content_type="multipart/form-data")
    page = r.get_data(as_text=True)
    assert "will be added to the box set Myths" in page and 'value="S0001 · Myths"' in page
    token = page.split('name="token" value="')[1].split('"')[0]
    client.post("/save", data={"token": token, "title": "Beowulf", "set_code": "S0001 · Myths"})
    assert [b["title"] for b in load_set(conn, "S0001")["books"]] == ["Beowulf"]


def test_set_page_links_to_batch_edit_of_its_books(web):
    client, (hobbit, fotr, *_), paths = web
    conn = db.connect(paths.db)
    save_set(conn, paths, SetInput(title="Myths"), members=[hobbit, fotr])
    page = client.get("/set/S0001").get_data(as_text=True)
    assert f"/batch?code={hobbit}&amp;code={fotr}&amp;back=/set/S0001" in page
    r = client.post("/batch", data={"code": [hobbit, fotr], "people_role": "illustrator",
                                    "people_add": "Alan Lee", "back": "/set/S0001"})
    assert r.headers["Location"].endswith("/set/S0001")
    assert load_book(conn, fotr)["illustrators"] == ["Alan Lee"]
