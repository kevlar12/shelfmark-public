"""People pages: linking a person to Wikidata, their other names, and cached bios.

A person in the catalogue (contributor) can be linked to one Wikidata entry. Linking
fetches the entry and the Wikipedia summaries once, keeps them in authority_record,
and stores all the names Wikidata knows for them as their other names: from then on a
book or lookup naming 'Homero' or 'Homère' means the Homer already in the catalogue.
"""

from __future__ import annotations

import json
import sqlite3

from shelfmark.core import catalogue, wikidata


def _store(conn, ent: dict, bios: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO authority_record (wikidata_id, entity_json, summaries_json, fetched_at) "
                 "VALUES (?, ?, ?, datetime('now'))",
                 (ent["id"], json.dumps(ent, ensure_ascii=False), json.dumps(bios, ensure_ascii=False)))


def _set_names(conn, contributor_id: int, names: list[str]) -> None:
    conn.execute("DELETE FROM contributor_name WHERE contributor_id = ? AND source = 'wikidata'", (contributor_id,))
    own = conn.execute("SELECT name FROM contributor WHERE contributor_id = ?", (contributor_id,)).fetchone()[0]
    for name in names:
        if name != own:
            conn.execute("INSERT OR IGNORE INTO contributor_name (contributor_id, name, source) "
                         "VALUES (?, ?, 'wikidata')", (contributor_id, name))


def link(conn: sqlite3.Connection, http, contributor_id: int, qid: str) -> int:
    """Link a person to a Wikidata entry; fetch names and bios. Returns the person's id.

    If another person is already linked to the same entry, the two are the same person:
    they are merged (as on the Authors page), and the id that remains is returned.
    """
    qid = qid.strip().upper()
    ent = wikidata.entity(http, qid)
    bios = wikidata.summaries(http, ent)
    other = conn.execute("SELECT contributor_id, name FROM contributor WHERE wikidata_id = ? AND contributor_id <> ?",
                         (qid, contributor_id)).fetchone()
    if other:
        contributor_id = catalogue.rename_contributor(conn, contributor_id, other[1], None)
    with conn:
        _store(conn, ent, bios)
        conn.execute("UPDATE contributor SET wikidata_id = ? WHERE contributor_id = ?", (qid, contributor_id))
        _set_names(conn, contributor_id, ent["names"])
    return contributor_id


def refresh(conn: sqlite3.Connection, http, contributor_id: int) -> None:
    row = conn.execute("SELECT wikidata_id FROM contributor WHERE contributor_id = ?", (contributor_id,)).fetchone()
    if row and row[0]:
        link(conn, http, contributor_id, row[0])


def unlink(conn: sqlite3.Connection, contributor_id: int) -> None:
    """Remove the link and the names it brought. Names kept from merges stay."""
    with conn:
        conn.execute("UPDATE contributor SET wikidata_id = NULL WHERE contributor_id = ?", (contributor_id,))
        conn.execute("DELETE FROM contributor_name WHERE contributor_id = ? AND source = 'wikidata'", (contributor_id,))


def page(conn: sqlite3.Connection, contributor_id: int) -> dict | None:
    """Everything a person page shows."""
    row = conn.execute("SELECT contributor_id, name, sort_name, wikidata_id FROM contributor WHERE contributor_id = ?",
                       (contributor_id,)).fetchone()
    if row is None:
        return None
    person = dict(row)
    person["other_names"] = [r[0] for r in conn.execute(
        "SELECT name FROM contributor_name WHERE contributor_id = ? ORDER BY source <> 'merge', name", (contributor_id,))]
    person["entity"], person["bios"], person["fetched_at"] = None, {}, None
    if person["wikidata_id"]:
        cached = conn.execute("SELECT entity_json, summaries_json, fetched_at FROM authority_record "
                              "WHERE wikidata_id = ?", (person["wikidata_id"],)).fetchone()
        if cached:
            person["entity"] = json.loads(cached[0])
            person["bios"] = json.loads(cached[1])
            person["fetched_at"] = cached[2]
    ent = person["entity"] or {}
    person["born"] = wikidata.year_label(ent.get("born"))
    person["died"] = wikidata.year_label(ent.get("died"))
    person["description"] = next((ent.get("descriptions", {}).get(lang) for lang in wikidata.LANGUAGES
                                  if ent.get("descriptions", {}).get(lang)), None)
    # Names to show: the person's name in each bio language, when different.
    person["names_shown"] = [v for lang, v in ent.get("labels", {}).items() if v != person["name"]]
    # Other people in the catalogue whose name is one of this person's names: likely the same person.
    person["duplicates"] = [dict(r) for r in conn.execute(
        "SELECT q.contributor_id, q.name FROM contributor q WHERE q.contributor_id <> ? AND q.name IN "
        "(SELECT name FROM contributor_name WHERE contributor_id = ?)", (contributor_id, contributor_id))]
    person["books"] = {}
    for role, table, key in (("author", "work_contributor", "work_id"),
                             ("translator", "edition_contributor", "edition_id"),
                             ("illustrator", "edition_contributor", "edition_id")):
        books = conn.execute(
            f"SELECT c.copy_code, e.title, e.publication_year, "
            f"(SELECT path FROM image i WHERE i.copy_id = c.copy_id AND i.view = 'front') AS front "
            f"FROM {table} t JOIN edition e ON e.{key} = t.{key} JOIN copy c ON c.edition_id = e.edition_id "
            f"WHERE t.contributor_id = ? AND t.role = ? ORDER BY title_sort_key(e.title, e.language, e.sort_title)", (contributor_id, role)).fetchall()
        if books:
            person["books"][role] = [dict(b) for b in books]
    return person


def candidates(http, name: str) -> list[dict]:
    """Wikidata entries that might be this person, best first."""
    return wikidata.search(http, name)


def suggest(conn: sqlite3.Connection, http, limit: int = 25) -> list[dict]:
    """For people not yet linked (authors first), the likely Wikidata entries to confirm."""
    rows = conn.execute(
        "SELECT p.contributor_id, p.name, "
        "EXISTS (SELECT 1 FROM work_contributor wc WHERE wc.contributor_id = p.contributor_id) AS is_author "
        "FROM contributor p WHERE p.wikidata_id IS NULL "
        "AND (EXISTS (SELECT 1 FROM work_contributor wc WHERE wc.contributor_id = p.contributor_id) "
        "     OR EXISTS (SELECT 1 FROM edition_contributor ec WHERE ec.contributor_id = p.contributor_id)) "
        "ORDER BY is_author DESC, name_sort_key(p.name, p.sort_name) LIMIT ?", (limit,)).fetchall()
    out = []
    for contributor_id, name, _ in rows:
        try:
            found = candidates(http, name)[:4]
            error = None
        except wikidata.WikiError as exc:
            found, error = [], str(exc)
        out.append({"contributor_id": contributor_id, "name": name, "candidates": found, "error": error})
    return out


def unlinked_count(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT count(*) FROM contributor p WHERE p.wikidata_id IS NULL "
        "AND (EXISTS (SELECT 1 FROM work_contributor wc WHERE wc.contributor_id = p.contributor_id) "
        "     OR EXISTS (SELECT 1 FROM edition_contributor ec WHERE ec.contributor_id = p.contributor_id))").fetchone()[0]
