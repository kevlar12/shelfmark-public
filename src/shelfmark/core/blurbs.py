"""Publisher blurbs already in the database, offered as "About this edition".

Every Google Books answer is stored in source_record, and many carry a description
(usually the publisher's blurb for that edition). This finds the editions whose
"About this edition" is empty but which have such a description, without asking
any service again. Each can be saved as the edition's text, the work's synopsis
in the edition's language, or both.
"""

from __future__ import annotations

import json
import sqlite3

from shelfmark.core import catalogue
from shelfmark.core.lookup import google_description

# Cheap filter for the library page's link; `candidates` does the real check.
_MAYBE = ("SELECT count(DISTINCT e.edition_id) FROM edition e JOIN source_record r "
          "ON r.query_isbn13 = e.isbn13 AND r.source = 'googlebooks' AND r.found = 1 "
          "WHERE coalesce(e.about, '') = '' AND r.raw_json LIKE '%\"description\"%' "
          "AND EXISTS (SELECT 1 FROM copy c WHERE c.edition_id = e.edition_id)")


def maybe_count(conn: sqlite3.Connection) -> int:
    return conn.execute(_MAYBE).fetchone()[0]


def _latest(conn, isbn13: str):
    """The newest stored Google answer for an ISBN that has a description: (record_id, text)."""
    for record_id, raw in conn.execute(
            "SELECT record_id, raw_json FROM source_record WHERE source = 'googlebooks' AND found = 1 "
            "AND query_isbn13 = ? ORDER BY record_id DESC", (isbn13,)):
        text = google_description(json.loads(raw or "{}"), isbn13)
        if text:
            return record_id, text
    return None


def candidates(conn: sqlite3.Connection) -> list[dict]:
    """Editions with an empty "About this edition" and a stored blurb, by title."""
    out = []
    for row in conn.execute(
            "SELECT e.edition_id, e.work_id, e.isbn13, e.title, e.language, "
            "(SELECT min(c.copy_code) FROM copy c WHERE c.edition_id = e.edition_id) AS copy_code "
            "FROM edition e WHERE e.isbn13 IS NOT NULL AND coalesce(e.about, '') = '' ORDER BY title_sort_key(e.title, e.language, e.sort_title)"):
        found = _latest(conn, row["isbn13"])
        if not found or not row["copy_code"]:
            continue
        entry = dict(row)
        entry["record_id"], entry["text"] = found
        entry["language_name"] = catalogue.language_name(row["language"])
        entry["has_synopsis"] = catalogue.get_synopsis(conn, row["work_id"], row["language"]) is not None
        entry["authors"] = [r[0] for r in conn.execute(
            "SELECT p.name FROM work_contributor wc JOIN contributor p USING (contributor_id) "
            "WHERE wc.work_id = ? AND wc.role = 'author' ORDER BY wc.position", (row["work_id"],))]
        out.append(entry)
    return out


def apply(conn: sqlite3.Connection, choices: dict[int, set[str]]) -> tuple[int, int]:
    """Save blurbs. `choices` maps edition_id to {'about', 'synopsis'}.
    Returns (editions given an About text, synopses written). Never overwrites
    an About text or synopsis that is already there."""
    abouts = synopses = 0
    with conn:
        for c in candidates(conn):
            chosen = choices.get(c["edition_id"], set())
            if "about" in chosen:
                conn.execute("UPDATE edition SET about = ?, updated_at = datetime('now') WHERE edition_id = ?",
                             (c["text"], c["edition_id"]))
                conn.execute("INSERT OR REPLACE INTO field_provenance (entity, entity_id, field, record_id, rule) "
                             "VALUES ('edition', ?, 'about', ?, 'lookup')", (c["edition_id"], c["record_id"]))
                abouts += 1
            if "synopsis" in chosen and catalogue.get_synopsis(conn, c["work_id"], c["language"]) is None:
                catalogue.set_synopsis(conn, c["work_id"], c["language"], c["text"], "googlebooks")
                synopses += 1
    return abouts, synopses
