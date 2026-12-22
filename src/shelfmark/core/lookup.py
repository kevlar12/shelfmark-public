"""Look up book details by ISBN, to pre-fill the form.

Order: for Portuguese ISBNs, PORBASE first (see porbase.py). Then Open Library, then
Google Books, then the National Library of Scotland (see nls.py), each filling only the
fields still empty.
Every response is stored raw in source_record (found or not), so values can be
traced and re-parsed later without asking again. A cached response is reused
unless refresh=True. Lookups never raise: if a service is down, the form simply
gets fewer pre-filled fields.
"""

from __future__ import annotations

import html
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

# Form fields a lookup can fill. The last ones usually come only from NLS.
FIELDS = ("title", "subtitle", "authors", "publisher", "publication_year", "pages", "language",
          "first_published_year", "edition_statement", "story_series")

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


def clean_text(text: str | None) -> str | None:
    """Plain text from a description that may hold HTML: paragraphs kept, tags and entities gone."""
    if not text:
        return None
    text = re.sub(r"(?i)<br\s*/?>|</p>\s*<p[^>]*>|</?p[^>]*>", "\n\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paragraphs if p) or None


def google_description(raw: dict, isbn13: str | None = None) -> str | None:
    """The description of the Google Books item for this ISBN (the first item if none says)."""
    items = raw.get("items") or []
    if not items:
        return None
    item = items[0]
    if isbn13:
        for candidate in items:
            ids = (candidate.get("volumeInfo") or {}).get("industryIdentifiers") or []
            if any(i.get("identifier") == isbn13 for i in ids):
                item = candidate
                break
    return clean_text((item.get("volumeInfo") or {}).get("description"))


def parse_google_books(raw: dict, isbn13: str | None = None) -> dict:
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
        "about": google_description(raw, isbn13),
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
     lambda raw, isbn: parse_google_books(raw, isbn)),
)


# ---------------------------------------------------------------- fetching and storing

def _cached(conn: sqlite3.Connection, source: str, isbn13: str):
    row = conn.execute(
        "SELECT record_id, raw_json FROM source_record WHERE source = ? AND query_isbn13 = ? "
        "AND http_status = 200 ORDER BY record_id DESC LIMIT 1", (source, isbn13)).fetchone()
    return (row[0], json.loads(row[1])) if row and row[1] else None


SOURCE_NAMES = {"googlebooks": "Google Books", "openlibrary": "Open Library",
                "nls": "the National Library of Scotland", "porbase": "PORBASE (National Library of Portugal)"}


def source_names(sources) -> str:
    """'Open Library and Google Books': the services' names as people know them."""
    names = [SOURCE_NAMES.get(s, s) for s in sources]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def _fetch(conn, client: httpx.Client, source: str, url: str, params: dict, isbn13: str):
    """Ask one service. Store what came back. Return (record_id, raw dict or None, error or None)."""
    try:
        response = client.get(url, params=params)
        status = response.status_code
        raw = response.json() if status == 200 else None
        error = None if status == 200 else (
            f"{SOURCE_NAMES.get(source, source)} is busy just now (too many requests); "
            "the other sources were used. Look up again later to try it." if status == 429
            else f"{source}: HTTP {status}")
    except (httpx.HTTPError, ValueError) as exc:
        status, raw, error = None, None, f"{source}: {exc.__class__.__name__}"
    with conn:
        record_id = conn.execute(
            "INSERT INTO source_record (source, query_isbn13, request_url, http_status, found, raw_json) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (source, isbn13, str(httpx.URL(url, params={k: v for k, v in params.items() if k != "key"})), status,
             json.dumps(raw, ensure_ascii=False) if raw is not None else None)).lastrowid
    return record_id, raw, error


def _empty(value) -> bool:
    return value in (None, "", [])


def _ask_catalogue(conn, source: str, server: str, isbn13: str, fetch, to_values, refresh: bool,
                   result: LookupResult) -> None:
    """A library catalogue over Z39.50 (NLS or PORBASE): MARC records, stored raw like the others.

    fetch: isbn13 -> MARC records. to_values: records -> form fields.
    """
    from shelfmark.core import nls
    cached = None if refresh else _cached(conn, source, isbn13)
    if cached:
        record_id, data = cached
    else:
        try:
            records, status, error = fetch(isbn13), 200, None
        except nls.NlsError as exc:
            records, status, error = [], None, f"{source}: {exc}"
        data = nls.as_json(records) if status == 200 else None
        with conn:
            record_id = conn.execute(
                "INSERT INTO source_record (source, query_isbn13, request_url, http_status, found, raw_json) "
                "VALUES (?, ?, ?, ?, 0, ?)",
                (source, isbn13, f"z3950://{server}?isbn={isbn13}", status,
                 json.dumps(data, ensure_ascii=False) if data is not None else None)).lastrowid
        if error:
            result.errors.append(error)
    records = nls.from_json(data or [])
    if not records:
        return
    result.found_in.append(source)
    with conn:
        conn.execute("UPDATE source_record SET found = 1 WHERE record_id = ?", (record_id,))
    for name, value in to_values(records).items():
        if not _empty(value) and _empty(result.values.get(name)):
            result.values[name] = value
            result.sources[name] = record_id


def _key(name: str) -> str:
    """For matching spellings: 'J. R. R. Tolkien' and 'J.R.R. Tolkien' give the same key."""
    from shelfmark.core.db import fold
    return re.sub(r"[\s.,'’-]", "", fold(name))


def match_existing(conn: sqlite3.Connection, values: dict) -> dict:
    """Use the spellings already in the catalogue for people, series and publishers.

    A library record may say 'J. R. R. Tolkien' or 'Malazan book of the fallen';
    if the catalogue already has 'J.R.R. Tolkien' or 'Malazan Book of the Fallen', use those.
    """
    def known(sql):
        return {_key(r[0]): r[0] for r in conn.execute(sql) if r[0]}
    people = known("SELECT name FROM contributor")
    # Other names (from Wikidata or merges) map to the person's own name: Homero -> Homer.
    for other, own in conn.execute("SELECT n.name, p.name FROM contributor_name n "
                                   "JOIN contributor p USING (contributor_id)"):
        people.setdefault(_key(other), own)
    series = known("SELECT name FROM series")
    publishers = known("SELECT DISTINCT publisher FROM edition")
    out = dict(values)
    for name in ("authors", "translators", "illustrators"):
        if out.get(name):
            out[name] = [people.get(_key(p), p) for p in out[name]]
    for name in ("story_series", "publisher_series"):
        if out.get(name):
            out[name] = series.get(_key(out[name]), out[name])
    if out.get("publisher"):
        out["publisher"] = publishers.get(_key(out["publisher"]), out["publisher"])
    return out


def lookup(conn: sqlite3.Connection, isbn13: str, client: httpx.Client | None = None,
           refresh: bool = False, nls_isbn=None, porbase_isbn=None) -> LookupResult:
    """Look up one ISBN. Fills each field from the first service that has it.

    nls_isbn / porbase_isbn: functions isbn13 -> MARC records (nls.by_isbn, porbase.by_isbn),
    or None to skip that catalogue. PORBASE is only asked for Portuguese ISBNs, and first:
    the Portuguese national catalogue knows Portuguese books better than Open Library or
    Google (which have, for example, given French as the language of a Portuguese novel).
    """
    from shelfmark.core import nls, porbase
    result = LookupResult()
    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": _user_agent()})
    try:
        # Several printings can share one ISBN in PORBASE, so only what all its records
        # agree on is used; the services below fill what it leaves empty (often the year).
        if porbase_isbn is not None and porbase.is_portuguese(isbn13):
            _ask_catalogue(conn, "porbase", porbase.SERVER, isbn13, porbase_isbn, porbase.merge_agreeing,
                           refresh, result)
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
        if nls_isbn is not None and any(_empty(result.values.get(f)) for f in FIELDS):
            _ask_catalogue(conn, "nls", nls.SERVER, isbn13, nls_isbn, lambda rs: nls.to_values(rs[0]),
                           refresh, result)
    finally:
        if own_client:
            client.close()
    result.values = match_existing(conn, result.values)
    return result
