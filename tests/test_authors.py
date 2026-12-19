"""Sorting authors, and renaming or merging them from the Authors page."""

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db
from shelfmark.core.catalogue import (BookInput, get_contributor, list_authors, list_books,
                                      load_book, rename_contributor, save_book)
from shelfmark.web import create_app


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def person_id(conn, name):
    return conn.execute("SELECT contributor_id FROM contributor WHERE name = ?", (name,)).fetchone()[0]


def test_sort_key_uses_last_word_unless_told_otherwise():
    assert db.name_sort_key("Steven Erikson").startswith("erikson")
    assert db.name_sort_key("Ursula K. Le Guin", "Le Guin, Ursula K.") == "le guin, ursula k."
    assert db.name_sort_key("Homer").startswith("homer")


def test_sort_as_changes_order_in_index_and_library(env):
    conn, paths = env
    for title, author in [("The Dispossessed", "Ursula K. Le Guin"),
                          ("Tigana", "Guy Gavriel Kay"),
                          ("Hyperion", "Dan Simmons")]:
        save_book(conn, paths, BookInput(title=title, authors=[author]))
    # last-word rule: "Guin" sorts under G, before Kay
    assert [a["name"] for a in list_authors(conn)] == ["Ursula K. Le Guin", "Guy Gavriel Kay", "Dan Simmons"]

    rename_contributor(conn, person_id(conn, "Ursula K. Le Guin"), "Ursula K. Le Guin", "Le Guin, Ursula K.")
    # now under L: after Kay, before Simmons, in the index and in the library's author sort
    assert [a["name"] for a in list_authors(conn)] == ["Guy Gavriel Kay", "Ursula K. Le Guin", "Dan Simmons"]
    assert [b["title"] for b in list_books(conn, sort="author")] == ["Tigana", "The Dispossessed", "Hyperion"]


def test_sort_as_dante(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Inferno", authors=["Dante Alighieri"]))
    save_book(conn, paths, BookInput(title="Dracula", authors=["Bram Stoker"]))
    save_book(conn, paths, BookInput(title="Iliad", authors=["Homer"]))
    assert [a["name"] for a in list_authors(conn)] == ["Dante Alighieri", "Homer", "Bram Stoker"]
    rename_contributor(conn, person_id(conn, "Dante Alighieri"), "Dante Alighieri", "Dante")
    assert [a["name"] for a in list_authors(conn)] == ["Dante Alighieri", "Homer", "Bram Stoker"]
    rename_contributor(conn, person_id(conn, "Homer"), "Homer", "Zzz")
    assert [a["name"] for a in list_authors(conn)][-1] == "Homer"


def test_rename_changes_every_book(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(title="Jonathan Strange & Mr Norrell", authors=["Susana Clarke"]))
    b = save_book(conn, paths, BookInput(title="Piranesi", authors=["Susana Clarke"]))
    rename_contributor(conn, person_id(conn, "Susana Clarke"), "Susanna Clarke", None)
    assert load_book(conn, a)["authors"] == ["Susanna Clarke"]
    assert load_book(conn, b)["authors"] == ["Susanna Clarke"]


def test_rename_to_existing_name_merges(env):
    conn, paths = env
    a = save_book(conn, paths, BookInput(title="Piranesi", authors=["Susanna Clarke"]))
    b = save_book(conn, paths, BookInput(title="The Wood at Midwinter", authors=["Susana Clarke"]))
    typo = person_id(conn, "Susana Clarke")
    kept = rename_contributor(conn, typo, "Susanna Clarke", None)
    assert kept == person_id(conn, "Susanna Clarke") != typo
    assert get_contributor(conn, typo) is None
    assert [(x["name"], x["copies"]) for x in list_authors(conn)] == [("Susanna Clarke", 2)]
    assert load_book(conn, b)["authors"] == ["Susanna Clarke"]


def test_merge_when_both_on_same_book(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Good Omens", authors=["Terry Pratchett", "T. Pratchett"]))
    rename_contributor(conn, person_id(conn, "T. Pratchett"), "Terry Pratchett", None)
    assert load_book(conn, code)["authors"] == ["Terry Pratchett"]
    db.migrate(conn)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_empty_name_refused(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Iliad", authors=["Homer"]))
    with pytest.raises(ValueError):
        rename_contributor(conn, person_id(conn, "Homer"), "  ", None)


def test_author_edit_page(tmp_path):
    app = create_app(tmp_path)
    client = app.test_client()
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Decline and Fall", authors=["EDWARD. GIBBON"]))
    pid = person_id(conn, "EDWARD. GIBBON")
    conn.close()

    page = client.get("/authors").get_data(as_text=True)
    assert f"/authors/{pid}/edit" in page
    assert "Sort as" in client.get(f"/authors/{pid}/edit").get_data(as_text=True)
    r = client.post(f"/authors/{pid}/edit", data={"name": "Edward Gibbon", "sort_name": ""},
                    follow_redirects=True)
    assert "Edward Gibbon" in r.get_data(as_text=True)
    assert "EDWARD. GIBBON" not in r.get_data(as_text=True)
    assert client.get("/authors/9999/edit").status_code == 404
