"""Database connection and migrations.

Migrations are SQL files in shelfmark/migrations, named NNNN_description.sql.
The current version is stored in SQLite's PRAGMA user_version.
Each migration runs once, in order, inside a transaction.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from importlib import resources
from pathlib import Path

_MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def fold(text) -> str:
    """Text for searching: lower case, without accents ('Zafón' -> 'zafon')."""
    if text is None:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def name_sort_key(name, sort_name=None) -> str:
    """How a person sorts: their 'sort as' value if set, otherwise by the last word of the name.

    'Steven Erikson' -> 'erikson steven erikson'; with sort_name 'Le Guin, Ursula K.' -> 'le guin, ursula k.'
    """
    if sort_name:
        return fold(sort_name)
    words = (name or "").split()
    return f"{fold(words[-1])} {fold(name)}" if words else ""


# Leading articles skipped when sorting titles, by edition language (ISO 639-3).
ARTICLES = {
    "eng": ("the", "a", "an"),
    "por": ("o", "a", "os", "as", "um", "uma", "uns", "umas"),
    "spa": ("el", "la", "los", "las", "un", "una", "unos", "unas"),
    "fra": ("le", "la", "les", "un", "une", "des"),
    "ita": ("il", "lo", "la", "i", "gli", "le", "un", "uno", "una"),
    "deu": ("der", "die", "das", "ein", "eine"),
    "nld": ("de", "het", "een"),
}
# For names with no language (series, box sets) or an edition without one.
ARTICLES_ANY = ("the", "a", "an", "o", "os", "as", "um", "uma", "uns", "umas")
ELIDED = ("l'", "l\u2019")          # French and Italian: L'Étranger, L'amica geniale
_LEADING = "\"'\u2018\u2019\u201c\u201d\u00ab\u00bb\u00bf\u00a1([.\u2026 "


def title_sort_key(title, language=None, sort_title=None) -> str:
    """How a title sorts: its 'sort as' value if set, otherwise without a leading article.

    'O século dos imbecis' (por) -> 'seculo dos imbecis  o seculo dos imbecis'
    'The Hobbit' (eng) -> 'hobbit  the hobbit'; "L'Étranger" (fra) -> 'etranger  l'etranger'
    The full title follows (after two spaces), so equal keys still sort the same way each time.
    """
    full = fold(title).strip()
    if sort_title:
        return f"{fold(sort_title).strip()}  {full}"
    text = full.lstrip(_LEADING)
    articles = ARTICLES.get((language or "").strip().lower(), ARTICLES_ANY)
    head = text
    for prefix in ELIDED:
        if language in (None, "", "fra", "ita") and text.startswith(prefix) and len(text) > len(prefix):
            head = text[len(prefix):]
            break
    else:
        first, _, rest = text.partition(" ")
        if rest and first in articles:
            head = rest
    return f"{head.lstrip(_LEADING)}  {full}"


def connect(db_path: Path) -> sqlite3.Connection:
    """Open the database with the settings shelfmark relies on."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.create_function("fold", 1, fold, deterministic=True)
    conn.create_function("name_sort_key", 2, name_sort_key, deterministic=True)
    conn.create_function("title_sort_key", 3, title_sort_key, deterministic=True)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def available_migrations() -> list[tuple[int, str, str]]:
    """Return (version, file name, SQL) for every migration, in order."""
    folder = resources.files("shelfmark").joinpath("migrations")
    found = []
    for item in folder.iterdir():
        match = _MIGRATION_NAME.match(item.name)
        if match:
            found.append((int(match.group(1)), item.name, item.read_text(encoding="utf-8")))
    found.sort()
    versions = [v for v, _, _ in found]
    if versions != list(range(1, len(versions) + 1)):
        raise RuntimeError(f"Migration numbers must run 1, 2, 3… without gaps: {versions}")
    return found


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply any migrations newer than the database. Return the names applied.

    Foreign keys are switched off while migrations run, as SQLite recommends,
    because changing a table's constraints means rebuilding the table.
    They are checked again before switching them back on.
    """
    current = schema_version(conn)
    applied = []
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for version, name, sql in available_migrations():
            if version <= current:
                continue
            # executescript commits any open transaction first, so wrap each file in its own.
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
            problems = conn.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise RuntimeError(f"{name} left broken references: {problems[:5]}")
            applied.append(name)
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return applied
