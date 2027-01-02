"""The recycle bin: deleted books can be put back for KEEP_DAYS days.

Deleting moves a copy's rows (copy, image, isbn_capture) into the trash table as JSON.
Its edition, work, people and series stay while it is there, and its photos stay on disk,
so restoring brings back everything. After KEEP_DAYS, or when asked, it is removed for good.

A box set goes to the bin without its books: those stay in the library. The trash_set table
remembers which they were, so restoring the set puts them back in it.
"""

from __future__ import annotations

import json
import shutil
import sqlite3

from shelfmark.config import Paths
from shelfmark.core import catalogue

KEEP_DAYS = 30


def move(conn: sqlite3.Connection, copy_code: str) -> str:
    """Move a book to the bin. Returns its title."""
    copy = conn.execute("SELECT * FROM copy WHERE copy_code = ?", (copy_code,)).fetchone()
    if copy is None:
        raise KeyError(copy_code)
    rows = lambda sql: [dict(r) for r in conn.execute(sql, (copy["copy_id"],))]
    box = conn.execute("SELECT set_id, created_at, place, location FROM box_set WHERE set_id = ?",
                       (copy["set_id"],)).fetchone()
    data = {"copy": dict(copy),
            "images": rows("SELECT * FROM image WHERE copy_id = ?"),
            "isbn_capture": rows("SELECT * FROM isbn_capture WHERE copy_id = ?"),
            "set": dict(box) if box else None}
    with conn:
        conn.execute("INSERT INTO trash (copy_id, copy_code, edition_id, data_json) VALUES (?, ?, ?, ?)",
                     (copy["copy_id"], copy_code, copy["edition_id"], json.dumps(data)))
        conn.execute("DELETE FROM copy WHERE copy_id = ?", (copy["copy_id"],))
    return conn.execute("SELECT title FROM edition WHERE edition_id = ?", (copy["edition_id"],)).fetchone()[0]


def move_set(conn: sqlite3.Connection, set_code: str) -> str:
    """Move a box set to the bin. Its books stay in the library, out of any set. Returns its title."""
    box = conn.execute("SELECT * FROM box_set WHERE set_code = ?", (set_code,)).fetchone()
    if box is None:
        raise KeyError(set_code)
    rows = lambda sql: [dict(r) for r in conn.execute(sql, (box["set_id"],))]
    data = {"set": dict(box),
            "images": rows("SELECT * FROM image WHERE set_id = ?"),
            "books": rows("SELECT copy_code, created_at, set_position, place, location FROM copy WHERE set_id = ?")}
    with conn:
        conn.execute("INSERT INTO trash_set (set_id, set_code, data_json) VALUES (?, ?, ?)",
                     (box["set_id"], set_code, json.dumps(data)))
        # Books keep the set's place and shelf, so they don't seem to vanish from where they are.
        conn.execute("UPDATE copy SET place = coalesce(?, place), location = coalesce(?, location), "
                     "set_id = NULL, set_position = NULL WHERE set_id = ?",
                     (box["place"], box["location"], box["set_id"]))
        conn.execute("DELETE FROM image WHERE set_id = ?", (box["set_id"],))
        conn.execute("DELETE FROM box_set WHERE set_id = ?", (box["set_id"],))
    return box["title"]


def _insert(conn, table: str, row: dict) -> int:
    """Insert a saved row, leaving out columns the table no longer has."""
    known = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    names = [n for n in row if n in known]
    return conn.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                        [row[n] for n in names]).lastrowid


def restore(conn: sqlite3.Connection, copy_code: str) -> str:
    """Put a book back as it was. Returns its title.

    If its box set was deleted meanwhile, it takes the set's place and location, as the
    set's other books did, and goes back into the set if that is restored later.
    If its position in the set was taken, it goes to the end.
    """
    row = conn.execute("SELECT * FROM trash WHERE copy_code = ?", (copy_code,)).fetchone()
    if row is None:
        raise KeyError(copy_code)
    data = json.loads(row["data_json"])
    copy, box, binned = data["copy"], data["set"], None
    # Ids are used again after the newest set is deleted, so check it really is the same set.
    if box and not conn.execute("SELECT 1 FROM box_set WHERE set_id = ? AND created_at = ?",
                                (box["set_id"], box["created_at"])).fetchone():
        binned = _binned_set(conn, box)
        if binned:
            binned["books"].append({n: copy.get(n) for n in _MEMBER})
        copy.update(set_id=None, set_position=None, place=box["place"] or copy["place"],
                    location=box["location"] or copy["location"])
    elif box and conn.execute("SELECT 1 FROM copy WHERE set_id = ? AND set_position = ?",
                              (box["set_id"], copy["set_position"])).fetchone():
        copy["set_position"] = catalogue._next_set_position(conn, box["set_id"])
    with conn:
        _insert(conn, "copy", copy)
        new_ids = {}
        for image in data["images"]:
            old_id = image.pop("image_id")           # may belong to another photo by now
            new_ids[old_id] = _insert(conn, "image", image)
        for capture in data["isbn_capture"]:
            capture["image_id"] = new_ids.get(capture["image_id"])
            _insert(conn, "isbn_capture", capture)
        conn.execute("DELETE FROM trash WHERE copy_code = ?", (copy_code,))
        if binned:
            conn.execute("UPDATE trash_set SET data_json = ? WHERE set_id = ?", (json.dumps(binned), box["set_id"]))
    return conn.execute("SELECT title FROM edition WHERE edition_id = ?", (row["edition_id"],)).fetchone()[0]


# What a set in the bin remembers of each of its books.
_MEMBER = ("copy_code", "created_at", "set_position", "place", "location")


def _binned_set(conn, box: dict) -> dict | None:
    """The saved rows of this very set, if it is in the bin."""
    row = conn.execute("SELECT data_json FROM trash_set WHERE set_id = ?", (box["set_id"],)).fetchone()
    data = json.loads(row[0]) if row else None
    return data if data and data["set"]["created_at"] == box["created_at"] else None


def restore_set(conn: sqlite3.Connection, set_code: str) -> str:
    """Put a box set back, with its photos and its books in their order. Returns its title.

    A book that is in another set by now stays there. One that is in the bin itself
    goes back into the set when it is restored.
    """
    row = conn.execute("SELECT * FROM trash_set WHERE set_code = ?", (set_code,)).fetchone()
    if row is None:
        raise KeyError(set_code)
    data = json.loads(row["data_json"])
    box, set_id = data["set"], row["set_id"]

    def put_back(copy: dict, was: dict) -> dict:
        """The book's own place and shelf too, unless they were changed since the set was deleted."""
        given = tuple(box[n] or was[n] for n in ("place", "location"))
        own = (was["place"], was["location"]) if (copy["place"], copy["location"]) == given \
            else (copy["place"], copy["location"])
        return {"set_id": set_id, "set_position": was["set_position"], "place": own[0], "location": own[1]}

    with conn:
        _insert(conn, "box_set", box)
        for image in data["images"]:
            del image["image_id"]                    # may belong to another photo by now
            _insert(conn, "image", image)
        for was in data["books"]:
            # Codes can be used again after a book is gone for good, so check it is the same one.
            copy = conn.execute("SELECT * FROM copy WHERE copy_code = ? AND created_at = ? AND set_id IS NULL",
                                (was["copy_code"], was["created_at"])).fetchone()
            if copy:
                back = put_back(dict(copy), was)
                if conn.execute("SELECT 1 FROM copy WHERE set_id = ? AND set_position = ?",
                                (set_id, back["set_position"])).fetchone():
                    back["set_position"] = catalogue._next_set_position(conn, set_id)
                conn.execute("UPDATE copy SET set_id = ?, set_position = ?, place = ?, location = ? WHERE copy_id = ?",
                             (*back.values(), copy["copy_id"]))
                continue
            binned = conn.execute("SELECT data_json FROM trash WHERE copy_code = ?", (was["copy_code"],)).fetchone()
            book = json.loads(binned[0]) if binned else None
            if book and book["copy"]["created_at"] == was["created_at"] and book["copy"]["set_id"] is None:
                book["copy"].update(put_back(book["copy"], was))
                book["set"] = {n: box[n] for n in ("set_id", "created_at", "place", "location")}
                conn.execute("UPDATE trash SET data_json = ? WHERE copy_code = ?", (json.dumps(book), was["copy_code"]))
        conn.execute("DELETE FROM trash_set WHERE set_id = ?", (set_id,))
    return box["title"]


def purge(conn: sqlite3.Connection, paths: Paths, copy_codes: list[str]) -> int:
    """Remove books in the bin for good, with their photos. An edition and work go too, unless
    other copies use them. Returns how many were removed; books not in the bin are left alone."""
    removed = []
    with conn:
        for code in copy_codes:
            if conn.execute("DELETE FROM trash WHERE copy_code = ?", (code,)).rowcount:
                removed.append(code)
        if removed:
            catalogue.prune_orphans(conn)
    for code in removed:
        shutil.rmtree(paths.images / code, ignore_errors=True)
    return len(removed)


def purge_sets(conn: sqlite3.Connection, paths: Paths, set_codes: list[str]) -> int:
    """Remove box sets in the bin for good, with their photos. Returns how many were removed."""
    with conn:
        removed = [code for code in set_codes
                   if conn.execute("DELETE FROM trash_set WHERE set_code = ?", (code,)).rowcount]
    for code in removed:
        shutil.rmtree(paths.images / code, ignore_errors=True)
    return len(removed)


def purge_expired(conn: sqlite3.Connection, paths: Paths) -> int:
    """Remove for good whatever has been in the bin for KEEP_DAYS days."""
    old = lambda table, code: [r[0] for r in conn.execute(
        f"SELECT {code} FROM {table} WHERE deleted_at <= datetime('now', ?)", (f"-{KEEP_DAYS} days",))]
    books, sets = old("trash", "copy_code"), old("trash_set", "set_code")
    return (purge(conn, paths, books) if books else 0) + (purge_sets(conn, paths, sets) if sets else 0)


def count(conn: sqlite3.Connection) -> int:
    """Books and box sets together."""
    return conn.execute("SELECT (SELECT count(*) FROM trash) + (SELECT count(*) FROM trash_set)").fetchone()[0]


_DAYS_LEFT = "max(1, ? - CAST(julianday('now') - julianday(deleted_at) AS INTEGER)) AS days_left"


def sets(conn: sqlite3.Connection) -> list[dict]:
    """The box sets in the bin, last deleted first, with the days each has left."""
    out = []
    for r in conn.execute(f"SELECT set_code, data_json, {_DAYS_LEFT} FROM trash_set "
                          "ORDER BY deleted_at DESC, set_id DESC", (KEEP_DAYS,)):
        data = json.loads(r["data_json"])
        out.append({"set_code": r["set_code"], "title": data["set"]["title"], "days_left": r["days_left"],
                    "front": next((i["path"] for i in data["images"] if i["view"] == "front"), None)})
    return out


def items(conn: sqlite3.Connection) -> list[dict]:
    """The books in the bin, last deleted first, with the days each has left."""
    rows = conn.execute(
        f"SELECT t.copy_code, t.data_json, e.title, {catalogue._AUTHORS} AS authors, "
        f"{_DAYS_LEFT} "
        "FROM trash t JOIN edition e USING (edition_id) ORDER BY t.deleted_at DESC, t.copy_id DESC", (KEEP_DAYS,))
    out = []
    for r in rows:
        item = dict(r)
        images = json.loads(item.pop("data_json"))["images"]
        item["front"] = next((i["path"] for i in images if i["view"] == "front"), None)
        out.append(item)
    return out
