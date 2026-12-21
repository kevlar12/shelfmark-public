"""Works linked to Wikidata, for their Wikipedia summaries.

A Wikipedia article about a book often retells the plot, so it is kept apart from the
synopsis: shown in its own closed section, "From Wikipedia", never copied into
ShelfMark's own fields. The entry and summaries are cached like people's (authority_record).
"""

from __future__ import annotations

import json
import sqlite3

from shelfmark.core import catalogue, people, wikidata

# Edition language (ISO 639-3) -> Wikipedia language, to show the matching article first.
WIKI_LANGUAGE = {"eng": "en", "por": "pt", "spa": "es", "fra": "fr", "deu": "de", "ita": "it"}
LANGUAGE_NAMES = {"en": "English", "pt": "Portuguese", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian"}


def candidates(http, query: str) -> list[dict]:
    return wikidata.search(http, query)


def search_text(conn: sqlite3.Connection, work_id: int) -> str:
    """What to search Wikidata for first: the original title if known, otherwise the title."""
    row = conn.execute("SELECT coalesce(original_title, title) FROM work WHERE work_id = ?", (work_id,)).fetchone()
    return row[0] if row else ""


def link(conn: sqlite3.Connection, http, work_id: int, qid: str) -> None:
    """Link a work to a Wikidata entry and fetch its Wikipedia summaries."""
    qid = qid.strip().upper()
    ent = wikidata.entity(http, qid)
    summaries = wikidata.summaries(http, ent)
    with conn:
        people._store(conn, ent, summaries)
        conn.execute("UPDATE work SET wikidata_id = ?, updated_at = datetime('now') WHERE work_id = ?", (qid, work_id))


def refresh(conn: sqlite3.Connection, http, work_id: int) -> None:
    row = conn.execute("SELECT wikidata_id FROM work WHERE work_id = ?", (work_id,)).fetchone()
    if row and row[0]:
        link(conn, http, work_id, row[0])


def unlink(conn: sqlite3.Connection, work_id: int) -> None:
    with conn:
        conn.execute("UPDATE work SET wikidata_id = NULL, updated_at = datetime('now') WHERE work_id = ?", (work_id,))


def wikipedia(conn: sqlite3.Connection, work_id: int, edition_language: str | None = None) -> dict:
    """{'wikidata_id', 'label', 'articles': [{'lang', 'name', 'title', 'extract', 'url'}]}, the
    article in the edition's language first. Empty if the work is not linked."""
    row = conn.execute("SELECT w.wikidata_id, a.entity_json, a.summaries_json FROM work w "
                       "LEFT JOIN authority_record a ON a.wikidata_id = w.wikidata_id WHERE w.work_id = ?",
                       (work_id,)).fetchone()
    if not row or not row[0]:
        return {}
    entity = json.loads(row[1] or "{}")
    summaries = json.loads(row[2] or "{}")
    first = WIKI_LANGUAGE.get(catalogue.synopsis_key(edition_language))
    articles = [{"lang": lang, "name": LANGUAGE_NAMES.get(lang, lang), **s}
                for lang, s in summaries.items() if s and s.get("extract")]
    articles.sort(key=lambda a: a["lang"] != first)
    labels = entity.get("labels") or {}
    return {"wikidata_id": row[0], "label": labels.get(first) or next(iter(labels.values()), row[0]),
            "articles": articles}
