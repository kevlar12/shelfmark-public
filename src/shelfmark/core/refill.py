"""Look up books already in the catalogue again, and offer what was found.

For each book: run the ISBN lookup, then compare each found value with the book's own.
- fill:     the book has nothing; the found value is offered, ticked by default.
- conflict: the book has a different value; both are shown, "keep mine" by default.
Values that differ only in capitals, spacing or punctuation count as the same.
Nothing changes until the chosen values are applied with `apply`.
"""

from __future__ import annotations

import sqlite3

from shelfmark.config import Paths
from shelfmark.core import catalogue
from shelfmark.core.lookup import _key, lookup

# Fields a lookup can find, in the order they are shown.
FIELDS = ("title", "subtitle", "authors", "translators", "illustrators", "first_published_year",
          "original_language", "story_series", "story_number", "publisher", "publication_year",
          "edition_statement", "pages", "language", "about")
MAX_BOOKS = 25      # one run asks the services once per book, so keep it short


def _empty(value) -> bool:
    return value in (None, "", [])


def same(a, b) -> bool:
    """Equal, ignoring capitals, spacing and punctuation ('J. R. R. Tolkien' = 'J.R.R. Tolkien')."""
    if isinstance(a, list) or isinstance(b, list):
        a, b = list(a or []), list(b or [])
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return _key(str(a)) == _key(str(b))


def compare(current: dict, found: dict) -> list[dict]:
    """The fields worth showing: what could be filled, and what disagrees."""
    items = []
    for name in FIELDS:
        new = found.get(name)
        if _empty(new):
            continue
        old = current.get(name)
        if _empty(old):
            items.append({"field": name, "kind": "fill", "current": None, "found": new})
        elif not same(old, new):
            items.append({"field": name, "kind": "conflict", "current": old, "found": new})
    return items


def review(conn: sqlite3.Connection, copy_codes: list[str], client=None, nls_isbn=None,
           refresh: bool = False, porbase_isbn=None) -> list[dict]:
    """Look each book up again. Returns one entry per book, in the order given."""
    out = []
    for code in copy_codes[:MAX_BOOKS]:
        book = catalogue.load_book(conn, code)
        if book is None:
            continue
        entry = {"code": code, "title": book["title"], "items": [], "errors": [], "found_in": [],
                 "values": {}, "sources": {}, "source_names": {}}
        if not book.get("isbn13"):
            entry["skipped"] = "No ISBN to look up. Try 'Find work by title' in its edit form."
            out.append(entry)
            continue
        result = lookup(conn, book["isbn13"], client=client, refresh=refresh, nls_isbn=nls_isbn,
                        porbase_isbn=porbase_isbn)
        names = {r[0]: r[1] for r in conn.execute(
            f"SELECT record_id, source FROM source_record WHERE record_id IN "
            f"({','.join('?' * len(result.sources))})", list(result.sources.values()))} if result.sources else {}
        entry.update(items=compare(book, result.values), errors=result.errors, found_in=result.found_in,
                     values=result.values, sources=result.sources,
                     source_names={f: names.get(r) for f, r in result.sources.items()})
        out.append(entry)
    return out


def apply(conn: sqlite3.Connection, paths: Paths, copy_code: str, chosen: list[str],
          values: dict, sources: dict) -> int:
    """Save the chosen found values on one book. Returns how many fields changed."""
    chosen = [f for f in chosen if f in FIELDS and not _empty(values.get(f))]
    if not chosen:
        return 0
    book = catalogue.load_book(conn, copy_code)
    if book is None:
        return 0
    for name in chosen:
        book[name] = values[name]
    catalogue.update_book(conn, paths, copy_code, catalogue.book_input_from(book),
                          sources={f: sources[f] for f in chosen if f in sources})
    return len(chosen)
