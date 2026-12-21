"""Books linked to Wikidata, for their Wikipedia summaries.

Wikidata has items for works (the Odyssey, Q35160) and for particular editions or
translations (Lourenço's Odisseia, Q140761857), which point to their work with
P629, "edition or translation of". So both levels can be linked: the edition's item on
the edition, the work's on the work. Linking an edition item also links its work, when
the work has no link yet.

A Wikipedia article often retells the plot, so its text is never copied into ShelfMark's
own fields: the book page shows it in its own closed section, "From Wikipedia".
Entries and summaries are cached in authority_record, as for people.
"""

from __future__ import annotations

import json
import sqlite3

from shelfmark.core import catalogue, people, wikidata

# Edition language (ISO 639-3) -> Wikipedia language, to search and show the matching article first.
WIKI_LANGUAGE = {"eng": "en", "por": "pt", "spa": "es", "fra": "fr", "deu": "de", "ita": "it"}
LANGUAGE_NAMES = {"en": "English", "pt": "Portuguese", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian"}
EDITION_KINDS = {"Q3331189"}          # "version, edition or translation"
MAX_BOOKS = 25                        # one batch page searches Wikidata once or twice per book


def is_edition(ent: dict) -> bool:
    return bool(ent.get("edition_of")) or bool(set(ent.get("kinds") or []) & EDITION_KINDS)


def _book(conn, copy_code: str) -> dict | None:
    row = conn.execute(
        "SELECT c.copy_code, e.edition_id, e.work_id, e.title, e.language, w.original_title, "
        "e.wikidata_id AS edition_qid, w.wikidata_id AS work_qid FROM copy c JOIN edition e USING (edition_id) "
        "JOIN work w ON w.work_id = e.work_id WHERE c.copy_code = ?", (copy_code,)).fetchone()
    return dict(row) if row else None


def candidates(http, book: dict, limit: int = 6) -> list[dict]:
    """Likely entries: the title searched in the edition's language, then the original title."""
    searches = [(book["title"], WIKI_LANGUAGE.get(catalogue.synopsis_key(book["language"])))]
    if book.get("original_title") and book["original_title"] != book["title"]:
        searches.append((book["original_title"], None))
    found: dict[str, dict] = {}
    for text, lang in searches:
        for r in wikidata.search(http, text, language=lang):
            found.setdefault(r["id"], r)
    return list(found.values())[:limit]


def _fetch(conn, http, qid: str) -> dict:
    ent = wikidata.entity(http, qid)
    people._store(conn, ent, wikidata.summaries(http, ent))
    return ent


def link(conn: sqlite3.Connection, http, copy_code: str, qid: str) -> str:
    """Link a book to a Wikidata entry: an edition item to the edition (and its work to the
    work, if the work has no link), anything else to the work. Says what was linked."""
    book = _book(conn, copy_code)
    if book is None:
        raise KeyError(copy_code)
    qid = qid.strip().upper()
    with conn:
        ent = _fetch(conn, http, qid)
        if is_edition(ent):
            conn.execute("UPDATE edition SET wikidata_id = ?, updated_at = datetime('now') WHERE edition_id = ?",
                         (qid, book["edition_id"]))
            work_qid = ent.get("edition_of")
            if work_qid and not book["work_qid"]:
                try:
                    _fetch(conn, http, work_qid)
                except wikidata.WikiError:
                    return "edition"
                conn.execute("UPDATE work SET wikidata_id = ?, updated_at = datetime('now') WHERE work_id = ?",
                             (work_qid, book["work_id"]))
                return "edition and work"
            return "edition"
        conn.execute("UPDATE work SET wikidata_id = ?, updated_at = datetime('now') WHERE work_id = ?",
                     (qid, book["work_id"]))
        return "work"


def refresh(conn: sqlite3.Connection, http, copy_code: str) -> None:
    book = _book(conn, copy_code)
    with conn:
        for qid in (book or {}).get("edition_qid"), (book or {}).get("work_qid"):
            if qid:
                _fetch(conn, http, qid)


def unlink(conn: sqlite3.Connection, copy_code: str, level: str) -> None:
    book = _book(conn, copy_code)
    if book is None or level not in ("edition", "work"):
        return
    with conn:
        conn.execute(f"UPDATE {level} SET wikidata_id = NULL, updated_at = datetime('now') WHERE {level}_id = ?",
                     (book[f"{level}_id"],))


def _entry(conn, level: str, qid: str, first: str | None) -> dict:
    row = conn.execute("SELECT entity_json, summaries_json FROM authority_record WHERE wikidata_id = ?",
                       (qid,)).fetchone()
    entity, summaries = (json.loads(row[0] or "{}"), json.loads(row[1] or "{}")) if row else ({}, {})
    articles = [{"lang": lang, "name": LANGUAGE_NAMES.get(lang, lang), **s}
                for lang, s in summaries.items() if s and s.get("extract")]
    articles.sort(key=lambda a: a["lang"] != first)
    labels = entity.get("labels") or {}
    return {"level": level, "id": qid, "articles": articles,
            "label": labels.get(first) or next(iter(labels.values()), qid)}


def wikipedia(conn: sqlite3.Connection, copy_code: str) -> dict:
    """What a book page shows: {'links': [edition entry, work entry], 'articles': [...]}, each
    entry {'level', 'id', 'label', 'articles'}; articles in the edition's language first."""
    book = _book(conn, copy_code)
    if book is None:
        return {"links": [], "articles": [], "work_linked": False}
    first = WIKI_LANGUAGE.get(catalogue.synopsis_key(book["language"]))
    links = [_entry(conn, level, book[f"{level}_qid"], first)
             for level in ("edition", "work") if book[f"{level}_qid"]]
    articles = [dict(a, level=e["level"]) for e in links for a in e["articles"]]
    return {"links": links, "articles": articles, "work_linked": bool(book["work_qid"])}


def review(conn: sqlite3.Connection, http, copy_codes: list[str]) -> list[dict]:
    """For the batch page: each selected book (one per edition), its links and the candidates."""
    out, seen = [], set()
    for code in copy_codes:
        book = _book(conn, code)
        if book is None or book["edition_id"] in seen:
            continue
        seen.add(book["edition_id"])
        if len(out) >= MAX_BOOKS:
            break
        entry = {**book, "found": [], "error": None}
        try:
            entry["found"] = candidates(http, book)
        except wikidata.WikiError as exc:
            entry["error"] = str(exc)
        out.append(entry)
    return out
