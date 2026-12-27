"""The recycle bin: deleted books can be put back for KEEP_DAYS days.

Deleting moves a copy's rows (copy, image, isbn_capture) into the trash table as JSON.
Its edition, work, people and series stay while it is there, and its photos stay on disk,
so restoring brings back everything. After KEEP_DAYS, or when asked, it is removed for good.
Only books go to the bin; box sets are deleted at once, and their books stay.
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


def _insert(conn, table: str, row: dict) -> int:
    """Insert a saved row, leaving out columns the table no longer has."""
    known = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    names = [n for n in row if n in known]
    return conn.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                        [row[n] for n in names]).lastrowid


def restore(conn: sqlite3.Connection, copy_code: str) -> str:
    """Put a book back as it was. Returns its title.

    If its box set was deleted meanwhile, it takes the set's place and location, as the
    set's other books did. If its position in the set was taken, it goes to the end.
    """
    row = conn.execute("SELECT * FROM trash WHERE copy_code = ?", (copy_code,)).fetchone()
    if row is None:
        raise KeyError(copy_code)
    data = json.loads(row["data_json"])
    copy, box = data["copy"], data["set"]
    # Ids are used again after the newest set is deleted, so check it really is the same set.
    if box and not conn.execute("SELECT 1 FROM box_set WHERE set_id = ? AND created_at = ?",
                                (box["set_id"], box["created_at"])).fetchone():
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
    return conn.execute("SELECT title FROM edition WHERE edition_id = ?", (row["edition_id"],)).fetchone()[0]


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


def purge_expired(conn: sqlite3.Connection, paths: Paths) -> int:
    """Remove for good whatever has been in the bin for KEEP_DAYS days."""
    old = [r[0] for r in conn.execute("SELECT copy_code FROM trash WHERE deleted_at <= datetime('now', ?)",
                                      (f"-{KEEP_DAYS} days",))]
    return purge(conn, paths, old) if old else 0


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM trash").fetchone()[0]


def items(conn: sqlite3.Connection) -> list[dict]:
    """The books in the bin, last deleted first, with the days each has left."""
    rows = conn.execute(
        f"SELECT t.copy_code, t.data_json, e.title, {catalogue._AUTHORS} AS authors, "
        "max(1, ? - CAST(julianday('now') - julianday(t.deleted_at) AS INTEGER)) AS days_left "
        "FROM trash t JOIN edition e USING (edition_id) ORDER BY t.deleted_at DESC, t.copy_id DESC", (KEEP_DAYS,))
    out = []
    for r in rows:
        item = dict(r)
        images = json.loads(item.pop("data_json"))["images"]
        item["front"] = next((i["path"] for i in images if i["view"] == "front"), None)
        out.append(item)
    return out
