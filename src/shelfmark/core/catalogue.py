"""Save and load books.

A "book" in the form is spread over several tables:
work (the book itself), edition (this published form), copy (my physical book),
contributors (authors, translators), series, images, and provenance.
This module hides that: the web form deals with one BookInput at a time.
Box sets (a slipcase holding several books) have their own record; see the end of the file.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from shelfmark.config import Paths
from shelfmark.core import db
from shelfmark.core import photos as photo_tools

# Form fields, grouped by the table they live in.
WORK_FIELDS = ("original_title", "original_language", "first_published_year")
EDITION_FIELDS = ("isbn13", "title", "subtitle", "publisher", "imprint", "publication_year",
                  "language", "format", "pages", "edition_statement", "printing", "about", "sort_title")
COPY_FIELDS = ("status", "condition", "signed", "acquired_date", "acquired_from",
               "price_paid", "currency", "place", "location", "notes", "lent_to", "lent_since", "read",
               "collectible")


@dataclass
class BookInput:
    """Everything the form can hold. Only the title is required."""
    title: str
    subtitle: str | None = None
    authors: list[str] = field(default_factory=list)
    translators: list[str] = field(default_factory=list)
    illustrators: list[str] = field(default_factory=list)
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
    about: str | None = None                  # what makes this edition distinct
    sort_title: str | None = None             # how the title files, if not by the usual rule
    # what the book is about, in this edition's language (stored per work and language)
    synopsis: str | None = None
    # series: at most one of each kind, both optional
    story_series: str | None = None           # e.g. 'The Lord of the Rings' (belongs to the work)
    story_number: str | None = None
    publisher_series: str | None = None       # e.g. 'SF Masterworks' (belongs to the edition)
    publisher_number: str | None = None
    # box set: a set code ('S0001') or exact set title; the set's location applies
    set_code: str | None = None
    set_position: int | None = None
    # copy
    status: str = "owned"
    condition: str | None = None
    signed: bool = False
    acquired_date: str | None = None
    acquired_from: str | None = None
    price_paid: float | None = None
    currency: str | None = "GBP"
    place: str | None = None                  # e.g. 'Glasgow', 'Coimbra'
    location: str | None = None               # the shelf or room within the place
    notes: str | None = None
    lent_to: str | None = None                # kept only while status is 'lent'
    lent_since: str | None = None
    read: bool = False
    collectible: bool = False
    # how the ISBN was obtained: 'barcode', 'typed' or 'none'
    isbn_method: str = "none"


@dataclass
class Upload:
    data: bytes
    filename: str | None = None


# ---------------------------------------------------------------- helpers

def _next_copy(conn: sqlite3.Connection) -> tuple[int, str]:
    """The next copy's id and code. A book in the recycle bin keeps its own, to come back to."""
    last = conn.execute("SELECT max(copy_id) FROM (SELECT copy_id FROM copy UNION ALL "
                        "SELECT copy_id FROM trash)").fetchone()[0] or 0
    return last + 1, f"B{last + 1:06d}"


def _contributor_id(conn: sqlite3.Connection, name: str) -> int:
    """The person with this name, or one of their other names (Homero -> Homer); else a new person."""
    row = conn.execute("SELECT contributor_id FROM contributor WHERE name = ?", (name,)).fetchone() \
        or conn.execute("SELECT contributor_id FROM contributor_name WHERE name = ? "
                        "ORDER BY source = 'wikidata'", (name,)).fetchone()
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


SERIES_KINDS = {"narrative": "story", "publisher": "publisher"}   # kind -> BookInput prefix


def _set_one_series(conn, work_id: int, edition_id: int, kind: str,
                    name: str | None, number: str | None) -> None:
    """Put a book in one series of this kind, or take it out (name None).

    A story series hangs off the work, a publisher series off the edition.
    """
    conn.execute("DELETE FROM series_entry WHERE (work_id = ? OR edition_id = ?) "
                 "AND series_id IN (SELECT series_id FROM series WHERE kind = ?)", (work_id, edition_id, kind))
    if not name:
        return
    row = conn.execute("SELECT series_id FROM series WHERE name = ? AND kind = ?", (name, kind)).fetchone()
    series_id = row[0] if row else conn.execute(
        "INSERT INTO series (name, kind) VALUES (?, ?)", (name, kind)).lastrowid
    try:
        sort_key = float(number) if number else None
    except ValueError:
        sort_key = None
    target = ("work_id", work_id) if kind == "narrative" else ("edition_id", edition_id)
    conn.execute(
        f"INSERT INTO series_entry (series_id, {target[0]}, position_label, sort_key) VALUES (?, ?, ?, ?)",
        (series_id, target[1], number, sort_key),
    )


def _series_number(conn, work_id: int, edition_id: int, kind: str) -> str | None:
    row = conn.execute("SELECT se.position_label FROM series_entry se JOIN series s USING (series_id) "
                       "WHERE (se.work_id = ? OR se.edition_id = ?) AND s.kind = ?",
                       (work_id, edition_id, kind)).fetchone()
    return row[0] if row else None


def _set_series(conn, work_id: int, edition_id: int, book: BookInput) -> None:
    for kind, prefix in SERIES_KINDS.items():
        _set_one_series(conn, work_id, edition_id, kind,
                        getattr(book, f"{prefix}_series"), getattr(book, f"{prefix}_number"))


def find_set(conn: sqlite3.Connection, text: str | None) -> int | None:
    """A set's id from its code ('S0001', or 'S0001 · title' as suggested) or its exact title."""
    text = (text or "").strip()
    if not text:
        return None
    code = text.split()[0].upper()
    row = conn.execute("SELECT set_id FROM box_set WHERE set_code = ? OR title = ?", (code, text)).fetchone()
    return row[0] if row else None


def _set_membership(conn, copy_id: int, book: BookInput) -> None:
    set_id = find_set(conn, book.set_code)
    if set_id is None:
        conn.execute("UPDATE copy SET set_id = NULL, set_position = NULL WHERE copy_id = ?", (copy_id,))
        return
    position = book.set_position
    if position is None:
        current = conn.execute("SELECT set_id, set_position FROM copy WHERE copy_id = ?", (copy_id,)).fetchone()
        position = current[1] if current and current[0] == set_id else _next_set_position(conn, set_id)
    conn.execute("UPDATE copy SET set_id = ?, set_position = ? WHERE copy_id = ?", (set_id, position, copy_id))


def _next_set_position(conn, set_id: int) -> int:
    return (conn.execute("SELECT max(set_position) FROM copy WHERE set_id = ?", (set_id,)).fetchone()[0] or 0) + 1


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


LANGUAGE_NAMES = {"eng": "English", "por": "Portuguese", "spa": "Spanish", "fra": "French",
                  "deu": "German", "ita": "Italian", "nld": "Dutch", "jpn": "Japanese",
                  "rus": "Russian", "lat": "Latin", "ell": "Greek", "grc": "Ancient Greek",
                  "und": "No language set"}


def synopsis_key(language: str | None) -> str:
    """Where a synopsis is filed: the edition's language code, or 'und' if it has none."""
    return (language or "").strip().lower() or "und"


def language_name(code: str | None) -> str:
    return LANGUAGE_NAMES.get(synopsis_key(code), code or "")


def _set_flag(conn: sqlite3.Connection, copy_code: str, name: str, value: bool) -> bool:
    with conn:
        n = conn.execute(f"UPDATE copy SET {name} = ?, updated_at = datetime('now') WHERE copy_code = ?",
                         (int(value), copy_code)).rowcount
    return n == 1


def set_read(conn: sqlite3.Connection, copy_code: str, read: bool) -> bool:
    """Mark one copy read or not, changing nothing else. False if there is no such copy."""
    return _set_flag(conn, copy_code, "read", read)


def set_collectible(conn: sqlite3.Connection, copy_code: str, collectible: bool) -> bool:
    """Mark one copy a collectible or not, changing nothing else. False if there is no such copy."""
    return _set_flag(conn, copy_code, "collectible", collectible)


def same_book(conn: sqlite3.Connection, copy_code: str) -> list[dict]:
    """My other copies of the same book: the same work, or a work linked to the same Wikidata
    entry (a translation and the original). [{'copy_code', 'title', 'language', 'read'}]."""
    return [dict(r) for r in conn.execute(
        "SELECT c2.copy_code, e2.title, e2.language, c2.read FROM copy c "
        "JOIN edition e ON e.edition_id = c.edition_id JOIN work w ON w.work_id = e.work_id "
        "JOIN work w2 ON w2.work_id = w.work_id OR (w.wikidata_id IS NOT NULL AND w2.wikidata_id = w.wikidata_id) "
        "JOIN edition e2 ON e2.work_id = w2.work_id JOIN copy c2 ON c2.edition_id = e2.edition_id "
        "WHERE c.copy_code = ? AND c2.copy_code <> c.copy_code ORDER BY c2.copy_code", (copy_code,))]


def tidy_loan(book: BookInput, was: str | None = None) -> BookInput:
    """A borrower means the book is lent; a book that isn't lent has no borrower or date.

    `was` is the status before an edit: changing it from 'lent' to 'owned' is a return,
    even if the borrower's name is still in the form."""
    if (book.lent_to or "").strip() and book.status == "owned" and was != "lent":
        book = replace(book, status="lent")
    if book.status != "lent":
        book = replace(book, lent_to=None, lent_since=None)
    return book


def get_synopsis(conn, work_id: int, language: str | None) -> str | None:
    row = conn.execute("SELECT text FROM work_synopsis WHERE work_id = ? AND language = ?",
                       (work_id, synopsis_key(language))).fetchone()
    return row[0] if row else None


def set_synopsis(conn, work_id: int, language: str | None, text: str | None, source: str = "manual") -> bool:
    """Write (or with empty text, remove) a work's synopsis in one language. True if it changed."""
    key, text = synopsis_key(language), (text or "").strip() or None
    if text == get_synopsis(conn, work_id, key):
        return False
    if text is None:
        conn.execute("DELETE FROM work_synopsis WHERE work_id = ? AND language = ?", (work_id, key))
    else:
        conn.execute("INSERT INTO work_synopsis (work_id, language, text, source) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT (work_id, language) DO UPDATE SET text = excluded.text, "
                     "source = excluded.source, updated_at = datetime('now')", (work_id, key, text, source))
    return True


def synopses(conn, work_id: int, first: str | None = None) -> list[dict]:
    """All of a work's synopses, the one in language `first` at the top."""
    rows = [dict(r) for r in conn.execute(
        "SELECT language, text, source FROM work_synopsis WHERE work_id = ? ORDER BY language", (work_id,))]
    for r in rows:
        r["name"] = language_name(r["language"])
    return sorted(rows, key=lambda r: r["language"] != synopsis_key(first))


def _source_name(conn, record_id: int | None) -> str:
    if record_id is None:
        return "manual"
    row = conn.execute("SELECT source FROM source_record WHERE record_id = ?", (record_id,)).fetchone()
    return row[0] if row and row[0] in ("googlebooks", "openlibrary") else "manual"


def _save_photos(conn, paths: Paths, owner_id: int, code: str,
                 uploads: dict[str, Upload], owner: str = "copy_id") -> list[Path]:
    """Write photos to disk and the image table. Returns the files written.

    `owner` is 'copy_id' for a book or 'set_id' for a box set; `code` names the folder.
    """
    folder = paths.images / code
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
        conn.execute(f"DELETE FROM image WHERE {owner} = ? AND view = ?", (owner_id, view))
        conn.execute(
            f"INSERT INTO image ({owner}, view, path, sha256, original_name, width, height, taken_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (owner_id, view, f"{code}/{view}.jpg", prepared.sha256, upload.filename,
             prepared.width, prepared.height, prepared.taken_at),
        )
    return written


def _values(book: BookInput, names: tuple[str, ...]) -> list:
    out = []
    for n in names:
        v = getattr(book, n)
        out.append(int(v) if isinstance(v, bool) else (v if v != "" else None))
    return out


def prune_orphans(conn: sqlite3.Connection) -> None:
    """Remove rows nothing uses any more, so suggestions and lists stay clean.

    Order matters: editions without copies, then works without editions,
    then series without entries, then people without books.
    A book in the recycle bin (trash.py) still counts as a copy.
    Lookup responses (source_record) are kept: they act as a cache.
    """
    orphan_editions = ("SELECT edition_id FROM edition WHERE edition_id NOT IN (SELECT edition_id FROM copy) "
                       "AND edition_id NOT IN (SELECT edition_id FROM trash)")
    conn.execute(f"DELETE FROM series_entry WHERE edition_id IN ({orphan_editions})")
    conn.execute(f"DELETE FROM field_provenance WHERE entity = 'edition' AND entity_id IN ({orphan_editions})")
    conn.execute(f"DELETE FROM edition WHERE edition_id IN ({orphan_editions})")

    orphan_works = "SELECT work_id FROM work WHERE work_id NOT IN (SELECT work_id FROM edition)"
    conn.execute(f"DELETE FROM series_entry WHERE work_id IN ({orphan_works})")
    conn.execute(f"DELETE FROM field_provenance WHERE entity = 'work' AND entity_id IN ({orphan_works})")
    conn.execute(f"DELETE FROM work WHERE work_id IN ({orphan_works})")

    conn.execute("DELETE FROM series WHERE series_id NOT IN (SELECT series_id FROM series_entry) "
                 "AND series_id NOT IN (SELECT parent_id FROM series WHERE parent_id IS NOT NULL)")
    conn.execute("DELETE FROM contributor WHERE contributor_id NOT IN (SELECT contributor_id FROM work_contributor) "
                 "AND contributor_id NOT IN (SELECT contributor_id FROM edition_contributor)")


# ---------------------------------------------------------------- public API

def save_book(conn: sqlite3.Connection, paths: Paths, book: BookInput,
              uploads: dict[str, Upload] | None = None,
              sources: dict[str, int] | None = None,
              edition: int | None = None, new_edition: bool = False) -> str:
    """Add a new copy.

    If its ISBN is already here, the copy joins that edition when all their details are the
    same. Otherwise someone has to say, or SharedIsbn is raised:
    `edition` is the id of the edition this is another copy of. Its details are kept, and
    `book` only fills the ones it lacks. `new_edition` makes an edition of its own.

    `sources` maps form field names to the source_record that supplied them
    (from a lookup). Every other filled field is recorded as typed by hand.
    Returns the new copy code, e.g. 'B000012'.
    """
    if not book.title or not book.title.strip():
        raise ValueError("A title is required.")
    book = tidy_loan(book)
    uploads, sources = uploads or {}, sources or {}
    written: list[Path] = []
    try:
        with conn:
            known = _editions_with(conn, book.isbn13)
            if new_edition or not known:
                existing = None
            elif edition in known:
                existing = _edition_details(conn, edition)
            else:
                existing = next((d for d in (_edition_details(conn, e) for e in known) if all(
                    _same_value(d[n], getattr(book, n)) for n in TELLS_APART)), None)
                if existing is None:
                    _refuse_shared_isbn(conn, book.isbn13, known)
            edition_fields, work_fields = EDITION_FIELDS, WORK_FIELDS
            if existing:
                edition_id, work_id = existing["edition_id"], existing["work_id"]
                # What is already saved stays; the new copy only fills gaps.
                edition_fields = tuple(n for n in EDITION_FIELDS if existing[n] in (None, ""))
                work_fields = tuple(n for n in WORK_FIELDS if existing[n] in (None, ""))
                keep = {n: v for n, v in existing.items()
                        if v not in (None, "", []) and n not in ("edition_id", "work_id")}
                for prefix in SERIES_KINDS.values():        # a series and its number go together
                    if existing[f"{prefix}_series"]:
                        keep[f"{prefix}_number"] = existing[f"{prefix}_number"]
                book = replace(book, **keep)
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
            _set_people(conn, "edition_contributor", "edition_id", edition_id, "illustrator", book.illustrators)
            _set_series(conn, work_id, edition_id, book)

            copy_id, copy_code = _next_copy(conn)
            conn.execute(
                f"INSERT INTO copy (copy_id, copy_code, edition_id, {', '.join(COPY_FIELDS)}) "
                f"VALUES (?, ?, ?, {', '.join('?' * len(COPY_FIELDS))})",
                (copy_id, copy_code, edition_id, *_values(book, COPY_FIELDS)))
            _set_membership(conn, copy_id, book)

            conn.execute("INSERT INTO isbn_capture (copy_id, method, raw_value) VALUES (?, ?, ?)",
                         (copy_id, book.isbn_method if book.isbn13 else "none", book.isbn13))

            manual_id = conn.execute(
                "INSERT INTO source_record (source, query_isbn13, found) VALUES ('manual', ?, 1)",
                (book.isbn13,)).lastrowid
            _record_provenance(conn, "edition", edition_id, book, edition_fields, sources, manual_id)
            _record_provenance(conn, "work", work_id, book, work_fields, sources, manual_id)
            if (book.synopsis or "").strip() and not (existing and existing["synopsis"]):
                set_synopsis(conn, work_id, book.language, book.synopsis,
                             _source_name(conn, sources.get("synopsis")))

            written = _save_photos(conn, paths, copy_id, copy_code, uploads)
            prune_orphans(conn)
        return copy_code
    except Exception:
        for f in written:          # the database rolled back; remove the files too
            f.unlink(missing_ok=True)
        raise


def _refuse_shared_isbn(conn, isbn13: str, others: list[int]) -> None:
    """Say which book has the ISBN, as it may be out of sight in the recycle bin."""
    title = conn.execute("SELECT title FROM edition WHERE edition_id = ?", (others[0],)).fetchone()[0]
    row = conn.execute("SELECT copy_code FROM copy WHERE edition_id = ? ORDER BY copy_id", (others[0],)).fetchone()
    where = f"({row[0]})" if row else "in the recycle bin"
    raise SharedIsbn(f"ISBN {isbn13} already belongs to “{title}” {where}.")


def _own_edition(conn: sqlite3.Connection, copy_id: int, edition_id: int, work_id: int) -> tuple[int, int]:
    """Give one copy an edition and work of its own, starting as exact copies of the ones it shares.
    Returns their ids. The Wikidata link of the edition is left behind: it names one edition."""
    def duplicate(table: str, key: str, old: int, **changes) -> int:
        names = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})") if r["name"] != key]
        row = dict(conn.execute(f"SELECT {', '.join(names)} FROM {table} WHERE {key} = ?", (old,)).fetchone())
        row.update(changes)
        return conn.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                            [row[n] for n in names]).lastrowid

    new_work = duplicate("work", "work_id", work_id)
    new_edition = duplicate("edition", "edition_id", edition_id, work_id=new_work, wikidata_id=None)
    for entity, old, new in (("work", work_id, new_work), ("edition", edition_id, new_edition)):
        conn.execute(f"INSERT INTO {entity}_contributor ({entity}_id, contributor_id, role, position) "
                     f"SELECT ?, contributor_id, role, position FROM {entity}_contributor WHERE {entity}_id = ?",
                     (new, old))
        conn.execute(f"INSERT INTO series_entry (series_id, {entity}_id, position_label, sort_key) "
                     f"SELECT series_id, ?, position_label, sort_key FROM series_entry WHERE {entity}_id = ?",
                     (new, old))
        conn.execute("INSERT INTO field_provenance (entity, entity_id, field, record_id, rule, set_at) "
                     "SELECT entity, ?, field, record_id, rule, set_at FROM field_provenance "
                     "WHERE entity = ? AND entity_id = ?", (new, entity, old))
    conn.execute("INSERT INTO work_synopsis (work_id, language, text, source, updated_at) "
                 "SELECT ?, language, text, source, updated_at FROM work_synopsis WHERE work_id = ?",
                 (new_work, work_id))
    conn.execute("UPDATE copy SET edition_id = ? WHERE copy_id = ?", (new_edition, copy_id))
    return new_edition, new_work


def update_book(conn: sqlite3.Connection, paths: Paths, copy_code: str, book: BookInput,
                uploads: dict[str, Upload] | None = None, sources: dict[str, int] | None = None,
                share_isbn: bool = False, separate: bool = False) -> None:
    """Change a copy, its edition and its work. Photos given in `uploads` replace the old ones.

    Provenance changes only for fields whose value changed: to the lookup record in
    `sources` if given (see refill.py), otherwise to 'manual'.
    Note: edition and work are shared by all copies of that edition, unless `separate`:
    then this copy first gets its own, and the other copies stay as they are.
    Raises SharedIsbn if the ISBN is changed to one another edition has, unless `share_isbn`.
    """
    row = conn.execute("SELECT c.copy_id, e.edition_id, e.work_id FROM copy c "
                       "JOIN edition e USING (edition_id) WHERE c.copy_code = ?", (copy_code,)).fetchone()
    if row is None:
        raise KeyError(copy_code)
    copy_id, edition_id, work_id = row
    own_isbn = conn.execute("SELECT isbn13 FROM edition WHERE edition_id = ?", (edition_id,)).fetchone()[0]
    others = [e for e in _editions_with(conn, book.isbn13) if e != edition_id]
    if others and book.isbn13 != own_isbn and not share_isbn:
        _refuse_shared_isbn(conn, book.isbn13, others)
    book = tidy_loan(book, conn.execute("SELECT status FROM copy WHERE copy_id = ?", (copy_id,)).fetchone()[0])
    sources = sources or {}
    before = {
        "edition": dict(conn.execute(f"SELECT {', '.join(EDITION_FIELDS)} FROM edition WHERE edition_id = ?",
                                     (edition_id,)).fetchone()),
        "work": dict(conn.execute(f"SELECT {', '.join(WORK_FIELDS)} FROM work WHERE work_id = ?",
                                  (work_id,)).fetchone()),
    }
    old_language = before["edition"]["language"]
    with conn:
        if separate and shares_edition_with(conn, copy_code):
            edition_id, work_id = _own_edition(conn, copy_id, edition_id, work_id)
        if synopsis_key(old_language) != synopsis_key(book.language) and \
                (book.synopsis or "").strip() == (get_synopsis(conn, work_id, old_language) or ""):
            set_synopsis(conn, work_id, old_language, None)      # moved to the new language below
        set_synopsis(conn, work_id, book.language, book.synopsis, _source_name(conn, sources.get("synopsis")))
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
        _set_people(conn, "edition_contributor", "edition_id", edition_id, "illustrator", book.illustrators)
        _set_series(conn, work_id, edition_id, book)
        _set_membership(conn, copy_id, book)
        manual_id = conn.execute(
            "INSERT INTO source_record (source, query_isbn13, found) VALUES ('manual', ?, 1)",
            (book.isbn13,)).lastrowid
        for entity, entity_id, names in (("edition", edition_id, EDITION_FIELDS), ("work", work_id, WORK_FIELDS)):
            changed = tuple(n for n in names if getattr(book, n) != before[entity][n])
            _record_provenance(conn, entity, entity_id, book, changed, sources, manual_id)
        _save_photos(conn, paths, copy_id, copy_code, uploads or {})
        prune_orphans(conn)


def _people_and_series(conn: sqlite3.Connection, edition_id: int, work_id: int) -> dict:
    """The people and series of one edition and its work, under BookInput's names."""
    book = {}
    people = lambda table, key, kid, role: [r[0] for r in conn.execute(
        f"SELECT p.name FROM {table} t JOIN contributor p USING (contributor_id) "
        f"WHERE t.{key} = ? AND t.role = ? ORDER BY t.position", (kid, role))]
    book["authors"] = people("work_contributor", "work_id", work_id, "author")
    book["translators"] = people("edition_contributor", "edition_id", edition_id, "translator")
    book["illustrators"] = people("edition_contributor", "edition_id", edition_id, "illustrator")
    for kind, prefix in SERIES_KINDS.items():
        row = conn.execute(
            "SELECT s.name, se.position_label FROM series_entry se JOIN series s USING (series_id) "
            "WHERE (se.work_id = ? OR se.edition_id = ?) AND s.kind = ?",
            (work_id, edition_id, kind)).fetchone()
        book[f"{prefix}_series"], book[f"{prefix}_number"] = row or (None, None)
    return book


# What tells editions apart. Not the "about" and "sort as" texts, which are my own wording.
TELLS_APART = ("title", "subtitle", "authors", "translators", "illustrators", "publisher", "imprint",
               "publication_year", "language", "format", "pages", "edition_statement", "printing",
               "publisher_series", "publisher_number", "story_series", "story_number")


class SharedIsbn(ValueError):
    """The ISBN is already in the catalogue, and only a person can say if it is the same edition."""


def _editions_with(conn: sqlite3.Connection, isbn13: str | None) -> list[int]:
    """The editions with this ISBN, oldest first. Publishers do reuse them, so there may be several."""
    return [r[0] for r in conn.execute("SELECT edition_id FROM edition WHERE isbn13 = ? ORDER BY edition_id",
                                       (isbn13,))] if isbn13 else []


def _edition_details(conn: sqlite3.Connection, edition_id: int) -> dict:
    """Everything a new copy of this edition shares with the ones already here, under BookInput's names."""
    row = conn.execute(
        f"SELECT e.edition_id, e.work_id, {', '.join(f'e.{n}' for n in EDITION_FIELDS)}, "
        f"{', '.join(f'w.{n}' for n in WORK_FIELDS)} FROM edition e JOIN work w USING (work_id) "
        "WHERE e.edition_id = ?", (edition_id,)).fetchone()
    details = dict(row)
    details.update(_people_and_series(conn, edition_id, row["work_id"]))
    details["synopsis"] = get_synopsis(conn, row["work_id"], row["language"])
    return details


def _same_value(a, b) -> bool:
    return (a or None) == (b or None)


def editions_with_isbn(conn: sqlite3.Connection, isbn13: str | None) -> list[dict]:
    """The editions already here with this ISBN: their details, plus `copies` (codes) and
    `front` (a cover photo). `copies` is empty if the only copies are in the recycle bin."""
    out = []
    for edition_id in _editions_with(conn, isbn13):
        details = _edition_details(conn, edition_id)
        details["copies"] = [r[0] for r in conn.execute(
            "SELECT copy_code FROM copy WHERE edition_id = ? ORDER BY copy_id", (edition_id,))]
        front = conn.execute("SELECT i.path FROM image i JOIN copy c USING (copy_id) WHERE c.edition_id = ? "
                             "AND i.view = 'front' ORDER BY c.copy_id LIMIT 1", (edition_id,)).fetchone()
        details["front"] = front[0] if front else None
        out.append(details)
    return out


def kept_details(conn: sqlite3.Connection, edition_id: int, book: BookInput) -> list[str]:
    """The fields where `book` disagrees with this edition, so adding it as a copy keeps the edition's."""
    old = _edition_details(conn, edition_id)
    return [n for n in TELLS_APART if not _same_value(old[n], getattr(book, n))
            and getattr(book, n) and old[n]]


def shares_edition_with(conn: sqlite3.Connection, copy_code: str) -> list[str]:
    """The other copies of the same edition, including any in the recycle bin."""
    return [r[0] for r in conn.execute(
        "SELECT o.copy_code FROM (SELECT copy_code, edition_id FROM copy UNION ALL "
        "SELECT copy_code, edition_id FROM trash) o "
        "WHERE o.edition_id = (SELECT edition_id FROM copy WHERE copy_code = ?) AND o.copy_code <> ? "
        "ORDER BY o.copy_code", (copy_code, copy_code))]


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
    book.update(_people_and_series(conn, book["edition_id"], book["work_id"]))
    in_set = conn.execute(
        "SELECT b.set_code, b.title, b.location, b.place, c.set_position, "
        "(SELECT count(*) FROM copy x WHERE x.set_id = b.set_id) "
        "FROM copy c JOIN box_set b USING (set_id) WHERE c.copy_id = ?", (book["copy_id"],)).fetchone()
    book["set_code"], book["set_title"], set_location, set_place, book["set_position"], book["set_size"] = \
        in_set or (None, None, None, None, None, 0)
    if in_set and (set_location or set_place):    # the set's place and location are the book's
        book["location"], book["place"] = set_location, set_place
    book["signed"] = bool(book["signed"])
    book["read"] = bool(book["read"])
    book["collectible"] = bool(book["collectible"])
    book["photos"] = {r[0]: r[1] for r in conn.execute(
        "SELECT view, path FROM image WHERE copy_id = ?", (book["copy_id"],))}
    book["synopsis"] = get_synopsis(conn, book["work_id"], book["language"])
    book["synopses"] = synopses(conn, book["work_id"], book["language"])
    return book


def book_input_from(data: dict) -> BookInput:
    """Build a BookInput from a dict (for example a loaded book), ignoring extra keys."""
    names = {f.name for f in fields(BookInput)}
    return BookInput(**{k: v for k, v in data.items() if k in names})


_AUTHORS = ("(SELECT group_concat(p.name, ', ') FROM work_contributor wc "
            "JOIN contributor p USING (contributor_id) "
            "WHERE wc.work_id = e.work_id AND wc.role = 'author' ORDER BY wc.position)")
# The series shown on a card: the story series if there is one, otherwise the publisher series.
_SERIES = ("SELECT {col} FROM series_entry se JOIN series s USING (series_id) "
           "WHERE se.work_id = e.work_id OR se.edition_id = e.edition_id "
           "ORDER BY s.kind = 'publisher' LIMIT 1")
# A book in a box set is wherever the set is.
_LOCATION = ("CASE WHEN c.set_id IS NOT NULL AND EXISTS (SELECT 1 FROM box_set b WHERE b.set_id = c.set_id "
             "AND (b.location IS NOT NULL OR b.place IS NOT NULL)) "
             "THEN (SELECT b.{col} FROM box_set b WHERE b.set_id = c.set_id) ELSE c.{col} END")
_SHELF, _PLACE = _LOCATION.format(col="location"), _LOCATION.format(col="place")
# The library's filters, in the order they are shown; `show` is one of SHOW or 'duplicates'.
LIST_FILTERS = ("q", "author", "series", "place", "location", "show")
SHOW = {"unread": "c.read = 0", "read": "c.read = 1", "lent": "c.status = 'lent'",
        "gone": "c.status = 'gone'", "owned": "c.status = 'owned'", "collectible": "c.collectible = 1"}
SORTS = {
    "recent": "c.copy_id DESC",
    "title": "title_sort_key(e.title, e.language, e.sort_title), c.copy_id",
    # by the first author's surname (or their 'sort as' value), then title
    "author": ("(SELECT name_sort_key(p.name, p.sort_name) FROM work_contributor wc "
               "JOIN contributor p USING (contributor_id) "
               "WHERE wc.work_id = e.work_id AND wc.role = 'author' ORDER BY wc.position LIMIT 1), "
               "title_sort_key(e.title, e.language, e.sort_title)"),
}


def _plain(value):
    """A detail ready to compare: case, accents, punctuation and the order of names don't count."""
    if isinstance(value, list):
        return frozenset(filter(None, map(_plain, value)))
    text = db.fold(value)
    return " ".join(re.findall(r"\w+", text)) or text.strip()


def _same_edition(a: dict, b: dict) -> bool:
    """Whether two editions, compared by their _plain details, look like one entered twice.

    With one ISBN on both, someone has said they are different editions, so every detail must
    match, blanks included. Otherwise a blank is only something not typed, and just the title and
    authors must match, with nothing else disagreeing."""
    if a["title"] != b["title"] or a["authors"] != b["authors"]:
        return False
    if a["isbn13"] and a["isbn13"] == b["isbn13"]:
        return all(a[n] == b[n] for n in TELLS_APART)
    return all(a[n] == b[n] or not a[n] or not b[n] for n in ("isbn13", *TELLS_APART))


def duplicates(conn: sqlite3.Connection) -> dict[str, int]:
    """The copies I have more than once: {copy code: number of its group}.

    Copies of one edition, and copies whose editions look the same (_same_edition): without an
    ISBN, every book added gets an edition of its own. Books that are gone don't count."""
    copies: dict[int, list[str]] = {}
    titles: dict[str, list[int]] = {}
    for code, edition_id, title in conn.execute(
            "SELECT c.copy_code, c.edition_id, e.title FROM copy c JOIN edition e USING (edition_id) "
            "WHERE c.status <> 'gone' ORDER BY c.copy_id"):
        if edition_id not in copies:
            titles.setdefault(_plain(title), []).append(edition_id)
        copies.setdefault(edition_id, []).append(code)
    group = {edition_id: edition_id for edition_id in copies}
    for editions in titles.values():
        if len(editions) < 2:
            continue
        details = {e: {n: _plain(v) for n, v in _edition_details(conn, e).items()} for e in editions}
        for i, a in enumerate(editions):
            for b in editions[i + 1:]:
                if group[a] != group[b] and _same_edition(details[a], details[b]):
                    old, new = group[b], group[a]
                    group.update({e: new for e in editions if group[e] == old})
    together: dict[int, list[str]] = {}
    for edition_id, codes in copies.items():
        together.setdefault(group[edition_id], []).extend(codes)
    return {code: g for g, codes in together.items() if len(codes) > 1 for code in codes}


def other_copies(conn: sqlite3.Connection, copy_code: str) -> list[dict]:
    """The duplicates of one copy, oldest first, as list_books gives them."""
    group = duplicates(conn)
    if copy_code not in group:
        return []
    return sorted((b for b in list_books(conn) if b["copy_code"] != copy_code
                   and group.get(b["copy_code"]) == group[copy_code]), key=lambda b: b["copy_code"])


def list_books(conn: sqlite3.Connection, q: str | None = None, author: str | None = None,
               series: str | None = None, location: str | None = None,
               sort: str = "recent", place: str | None = None, show: str | None = None) -> list[dict]:
    """Copies for the library page, optionally searched and filtered.

    q        – words to find in title, subtitle, author, series, publisher or ISBN
               (case and accents ignored; every word must match somewhere)
    author, series, location – exact names, from the links on book pages
    sort     – 'recent', 'title' or 'author'; a series filter sorts by series number
    show     – one of SHOW, or 'duplicates', which keeps the copies of a book side by side
    """
    where, params = [], []
    for word in (q or "").split():
        like = f"%{word}%"
        where.append(
            "(fold(e.title || ' ' || coalesce(e.subtitle, '') || ' ' || coalesce(e.publisher, '')) LIKE fold(?) "
            "OR coalesce(e.isbn13, '') LIKE ? "
            "OR EXISTS (SELECT 1 FROM work_contributor wc JOIN contributor p USING (contributor_id) "
            "           WHERE wc.work_id = e.work_id AND (fold(p.name) LIKE fold(?) OR EXISTS ("
            "             SELECT 1 FROM contributor_name n WHERE n.contributor_id = p.contributor_id "
            "             AND fold(n.name) LIKE fold(?)))) "
            "OR EXISTS (SELECT 1 FROM series_entry se JOIN series s USING (series_id) "
            "           WHERE (se.work_id = e.work_id OR se.edition_id = e.edition_id) AND fold(s.name) LIKE fold(?)) "
            "OR EXISTS (SELECT 1 FROM box_set b WHERE b.set_id = c.set_id AND fold(b.title) LIKE fold(?)))")
        params += [like, like, like, like, like, like]
    if author:
        where.append("EXISTS (SELECT 1 FROM work_contributor wc JOIN contributor p USING (contributor_id) "
                     "WHERE wc.work_id = e.work_id AND wc.role = 'author' AND p.name = ?)")
        params.append(author)
    if series:
        where.append("EXISTS (SELECT 1 FROM series_entry se JOIN series s USING (series_id) "
                     "WHERE (se.work_id = e.work_id OR se.edition_id = e.edition_id) AND s.name = ?)")
        params.append(series)
    if place:
        where.append(f"{_PLACE} = ?")
        params.append(place)
    if location:
        where.append(f"{_SHELF} = ?")
        params.append(location)
    if show in SHOW:
        where.append(SHOW[show])

    order = SORTS.get(sort, SORTS["recent"])
    if series:
        order = ("(SELECT se.sort_key FROM series_entry se JOIN series s USING (series_id) "
                 "WHERE (se.work_id = e.work_id OR se.edition_id = e.edition_id) AND s.name = ?) IS NULL, "
                 "(SELECT se.sort_key FROM series_entry se JOIN series s USING (series_id) "
                 "WHERE (se.work_id = e.work_id OR se.edition_id = e.edition_id) AND s.name = ?), " + order)
        params += [series, series]

    rows = conn.execute(
        f"SELECT c.copy_code, e.title, e.publisher, e.publication_year, e.isbn13, {_SHELF} AS location, "
        f"{_PLACE} AS place, c.status, c.lent_to, c.read, c.collectible, "
        f"{_AUTHORS} AS authors, "
        f"({_SERIES.format(col='s.name')}) AS series_name, "
        f"({_SERIES.format(col='se.position_label')}) AS series_position, "
        "(SELECT path FROM image i WHERE i.copy_id = c.copy_id AND i.view = 'front') AS front "
        "FROM copy c JOIN edition e USING (edition_id) "
        + (f"WHERE {' AND '.join(where)} " if where else "")
        + f"ORDER BY {order}", params).fetchall()
    books = [dict(r) for r in rows]
    if show == "duplicates":
        group = duplicates(conn)
        books = [b for b in books if b["copy_code"] in group]
        first: dict[int, int] = {}               # where each group's first book is in the list
        for i, b in enumerate(books):
            first.setdefault(group[b["copy_code"]], i)
        books.sort(key=lambda b: first[group[b["copy_code"]]])
    return books


def matches(query: str | None, *texts) -> bool:
    """True if every word of the query is in the texts, ignoring case and accents.
    An empty query matches everything."""
    words = db.fold(query or "").split()
    haystack = db.fold(" ".join(t for t in texts if t))
    return all(w in haystack for w in words)


def list_series(conn: sqlite3.Connection, q: str | None = None) -> list[dict]:
    """Every series, with how many of my copies belong to it; only those matching q if given."""
    rows = conn.execute(
        "SELECT s.series_id, s.name, s.kind, count(DISTINCT c.copy_id) AS copies FROM series s "
        "JOIN series_entry se USING (series_id) "
        "JOIN edition e ON e.edition_id = se.edition_id OR e.work_id = se.work_id "
        "JOIN copy c ON c.edition_id = e.edition_id "
        "GROUP BY s.series_id ORDER BY title_sort_key(s.name, NULL, NULL)").fetchall()
    return [dict(r) for r in rows if matches(q, r["name"])]


def list_authors(conn: sqlite3.Connection, q: str | None = None) -> list[dict]:
    """Every author, with how many copies, sorted by surname or by their 'sort as' value.
    With q, only those whose name or one of their other names matches."""
    rows = conn.execute(
        "SELECT p.contributor_id, p.name, p.sort_name, p.wikidata_id, count(DISTINCT c.copy_id) AS copies "
        "FROM contributor p "
        "JOIN work_contributor wc USING (contributor_id) "
        "JOIN edition e ON e.work_id = wc.work_id "
        "JOIN copy c ON c.edition_id = e.edition_id "
        "WHERE wc.role = 'author' GROUP BY p.contributor_id "
        "ORDER BY name_sort_key(p.name, p.sort_name)").fetchall()
    if not (q or "").strip():
        return [dict(r) for r in rows]
    others: dict[int, list[str]] = {}
    for cid, name in conn.execute("SELECT contributor_id, name FROM contributor_name"):
        others.setdefault(cid, []).append(name)
    return [dict(r) for r in rows if matches(q, r["name"], *others.get(r["contributor_id"], []))]


def get_contributor(conn: sqlite3.Connection, contributor_id: int) -> dict | None:
    row = conn.execute("SELECT contributor_id, name, sort_name FROM contributor WHERE contributor_id = ?",
                       (contributor_id,)).fetchone()
    return dict(row) if row else None


def rename_contributor(conn: sqlite3.Connection, contributor_id: int, name: str,
                       sort_name: str | None) -> int:
    """Rename a person everywhere, and set how they sort.

    If another person already has the new name, the two are merged: every book
    moves to that person, and this one is removed. Returns the id that remains.
    """
    name = name.strip()
    sort_name = (sort_name or "").strip() or None
    if not name:
        raise ValueError("A name is required.")
    with conn:
        other = conn.execute("SELECT contributor_id FROM contributor WHERE name = ? AND contributor_id <> ?",
                             (name, contributor_id)).fetchone()
        if other is None:
            conn.execute("UPDATE contributor SET name = ?, sort_name = ? WHERE contributor_id = ?",
                         (name, sort_name, contributor_id))
            return contributor_id
        target = other[0]
        old_name = conn.execute("SELECT name FROM contributor WHERE contributor_id = ?", (contributor_id,)).fetchone()[0]
        # The old name stays as one of the person's other names, so a later lookup
        # that says it finds this person instead of making the duplicate again.
        conn.execute("INSERT OR IGNORE INTO contributor_name (contributor_id, name, source) VALUES (?, ?, 'merge')",
                     (target, old_name))
        conn.execute("UPDATE OR IGNORE contributor_name SET contributor_id = ? WHERE contributor_id = ?",
                     (target, contributor_id))
        for table in ("work_contributor", "edition_contributor"):
            # OR IGNORE: if both people were on the same book, keep one link, then drop the rest.
            conn.execute(f"UPDATE OR IGNORE {table} SET contributor_id = ? WHERE contributor_id = ?",
                         (target, contributor_id))
            conn.execute(f"DELETE FROM {table} WHERE contributor_id = ?", (contributor_id,))
        if sort_name:
            conn.execute("UPDATE contributor SET sort_name = ? WHERE contributor_id = ?", (sort_name, target))
        prune_orphans(conn)
        return target


# ---------------------------------------------------------------- series editing

def get_series(conn: sqlite3.Connection, series_id: int) -> dict | None:
    row = conn.execute("SELECT series_id, name, kind FROM series WHERE series_id = ?", (series_id,)).fetchone()
    return dict(row) if row else None


def _change_kind(conn, series_id: int, kind: str) -> None:
    """Move a series' entries between works (story series) and editions (publisher series)."""
    if kind == "publisher":
        # One entry per edition of each work, keeping the number.
        conn.execute(
            "INSERT INTO series_entry (series_id, edition_id, position_label, sort_key) "
            "SELECT se.series_id, e.edition_id, se.position_label, se.sort_key "
            "FROM series_entry se JOIN edition e ON e.work_id = se.work_id "
            "WHERE se.series_id = ? AND se.work_id IS NOT NULL", (series_id,))
        conn.execute("DELETE FROM series_entry WHERE series_id = ? AND work_id IS NOT NULL", (series_id,))
    else:
        # One entry per work; if several editions of a work were listed, keep the first.
        conn.execute(
            # (SQLite takes the other columns from the row that has the min().)
            "INSERT INTO series_entry (series_id, work_id, position_label, sort_key) "
            "SELECT series_id, work_id, position_label, sort_key FROM ("
            "  SELECT se.series_id, e.work_id, se.position_label, se.sort_key, min(se.series_entry_id) "
            "  FROM series_entry se JOIN edition e ON e.edition_id = se.edition_id "
            "  WHERE se.series_id = ? AND se.edition_id IS NOT NULL GROUP BY e.work_id)", (series_id,))
        conn.execute("DELETE FROM series_entry WHERE series_id = ? AND edition_id IS NOT NULL", (series_id,))
    conn.execute("UPDATE series SET kind = ? WHERE series_id = ?", (kind, series_id))


def edit_series(conn: sqlite3.Connection, series_id: int, name: str, kind: str) -> int:
    """Rename a series and set its kind.

    If another series of that kind already has the new name, the two are merged:
    every book moves to that series, keeping its number. Returns the id that remains.
    """
    name = name.strip()
    if not name:
        raise ValueError("A name is required.")
    if kind not in ("narrative", "publisher"):
        raise ValueError(f"Unknown kind: {kind}")
    with conn:
        if get_series(conn, series_id)["kind"] != kind:
            # A book has at most one series of each kind.
            clash = conn.execute(
                "SELECT count(*) FROM series_entry se JOIN edition e ON e.work_id = se.work_id OR e.edition_id = se.edition_id "
                "WHERE se.series_id = ? AND EXISTS (SELECT 1 FROM series_entry o JOIN series s USING (series_id) "
                "WHERE s.kind = ? AND (o.work_id = e.work_id OR o.edition_id = e.edition_id))",
                (series_id, kind)).fetchone()[0]
            if clash:
                label = "story" if kind == "narrative" else "publisher"
                raise ValueError(f"Some books in this series already have a {label} series, "
                                 f"so it cannot become one.")
            _change_kind(conn, series_id, kind)
        other = conn.execute("SELECT series_id FROM series WHERE name = ? AND kind = ? AND series_id <> ?",
                             (name, kind, series_id)).fetchone()
        if other is None:
            conn.execute("UPDATE series SET name = ? WHERE series_id = ?", (name, series_id))
            return series_id
        target = other[0]
        # Books already in the target series keep their entry there.
        conn.execute(
            "DELETE FROM series_entry WHERE series_id = ? AND EXISTS (SELECT 1 FROM series_entry t "
            "WHERE t.series_id = ? AND (t.work_id = series_entry.work_id OR t.edition_id = series_entry.edition_id))",
            (series_id, target))
        conn.execute("UPDATE series_entry SET series_id = ? WHERE series_id = ?", (target, series_id))
        prune_orphans(conn)
        return target


# ---------------------------------------------------------------- batch editing

BATCH_STATUSES = ("owned", "lent", "gone")
BATCH_CONDITIONS = ("fine", "very_good", "good", "fair", "poor")
BATCH_COPY_FIELDS = ("place", "location", "status", "condition", "acquired_from", "acquired_date",
                     "lent_to", "lent_since")
BATCH_EDITION_FIELDS = ("publisher", "imprint", "publication_year", "language", "format", "edition_statement")
# role -> (link table, key column): authors belong to the work, the others to the edition
PEOPLE_ROLES = {"author": ("work_contributor", "work_id"),
                "translator": ("edition_contributor", "edition_id"),
                "illustrator": ("edition_contributor", "edition_id")}


@dataclass
class BatchChange:
    """What to change on several copies at once. None (or empty) means leave as it is."""
    # my copies
    place: str | None = None
    location: str | None = None
    status: str | None = None
    lent_to: str | None = None
    lent_since: str | None = None
    read: str | None = None                   # 'yes' or 'no'
    collectible: str | None = None            # 'yes' or 'no'
    condition: str | None = None
    acquired_from: str | None = None
    acquired_date: str | None = None
    # edition
    publisher: str | None = None
    imprint: str | None = None
    publication_year: int | None = None
    language: str | None = None
    format: str | None = None
    edition_statement: str | None = None
    # people: add a name, remove one, or both to replace one with the other in place
    people_role: str = "author"
    people_add: str | None = None
    people_remove: str | None = None
    # series
    series_name: str | None = None
    series_kind: str = "narrative"
    remove_from_series: bool = False          # of the kind above
    # box set
    set_code: str | None = None
    remove_from_set: bool = False

    def is_empty(self) -> bool:
        return not any(getattr(self, n) for n in BATCH_COPY_FIELDS + BATCH_EDITION_FIELDS + ("read", "collectible",

            "people_add", "people_remove", "series_name", "remove_from_series", "set_code", "remove_from_set"))


def _change_person(conn, work_id: int, edition_id: int, role: str,
                   add: str | None, remove: str | None) -> None:
    """Add, remove or replace one person in one role on one book.

    Replace (both names): the new name takes the old one's place in the credits;
    books that don't credit the old name are left alone.
    """
    table, key = PEOPLE_ROLES[role]
    key_id = work_id if key == "work_id" else edition_id
    linked = lambda name: conn.execute(
        f"SELECT t.contributor_id, t.position FROM {table} t JOIN contributor p USING (contributor_id) "
        f"WHERE t.{key} = ? AND t.role = ? AND p.name = ?", (key_id, role, name)).fetchone()
    old = linked(remove) if remove else None
    if remove and add:
        if old is None or remove == add:
            return
        new_id = _contributor_id(conn, add)
        # OR IGNORE: if the book already credits the new name, just drop the old one.
        conn.execute(f"UPDATE OR IGNORE {table} SET contributor_id = ? WHERE {key} = ? AND role = ? AND contributor_id = ?",
                     (new_id, key_id, role, old[0]))
        conn.execute(f"DELETE FROM {table} WHERE {key} = ? AND role = ? AND contributor_id = ?", (key_id, role, old[0]))
    elif remove:
        if old:
            conn.execute(f"DELETE FROM {table} WHERE {key} = ? AND role = ? AND contributor_id = ?",
                         (key_id, role, old[0]))
    elif add and linked(add) is None:
        last = conn.execute(f"SELECT max(position) FROM {table} WHERE {key} = ? AND role = ?",
                            (key_id, role)).fetchone()[0] or 0
        conn.execute(f"INSERT INTO {table} ({key}, contributor_id, role, position) VALUES (?, ?, ?, ?)",
                     (key_id, _contributor_id(conn, add), role, last + 1))


def batch_update(conn: sqlite3.Connection, copy_codes: list[str], change: BatchChange) -> int:
    """Apply one change to many copies. Returns how many copies were found.

    Edition fields, series and people belong to the edition or work, so other copies of
    the same edition change with them. Moving books to a series keeps each book's number.
    """
    if change.status and change.status not in BATCH_STATUSES:
        raise ValueError(f"Unknown status: {change.status}")
    if change.condition and change.condition not in BATCH_CONDITIONS:
        raise ValueError(f"Unknown condition: {change.condition}")
    if change.people_role not in PEOPLE_ROLES:
        raise ValueError(f"Unknown role: {change.people_role}")
    set_id = None
    if change.set_code:
        set_id = find_set(conn, change.set_code)
        if set_id is None:
            raise ValueError(f"No box set called {change.set_code}.")
    if change.read not in (None, "yes", "no"):
        raise ValueError(f"Read must be yes or no, not {change.read}")
    if change.collectible not in (None, "yes", "no"):
        raise ValueError(f"Collectible must be yes or no, not {change.collectible}")
    copy_changes = {n: getattr(change, n) for n in BATCH_COPY_FIELDS if getattr(change, n)}
    if change.lent_to and not change.status:
        copy_changes["status"] = "lent"            # lending: a borrower means lent
    if copy_changes.get("status") in ("owned", "gone"):
        copy_changes.update(lent_to=None, lent_since=None)     # returned (or gone): no borrower
    if change.read:
        copy_changes["read"] = int(change.read == "yes")
    if change.collectible:
        copy_changes["collectible"] = int(change.collectible == "yes")
    edition_changes = {n: getattr(change, n) for n in BATCH_EDITION_FIELDS if getattr(change, n)}
    q = ",".join("?" * len(copy_codes))
    rows = conn.execute(f"SELECT c.copy_id, e.edition_id, e.work_id FROM copy c "
                        f"JOIN edition e USING (edition_id) WHERE c.copy_code IN ({q})", copy_codes).fetchall() \
        if copy_codes else []
    with conn:
        manual_id = None
        if edition_changes and rows:
            manual_id = conn.execute("INSERT INTO source_record (source, found) VALUES ('manual', 1)").lastrowid
        for copy_id, edition_id, work_id in rows:
            if copy_changes:
                conn.execute(f"UPDATE copy SET {', '.join(f'{n} = ?' for n in copy_changes)}, "
                             "updated_at = datetime('now') WHERE copy_id = ?", (*copy_changes.values(), copy_id))
            if edition_changes:
                conn.execute(f"UPDATE edition SET {', '.join(f'{n} = ?' for n in edition_changes)}, "
                             "updated_at = datetime('now') WHERE edition_id = ?", (*edition_changes.values(), edition_id))
                for name in edition_changes:
                    conn.execute("INSERT OR REPLACE INTO field_provenance (entity, entity_id, field, record_id, rule) "
                                 "VALUES ('edition', ?, ?, ?, 'manual')", (edition_id, name, manual_id))
            if change.people_add or change.people_remove:
                _change_person(conn, work_id, edition_id, change.people_role,
                               change.people_add, change.people_remove)
            if change.remove_from_series or change.series_name:
                kind = change.series_kind if change.series_kind in SERIES_KINDS else "narrative"
                _set_one_series(conn, work_id, edition_id, kind,
                                None if change.remove_from_series else change.series_name,
                                _series_number(conn, work_id, edition_id, kind))
            if change.remove_from_set:
                conn.execute("UPDATE copy SET set_id = NULL, set_position = NULL WHERE copy_id = ?", (copy_id,))
            elif set_id is not None:
                current = conn.execute("SELECT set_id FROM copy WHERE copy_id = ?", (copy_id,)).fetchone()[0]
                if current != set_id:
                    conn.execute("UPDATE copy SET set_id = ?, set_position = ? WHERE copy_id = ?",
                                 (set_id, _next_set_position(conn, set_id), copy_id))
        prune_orphans(conn)
    return len(rows)


# ---------------------------------------------------------------- box sets

SET_FIELDS = ("title", "subtitle", "isbn13", "publisher", "publication_year", "place", "location", "notes")


@dataclass
class SetInput:
    """A box set. Only the title is required."""
    title: str
    subtitle: str | None = None
    isbn13: str | None = None
    publisher: str | None = None
    publication_year: int | None = None
    place: str | None = None
    location: str | None = None
    notes: str | None = None


def _next_set_code(conn: sqlite3.Connection) -> str:
    last = conn.execute("SELECT max(set_id) FROM box_set").fetchone()[0] or 0
    return f"S{last + 1:04d}"


def _set_id(conn, set_code: str) -> int:
    row = conn.execute("SELECT set_id FROM box_set WHERE set_code = ?", (set_code,)).fetchone()
    if row is None:
        raise KeyError(set_code)
    return row[0]


def save_set(conn: sqlite3.Connection, paths: Paths, box: SetInput,
             uploads: dict[str, Upload] | None = None, members: list[str] | None = None) -> str:
    """Add a box set, optionally with books already in the catalogue. Returns its code, e.g. 'S0001'."""
    if not box.title or not box.title.strip():
        raise ValueError("A title is required.")
    written: list[Path] = []
    try:
        with conn:
            code = _next_set_code(conn)
            set_id = conn.execute(
                f"INSERT INTO box_set (set_code, {', '.join(SET_FIELDS)}) "
                f"VALUES (?, {', '.join('?' * len(SET_FIELDS))})",
                (code, *[getattr(box, n) or None for n in SET_FIELDS])).lastrowid
            _attach(conn, set_id, members or [])
            written = _save_photos(conn, paths, set_id, code, uploads or {}, owner="set_id")
        return code
    except Exception:
        for f in written:
            f.unlink(missing_ok=True)
        raise


def update_set(conn: sqlite3.Connection, paths: Paths, set_code: str, box: SetInput,
               uploads: dict[str, Upload] | None = None) -> None:
    set_id = _set_id(conn, set_code)
    with conn:
        conn.execute(f"UPDATE box_set SET {', '.join(f'{n} = ?' for n in SET_FIELDS)}, "
                     "updated_at = datetime('now') WHERE set_id = ?",
                     (*[getattr(box, n) or None for n in SET_FIELDS], set_id))
        _save_photos(conn, paths, set_id, set_code, uploads or {}, owner="set_id")


def delete_set(conn: sqlite3.Connection, paths: Paths, set_code: str) -> None:
    """Remove a box set and its photos. Its books stay in the catalogue, out of any set."""
    set_id = _set_id(conn, set_code)
    with conn:
        # Books keep the set's location, so they don't seem to vanish from their shelf.
        conn.execute("UPDATE copy SET place = coalesce((SELECT place FROM box_set WHERE set_id = ?), place), "
                     "location = coalesce((SELECT location FROM box_set WHERE set_id = ?), location), "
                     "set_id = NULL, set_position = NULL WHERE set_id = ?", (set_id, set_id, set_id))
        conn.execute("DELETE FROM image WHERE set_id = ?", (set_id,))
        conn.execute("DELETE FROM box_set WHERE set_id = ?", (set_id,))
    shutil.rmtree(paths.images / set_code, ignore_errors=True)


def _attach(conn, set_id: int, copy_codes: list[str]) -> int:
    """Add books to the end of a set, in the order given. Books already in it stay where they are."""
    n = 0
    for code in copy_codes:
        row = conn.execute("SELECT copy_id, set_id FROM copy WHERE copy_code = ?", (code,)).fetchone()
        if row is None or row[1] == set_id:
            continue
        conn.execute("UPDATE copy SET set_id = ?, set_position = ? WHERE copy_id = ?",
                     (set_id, _next_set_position(conn, set_id), row[0]))
        n += 1
    return n


def attach_to_set(conn: sqlite3.Connection, set_code: str, copy_codes: list[str]) -> int:
    """Add books to the end of a set. Returns how many were added."""
    with conn:
        return _attach(conn, _set_id(conn, set_code), copy_codes)


def detach_from_set(conn: sqlite3.Connection, set_code: str, copy_code: str) -> None:
    """Take one book out of a set. It keeps the set's location."""
    set_id = _set_id(conn, set_code)
    with conn:
        conn.execute("UPDATE copy SET place = coalesce((SELECT place FROM box_set WHERE set_id = ?), place), "
                     "location = coalesce((SELECT location FROM box_set WHERE set_id = ?), location), "
                     "set_id = NULL, set_position = NULL WHERE set_id = ? AND copy_code = ?",
                     (set_id, set_id, set_id, copy_code))


def reorder_set(conn: sqlite3.Connection, set_code: str, positions: dict[str, int]) -> None:
    """Set the position of books in a set, e.g. {'B000023': 1, 'B000024': 2}."""
    set_id = _set_id(conn, set_code)
    with conn:
        for code, position in positions.items():
            conn.execute("UPDATE copy SET set_position = ? WHERE set_id = ? AND copy_code = ?",
                         (position, set_id, code))


def load_set(conn: sqlite3.Connection, set_code: str) -> dict | None:
    """A set with its photos and its books in order."""
    row = conn.execute(f"SELECT set_id, set_code, {', '.join(SET_FIELDS)} FROM box_set WHERE set_code = ?",
                       (set_code,)).fetchone()
    if row is None:
        return None
    box = dict(row)
    box["photos"] = {r[0]: r[1] for r in conn.execute(
        "SELECT view, path FROM image WHERE set_id = ?", (box["set_id"],))}
    box["books"] = [dict(r) for r in conn.execute(
        f"SELECT c.copy_code, c.set_position, e.title, {_AUTHORS} AS authors, "
        "(SELECT path FROM image i WHERE i.copy_id = c.copy_id AND i.view = 'front') AS front "
        "FROM copy c JOIN edition e USING (edition_id) WHERE c.set_id = ? "
        "ORDER BY c.set_position IS NULL, c.set_position, c.copy_id", (box["set_id"],))]
    return box


def list_sets(conn: sqlite3.Connection, q: str | None = None) -> list[dict]:
    """Every box set; with q, those whose title, code or location matches."""
    rows = conn.execute(
        "SELECT b.set_code, b.title, b.place, b.location, count(c.copy_id) AS books, "
        "(SELECT path FROM image i WHERE i.set_id = b.set_id AND i.view = 'front') AS front "
        "FROM box_set b LEFT JOIN copy c USING (set_id) GROUP BY b.set_id ORDER BY title_sort_key(b.title, NULL, NULL)").fetchall()
    return [dict(r) for r in rows if matches(q, r["title"], r["set_code"], r["place"], r["location"])]
