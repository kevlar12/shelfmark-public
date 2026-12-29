"""Export books as CSV (for a spreadsheet) or JSON (for programs, or a full copy of the data).

The columns are the book form's fields, grouped as on the form. A default set is
ticked; any other combination can be chosen on the export page.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime, timezone

from shelfmark import __version__
from shelfmark.core import catalogue

# (key, label, group, ticked by default)
COLUMNS = (
    ("copy_code", "Code", "Book", True),
    ("title", "Title", "Book", True),
    ("subtitle", "Subtitle", "Book", True),
    ("authors", "Authors", "Book", True),
    ("translators", "Translators", "Book", False),
    ("illustrators", "Illustrators", "Book", False),
    ("original_title", "Original title", "Book", False),
    ("original_language", "Original language", "Book", False),
    ("first_published_year", "First published", "Book", True),
    ("synopsis", "Synopsis", "Book", False),
    ("isbn13", "ISBN", "Edition", True),
    ("publisher", "Publisher", "Edition", True),
    ("imprint", "Imprint", "Edition", True),
    ("publication_year", "Year", "Edition", True),
    ("edition_statement", "Edition statement", "Edition", True),
    ("printing", "Printing", "Edition", False),
    ("format", "Format", "Edition", True),
    ("pages", "Pages", "Edition", False),
    ("language", "Language", "Edition", False),
    ("about", "About this edition", "Edition", False),
    ("story_series", "Story series", "Series and set", True),
    ("story_number", "Story series number", "Series and set", True),
    ("publisher_series", "Publisher series", "Series and set", True),
    ("publisher_number", "Publisher series number", "Series and set", False),
    ("set_code", "Box set code", "Series and set", False),
    ("set_title", "Box set", "Series and set", False),
    ("set_position", "Position in set", "Series and set", False),
    ("place", "Place", "My copy", True),
    ("location", "Shelf", "My copy", True),
    ("status", "Status", "My copy", True),
    ("lent_to", "Lent to", "My copy", False),
    ("lent_since", "Lent since", "My copy", False),
    ("read", "Read", "My copy", False),
    ("condition", "Condition", "My copy", False),
    ("signed", "Signed", "My copy", False),
    ("collectible", "Collectible", "My copy", False),
    ("acquired_date", "Acquired", "My copy", False),
    ("acquired_from", "Acquired from", "My copy", False),
    ("price_paid", "Price paid", "My copy", False),
    ("currency", "Currency", "My copy", False),
    ("notes", "Notes", "My copy", False),
    ("photos", "Photos", "My copy", False),
)
KEYS = tuple(c[0] for c in COLUMNS)
LABELS = {c[0]: c[1] for c in COLUMNS}
DEFAULTS = tuple(c[0] for c in COLUMNS if c[3])
GROUPS = tuple(dict.fromkeys(c[2] for c in COLUMNS))


def rows(conn: sqlite3.Connection, copy_codes: list[str]) -> list[dict]:
    """One dict per copy, with every exportable column, in the order given."""
    out = []
    for code in copy_codes:
        book = catalogue.load_book(conn, code)
        if book is None:
            continue
        book["photos"] = sorted(book.get("photos", {}).values())
        book["signed"] = bool(book.get("signed")) if book.get("signed") is not None else None
        book["read"] = bool(book.get("read"))
        out.append({k: book.get(k) for k in KEYS})
    return out


def _cell(value, separator: str):
    if isinstance(value, list):
        return separator.join(str(v) for v in value)
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "" if value is None else value


def to_csv(books: list[dict], columns: list[str], separator: str = "; ", excel: bool = True) -> bytes:
    """A CSV file with a header row of column labels. Lists (authors…) are joined with `separator`.

    excel=True adds a byte-order mark, so Excel reads accents (Doré, Schütze) correctly.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([LABELS[c] for c in columns])
    for book in books:
        writer.writerow([_cell(book.get(c), separator) for c in columns])
    return ("\ufeff" if excel else "").encode() + buffer.getvalue().encode("utf-8")


def to_json(books: list[dict], columns: list[str]) -> bytes:
    """A JSON file: a little about the export, then one object per book (lists stay lists)."""
    data = {
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "exported_by": f"shelfmark {__version__}",
        "count": len(books),
        "columns": columns,
        "books": [{c: book.get(c) for c in columns} for book in books],
    }
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
