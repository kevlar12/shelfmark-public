"""Look up book details by ISBN, to pre-fill the form.

Order: Open Library first, then Google Books for any fields still empty.
Every response is stored raw in source_record (found or not), so values can be
traced and re-parsed later without asking again. A cached response is reused
unless refresh=True. Lookups never raise: if a service is down, the form simply
gets fewer pre-filled fields.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field

import httpx

from shelfmark import __version__

OPEN_LIBRARY = "https://openlibrary.org/api/books"
GOOGLE_BOOKS = "https://www.googleapis.com/books/v1/volumes"
TIMEOUT = 10.0  # seconds

# Form fields a lookup can fill.
FIELDS = ("title", "subtitle", "authors", "publisher", "publication_year", "pages", "language")

# Google gives 2-letter language codes; the catalogue uses 3-letter ISO 639-3 codes.
LANGUAGE_CODES = {"en": "eng", "pt": "por", "es": "spa", "fr": "fra", "de": "deu",
                  "it": "ita", "nl": "nld", "ja": "jpn", "ru": "rus", "la": "lat", "el": "ell"}


@dataclass
class LookupResult:
    values: dict = field(default_factory=dict)    # form field -> value
    sources: dict = field(default_factory=dict)   # form field -> source_record id
    found_in: list = field(default_factory=list)  # e.g. ['openlibrary', 'googlebooks']
    errors: list = field(default_factory=list)    # human-readable problems, for the form


def _user_agent() -> str:
    contact = os.environ.get("SHELFMARK_CONTACT", "")
    return f"shelfmark/{__version__} (personal book catalogue{'; ' + contact if contact else ''})"


def _year(text) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(text or ""))
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------- parsers (raw JSON -> form fields)

def parse_open_library(raw: dict, isbn13: str) -> dict:
    book = raw.get(f"ISBN:{isbn13}")
    if not book:
        return {}
    return {
        "title": book.get("title"),
        "subtitle": book.get("subtitle"),
        "authors": [a["name"] for a in book.get("authors", []) if a.get("name")],
        "publisher": (book.get("publishers") or [{}])[0].get("name"),
        "publication_year": _year(book.get("publish_date")),
        "pages": book.get("number_of_pages"),
    }


def parse_google_books(raw: dict) -> dict:
    items = raw.get("items") or []
    if not items:
        return {}
    info = items[0].get("volumeInfo", {})
    lang = info.get("language")
    return {
        "title": info.get("title"),
        "subtitle": info.get("subtitle"),
        "authors": info.get("authors") or [],
        "publisher": info.get("publisher"),
        "publication_year": _year(info.get("publishedDate")),
        "pages": info.get("pageCount"),
        "language": LANGUAGE_CODES.get(lang, lang),
    }


def _google_request(isbn: str) -> tuple[str, dict]:
    params = {"q": f"isbn:{isbn}"}
    key = os.environ.get("GOOGLE_BOOKS_API_KEY")
    if key:                     # optional; without a key Google often answers 429 (shared quota)
        params["key"] = key
    return GOOGLE_BOOKS, params


SERVICES = (
    ("openlibrary", lambda isbn: (OPEN_LIBRARY, {"bibkeys": f"ISBN:{isbn}", "jscmd": "data", "format": "json"}),
     lambda raw, isbn: parse_open_library(raw, isbn)),
    ("googlebooks", _google_request,
     lambda raw, isbn: parse_google_books(raw)),
)


# ---------------------------------------------------------------- fetching and storing

def _cached(conn: sqlite3.Connection, source: str, isbn13: str):
    row = conn.execute(
        "SELECT record_id, raw_json FROM source_record WHERE source = ? AND query_isbn13 = ? "
        "AND http_status = 200 ORDER BY record_id DESC LIMIT 1", (source, isbn13)).fetchone()
    return (row[0], json.loads(row[1])) if row and row[1] else None


def _fetch(conn, client: httpx.Client, source: str, url: str, params: dict, isbn13: str):
    """Ask one service. Store what came back. Return (record_id, raw dict or None, error or None)."""
    try:
        response = client.get(url, params=params)
        status = response.status_code
        raw = response.json() if status == 200 else None
        error = None if status == 200 else f"{source}: HTTP {status}"
    except (httpx.HTTPError, ValueError) as exc:
        status, raw, error = None, None, f"{source}: {exc.__class__.__name__}"
    with conn:
        record_id = conn.execute(
            "INSERT INTO source_record (source, query_isbn13, request_url, http_status, found, raw_json) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (source, isbn13, str(httpx.URL(url, params={k: v for k, v in params.items() if k != "key"})), status,
             json.dumps(raw, ensure_ascii=False) if raw is not None else None)).lastrowid
    return record_id, raw, error


def lookup(conn: sqlite3.Connection, isbn13: str, client: httpx.Client | None = None,
           refresh: bool = False) -> LookupResult:
    """Look up one ISBN. Fills each field from the first service that has it."""
    result = LookupResult()
    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": _user_agent()})
    try:
        for source, request, parse in SERVICES:
            if all(result.values.get(f) not in (None, "", []) for f in FIELDS):
                break                                   # nothing left to fill
            cached = None if refresh else _cached(conn, source, isbn13)
            if cached:
                record_id, raw = cached
            else:
                url, params = request(isbn13)
                record_id, raw, error = _fetch(conn, client, source, url, params, isbn13)
                if error:
                    result.errors.append(error)
            parsed = parse(raw or {}, isbn13)
            if parsed:
                result.found_in.append(source)
                with conn:
                    conn.execute("UPDATE source_record SET found = 1 WHERE record_id = ?", (record_id,))
            for name, value in parsed.items():
                if value not in (None, "", []) and result.values.get(name) in (None, "", []):
                    result.values[name] = value
                    result.sources[name] = record_id
    finally:
        if own_client:
            client.close()
    return result
