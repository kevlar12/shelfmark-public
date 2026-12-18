"""Save and load books.

A "book" in the form is spread over several tables:
work (the book itself), edition (this published form), copy (my physical book),
contributors (authors, translators), series, images, and provenance.
This module hides that: the web form deals with one BookInput at a time.
"""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, field, fields
from pathlib import Path

from shelfmark.config import Paths
from shelfmark.core import photos as photo_tools

# Form fields, grouped by the table they live in.
WORK_FIELDS = ("original_title", "original_language", "first_published_year")
EDITION_FIELDS = ("isbn13", "title", "subtitle", "publisher", "imprint", "publication_year",
                  "language", "format", "pages", "edition_statement", "printing")
COPY_FIELDS = ("status", "condition", "signed", "acquired_date", "acquired_from",
               "price_paid", "currency", "location", "notes")


@dataclass
class BookInput:
    """Everything the form can hold. Only the title is required."""
    title: str
    subtitle: str | None = None
    authors: list[str] = field(default_factory=list)
    translators: list[str] = field(default_factory=list)
    # work
    original_title: str | None = None
    original_language: str | None = None
    first_published_year: int | None = None
    # edition
    isbn13: str | None = None
    publisher: str | None = None
    imprint: str | None = None
    publication_year: int | None = None
    language: str | None = None
    format: str | None = None
    pages: int | None = None
    edition_statement: str | None = None
    printing: str | None = None
    # series (one per book in the form)
    series_name: str | None = None
    series_kind: str = "narrative"            # 'narrative' or 'publisher'
    series_position: str | None = None
    # copy
    status: str = "owned"
    condition: str | None = None
    signed: bool = False
    acquired_date: str | None = None
    acquired_from: str | None = None
    price_paid: float | None = None
    currency: str | None = "GBP"
    location: str | None = None
    notes: str | None = None
    # how the ISBN was obtained: 'barcode', 'typed' or 'none'
    isbn_method: str = "none"


@dataclass
class Upload:
    data: bytes
    filename: str | None = None


# ---------------------------------------------------------------- helpers

def _next_copy_code(conn: sqlite3.Connection) -> str:
    last = conn.execute("SELECT max(copy_id) FROM copy").fetchone()[0] or 0
    return f"B{last + 1:06d}"


def _contributor_id(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT contributor_id FROM contributor WHERE name = ?", (name,)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO contributor (name) VALUES (?)", (name,)).lastrowid


def _set_people(conn, table: str, key: str, key_id: int, role: str, names: list[str]) -> None:
    conn.execute(f"DELETE FROM {table} WHERE {key} = ? AND role = ?", (key_id, role))
    for position, name in enumerate(n.strip() for n in names if n and n.strip()):
        conn.execute(
            f"INSERT OR IGNORE INTO {table} ({key}, contributor_id, role, position) VALUES (?, ?, ?, ?)",
            (key_id, _contributor_id(conn, name), role, position + 1),
        )


def _set_series(conn, work_id: int, edition_id: int, book: BookInput) -> None:
    # Remove this book from any series first, then add it to the one in the form.
    conn.execute("DELETE FROM series_entry WHERE work_id = ? OR edition_id = ?", (work_id, edition_id))
    if not book.series_name:
        return
    kind = book.series_kind if book.series_kind in ("narrative", "publisher") else "narrative"
    row = conn.execute("SELECT series_id FROM series WHERE name = ? AND kind = ?",
                       (book.series_name, kind)).fetchone()
    series_id = row[0] if row else conn.execute(
        "INSERT INTO series (name, kind) VALUES (?, ?)", (book.series_name, kind)).lastrowid
    try:
        sort_key = float(book.series_position) if book.series_position else None
    except ValueError:
        sort_key = None
    target = ("work_id", work_id) if kind == "narrative" else ("edition_id", edition_id)
    conn.execute(
        f"INSERT INTO series_entry (series_id, {target[0]}, position_label, sort_key) VALUES (?, ?, ?, ?)",
        (series_id, target[1], book.series_position, sort_key),
    )


def _record_provenance(conn, entity: str, entity_id: int, book: BookInput,
                       names: tuple[str, ...], sources: dict[str, int], manual_id: int) -> None:
    for name in names:
        if getattr(book, name) in (None, "", []):
            continue
        record_id = sources.get(name, manual_id)
        conn.execute(
            "INSERT OR REPLACE INTO field_provenance (entity, entity_id, field, record_id, rule) "
            "VALUES (?, ?, ?, ?, ?)",
            (entity, entity_id, name, record_id, "lookup" if name in sources else "manual"),
        )


def _save_photos(conn, paths: Paths, copy_id: int, copy_code: str,
                 uploads: dict[str, Upload]) -> list[Path]:
    """Write photos to disk and the image table. Returns the files written."""
    folder = paths.images / copy_code
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for view, upload in uploads.items():
        if view not in photo_tools.VIEWS or not upload.data:
            continue
        prepared = photo_tools.prepare(upload.data)
        main, thumb = folder / f"{view}.jpg", folder / f"{view}.thumb.jpg"
        main.write_bytes(prepared.jpeg)
        thumb.write_bytes(prepared.thumb)
        written += [main, thumb]
        conn.execute("DELETE FROM image WHERE copy_id = ? AND view = ?", (copy_id, view))
        conn.execute(
            "INSERT INTO image (copy_id, view, path, sha256, original_name, width, height, taken_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (copy_id, view, f"{copy_code}/{view}.jpg", prepared.sha256, upload.filename,
             prepared.width, prepared.height, prepared.taken_at),
        )
    return written


def _values(book: BookInput, names: tuple[str, ...]) -> list:
    out = []
    for n in names:
        v = getattr(book, n)
        out.append(int(v) if isinstance(v, bool) else (v if v != "" else None))
    return out


# ---------------------------------------------------------------- public API

def save_book(conn: sqlite3.Connection, paths: Paths, book: BookInput,
              uploads: dict[str, Upload] | None = None,
              sources: dict[str, int] | None = None) -> str:
    """Add a new copy. Reuses the edition (and work) if the ISBN is already known.

    `sources` maps form field names to the source_record that supplied them
    (from a lookup). Every other filled field is recorded as typed by hand.
    Returns the new copy code, e.g. 'B000012'.
    """
    if not book.title or not book.title.strip():
        raise ValueError("A title is required.")
    uploads, sources = uploads or {}, sources or {}
    written: list[Path] = []
    try:
        with conn:
            existing = None
            if book.isbn13:
                existing = conn.execute("SELECT edition_id, work_id FROM edition WHERE isbn13 = ?",
                                        (book.isbn13,)).fetchone()
            if existing:
                edition_id, work_id = existing
                conn.execute(f"UPDATE work SET {', '.join(f'{n} = ?' for n in WORK_FIELDS)}, "
                             "updated_at = datetime('now') WHERE work_id = ?",
                             (*_values(book, WORK_FIELDS), work_id))
                conn.execute(f"UPDATE edition SET {', '.join(f'{n} = ?' for n in EDITION_FIELDS)}, "
                             "updated_at = datetime('now') WHERE edition_id = ?",
                             (*_values(book, EDITION_FIELDS), edition_id))
            else:
                work_id = conn.execute(
                    f"INSERT INTO work (title, {', '.join(WORK_FIELDS)}) VALUES (?, ?, ?, ?)",
                    (book.title, *_values(book, WORK_FIELDS))).lastrowid
                edition_id = conn.execute(
                    f"INSERT INTO edition (work_id, {', '.join(EDITION_FIELDS)}) "
                    f"VALUES (?, {', '.join('?' * len(EDITION_FIELDS))})",
                    (work_id, *_values(book, EDITION_FIELDS))).lastrowid

            _set_people(conn, "work_contributor", "work_id", work_id, "author", book.authors)
            _set_people(conn, "edition_contributor", "edition_id", edition_id, "translator", book.translators)
            _set_series(conn, work_id, edition_id, book)

            copy_code = _next_copy_code(conn)
            copy_id = conn.execute(
                f"INSERT INTO copy (copy_code, edition_id, {', '.join(COPY_FIELDS)}) "
                f"VALUES (?, ?, {', '.join('?' * len(COPY_FIELDS))})",
                (copy_code, edition_id, *_values(book, COPY_FIELDS))).lastrowid

            conn.execute("INSERT INTO isbn_capture (copy_id, method, raw_value) VALUES (?, ?, ?)",
                         (copy_id, book.isbn_method if book.isbn13 else "none", book.isbn13))

            manual_id = conn.execute(
                "INSERT INTO source_record (source, query_isbn13, found) VALUES ('manual', ?, 1)",
                (book.isbn13,)).lastrowid
            _record_provenance(conn, "edition", edition_id, book, EDITION_FIELDS, sources, manual_id)
            _record_provenance(conn, "work", work_id, book, WORK_FIELDS, sources, manual_id)

            written = _save_photos(conn, paths, copy_id, copy_code, uploads)
        return copy_code
    except Exception:
        for f in written:          # the database rolled back; remove the files too
            f.unlink(missing_ok=True)
        raise


def update_book(conn: sqlite3.Connection, paths: Paths, copy_code: str, book: BookInput,
                uploads: dict[str, Upload] | None = None) -> None:
    """Change a copy, its edition and its work. Photos given in `uploads` replace the old ones.

    Note: edition and work are shared by all copies of that edition.
    """
    row = conn.execute("SELECT c.copy_id, e.edition_id, e.work_id FROM copy c "
                       "JOIN edition e USING (edition_id) WHERE c.copy_code = ?", (copy_code,)).fetchone()
    if row is None:
        raise KeyError(copy_code)
    copy_id, edition_id, work_id = row
    with conn:
        conn.execute(f"UPDATE work SET title = ?, {', '.join(f'{n} = ?' for n in WORK_FIELDS)}, "
                     "updated_at = datetime('now') WHERE work_id = ?",
                     (book.title, *_values(book, WORK_FIELDS), work_id))
        conn.execute(f"UPDATE edition SET {', '.join(f'{n} = ?' for n in EDITION_FIELDS)}, "
                     "updated_at = datetime('now') WHERE edition_id = ?",
                     (*_values(book, EDITION_FIELDS), edition_id))
        conn.execute(f"UPDATE copy SET {', '.join(f'{n} = ?' for n in COPY_FIELDS)}, "
                     "updated_at = datetime('now') WHERE copy_id = ?",
                     (*_values(book, COPY_FIELDS), copy_id))
        _set_people(conn, "work_contributor", "work_id", work_id, "author", book.authors)
        _set_people(conn, "edition_contributor", "edition_id", edition_id, "translator", book.translators)
        _set_series(conn, work_id, edition_id, book)
        manual_id = conn.execute(
            "INSERT INTO source_record (source, query_isbn13, found) VALUES ('manual', ?, 1)",
            (book.isbn13,)).lastrowid
        _record_provenance(conn, "edition", edition_id, book, EDITION_FIELDS, {}, manual_id)
        _record_provenance(conn, "work", work_id, book, WORK_FIELDS, {}, manual_id)
        _save_photos(conn, paths, copy_id, copy_code, uploads or {})


def delete_book(conn: sqlite3.Connection, paths: Paths, copy_code: str) -> None:
    """Remove a copy and its photos. The edition and work stay, as other copies may use them."""
    with conn:
        conn.execute("DELETE FROM copy WHERE copy_code = ?", (copy_code,))
    shutil.rmtree(paths.images / copy_code, ignore_errors=True)


def load_book(conn: sqlite3.Connection, copy_code: str) -> dict | None:
    """Everything about one copy, as a flat dict that matches BookInput, plus photos."""
    columns = (["c.copy_id", "c.copy_code", "c.edition_id", "e.work_id"]
               + [f"c.{n}" for n in COPY_FIELDS] + [f"e.{n}" for n in EDITION_FIELDS]
               + [f"w.{n}" for n in WORK_FIELDS])
    row = conn.execute(
        f"SELECT {', '.join(columns)} FROM copy c JOIN edition e USING (edition_id) "
        "JOIN work w ON w.work_id = e.work_id WHERE c.copy_code = ?", (copy_code,)).fetchone()
    if row is None:
        return None
    book = dict(row)
    people = lambda table, key, kid, role: [r[0] for r in conn.execute(
        f"SELECT p.name FROM {table} t JOIN contributor p USING (contributor_id) "
        f"WHERE t.{key} = ? AND t.role = ? ORDER BY t.position", (kid, role))]
    book["authors"] = people("work_contributor", "work_id", book["work_id"], "author")
    book["translators"] = people("edition_contributor", "edition_id", book["edition_id"], "translator")
    series = conn.execute(
        "SELECT s.name, s.kind, se.position_label FROM series_entry se JOIN series s USING (series_id) "
        "WHERE se.work_id = ? OR se.edition_id = ? LIMIT 1", (book["work_id"], book["edition_id"])).fetchone()
    book["series_name"], book["series_kind"], book["series_position"] = series or (None, "narrative", None)
    book["signed"] = bool(book["signed"])
    book["photos"] = {r[0]: r[1] for r in conn.execute(
        "SELECT view, path FROM image WHERE copy_id = ?", (book["copy_id"],))}
    return book


def book_input_from(data: dict) -> BookInput:
    """Build a BookInput from a dict (for example a loaded book), ignoring extra keys."""
    names = {f.name for f in fields(BookInput)}
    return BookInput(**{k: v for k, v in data.items() if k in names})


def list_books(conn: sqlite3.Connection) -> list[dict]:
    """One row per copy, newest first, for the library page."""
    rows = conn.execute(
        "SELECT c.copy_code, e.title, e.publisher, e.publication_year, e.isbn13, c.location, "
        "(SELECT group_concat(p.name, ', ') FROM work_contributor wc "
        "   JOIN contributor p USING (contributor_id) "
        "  WHERE wc.work_id = e.work_id AND wc.role = 'author') AS authors, "
        "(SELECT path FROM image i WHERE i.copy_id = c.copy_id AND i.view = 'front') AS front "
        "FROM copy c JOIN edition e USING (edition_id) ORDER BY c.copy_id DESC").fetchall()
    return [dict(r) for r in rows]
