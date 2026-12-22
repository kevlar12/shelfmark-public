"""PORBASE, the Portuguese national union catalogue (National Library of Portugal and
other Portuguese libraries), over Z39.50.

The BNP publishes its data openly (CC0); the server list is at zzz.porbase.org.
Records are UNIMARC, the format used in Portugal: the same ideas as MARC 21 with
different numbers, e.g. 200 title, 205 edition, 210 publication, 215 pages,
225 series, 700/701/702 people.

Portuguese publishers often keep one ISBN across printings ("edições"), so an
ISBN can return several records. `merge_agreeing` keeps only what they all say.
"""

from __future__ import annotations

import os
import re

import pymarc

from shelfmark.core import isbn as isbn_tools
from shelfmark.core import nls
from shelfmark.core.nls import NlsError as PorbaseError  # noqa: F401  (same failure kinds)

SERVER = os.environ.get("SHELFMARK_PORBASE_SERVER", "z3950.porbase.bnportugal.gov.pt:210/porbase")
PORTUGUESE_PREFIXES = ("978972", "978989")


def is_portuguese(isbn13: str | None) -> bool:
    return bool(isbn13) and isbn13.startswith(PORTUGUESE_PREFIXES)


def search(pqf: str) -> list[pymarc.Record]:
    # Over Z39.50, PORBASE sends ISO 5426 (an older library character set, declared in
    # field 100 as '0103'); records downloaded from its website come as Latin-1 instead.
    return nls.search(pqf, server=SERVER, syntax="unimarc", charset="ISO5426")


def by_isbn(isbn13: str) -> list[pymarc.Record]:
    """Records whose ISBN (010 $a) is this one."""
    return [r for r in search(f"@attr 1=7 {isbn13}") if isbn13 in record_isbns(r)]


def find_works(title: str, author: str | None = None) -> list[pymarc.Record]:
    pqf = f"@attr 1=4 @attr 4=1 {nls._quote(title)}"
    if author and author.strip():
        pqf = f"@and {pqf} @attr 1=1003 @attr 4=1 {nls._quote(author)}"
    return search(pqf)


# ---------------------------------------------------------------- UNIMARC record -> form fields

# Relator codes (UNIMARC $4) for the roles shelfmark has.
ROLE_CODES = {"070": "authors", "730": "translators", "440": "illustrators"}


def _subs(record, tag: str, code: str) -> list[str]:
    return [v for f in record.get_fields(tag) for v in f.get_subfields(code)]


def _first(record, tag: str, code: str) -> str | None:
    values = _subs(record, tag, code)
    return values[0] if values else None


def _clean(text: str | None) -> str | None:
    """Strip non-sorting markers ('<O >quarto livro', '?O ?século') and trailing punctuation.

    The Z39.50 server writes some characters as codes ('1U+00AA ed' for '1ª ed'):
    those are turned back into the characters.
    """
    if not text:
        return None
    text = re.sub(r"U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"[<>\x88\x89\x98\x9c]", "", text).strip()
    # Over Z39.50 the server sends the non-sort markers as question marks: '?O ?século'.
    text = re.sub(r"^\?(\S{1,12}\s+)\?(?=\w)", r"\1", text)
    text = re.sub(r"\s*[:;/,=]\s*$", "", text)
    return text or None


def _filing_title(text: str | None) -> str | None:
    """Where the record says a title files: the part after its non-sort markers.

    '?O ?século dos imbecis' or '\x98O \x9cséculo dos imbecis' -> 'século dos imbecis'.
    None when the record has no markers (shelfmark's own rule then applies).
    """
    if not text:
        return None
    match = re.match(r"^(?:\?\S{1,12}\s+\?|<[^>]{1,12}>|[\x88\x98][^\x89\x9c]{1,12}[\x89\x9c])\s*(?=\w)", text)
    return _clean(text[match.end():]) if match else None


def _person(field: pymarc.Field) -> str | None:
    """'Saramago' + 'José' -> 'José Saramago'."""
    surname = _clean((field.get_subfields("a") or [None])[0])
    forename = _clean((field.get_subfields("b") or [None])[0])
    if not surname:
        return None
    return f"{forename} {surname}" if forename else surname


def record_isbns(record: pymarc.Record) -> set[str]:
    found = set()
    for value in _subs(record, "010", "a"):
        digits = re.sub(r"[^0-9Xx]", "", value.split()[0]) if value.split() else ""
        if len(digits) == 10 and isbn_tools.is_valid_isbn10(digits):
            digits = isbn_tools.isbn10_to_13(digits)
        if digits and isbn_tools.is_valid_isbn13(digits):
            found.add(digits)
    return found


def _people(record: pymarc.Record) -> dict[str, list[str]]:
    people = {"authors": [], "translators": [], "illustrators": []}
    for tag in ("700", "701"):                     # main and other authors
        for f in record.get_fields(tag):
            name = _person(f)
            if name:
                people["authors"].append(name)
    for f in record.get_fields("702"):              # others, with a role code
        name = _person(f)
        role = ROLE_CODES.get((f.get_subfields("4") or [""])[0])
        if name and role:
            people[role].append(name)
    if not people["authors"]:
        for f in record.get_fields("710", "711"):   # a body as author
            name = _clean((f.get_subfields("a") or [None])[0])
            if name:
                people["authors"].append(name)
    return {k: list(dict.fromkeys(v)) for k, v in people.items()}


def _year(text: str | None) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", text or "")
    return int(match.group(1)) if match else None


def _publication(record) -> tuple[str | None, int | None]:
    """Publisher and year from 210 (or 214 in newer records): '$aPorto$cPorto Editora$d2024'."""
    for tag in ("214", "210"):
        for f in record.get_fields(tag):
            publisher = _clean((f.get_subfields("c") or [None])[0])
            year = _year((f.get_subfields("d") or [""])[0])
            if publisher or year:
                return publisher, year
    return None, None


def _pages(record) -> int | None:
    """'399, [1] p.' -> 399 (bracketed, unnumbered pages left out)."""
    text = re.sub(r"\[[^\]]*\]", "", " ".join(_subs(record, "215", "a")))
    counts = [int(n) for n in re.findall(r"(\d+)\s*[,\s]*(?:p\b|pág|páginas)", text)]
    return max(counts) if counts else None


def _series(record) -> tuple[str | None, str | None]:
    for f in record.get_fields("225"):
        name = _clean((f.get_subfields("a") or [None])[0])
        if name:
            return name, _clean((f.get_subfields("v") or [None])[0])
    for f in record.get_fields("410", "461"):
        name = _clean((f.get_subfields("t") or [None])[0])
        if name:
            return name, _clean((f.get_subfields("v") or [None])[0])
    return None, None


def _original_title_note(record) -> str | None:
    """The original title of a translation, from a note: 'Tít. orig.: Morgon og kveld'.

    Portuguese records usually give it this way rather than in field 454 ('translation of').
    """
    for text in _subs(record, "300", "a") + _subs(record, "304", "a"):
        match = re.search(r"T[íi]t(?:ulo|\.)?\s*orig(?:inal|\.)?\s*:?\s*(.+)", text, re.I)
        if match:
            return _clean(match.group(1).strip().rstrip("."))
    return None


def to_values(record: pymarc.Record) -> dict:
    """The form fields this record can fill. Titles keep Portuguese sentence case."""
    publisher, year = _publication(record)
    series, number = _series(record)
    language = _first(record, "101", "a")
    original = _first(record, "101", "c")
    values = {
        "title": _clean(_first(record, "200", "a")),
        "sort_title": _filing_title(_first(record, "200", "a")),
        "subtitle": _clean(_first(record, "200", "e")),
        **_people(record),
        "publisher": publisher,
        "publication_year": year,
        "pages": _pages(record),
        "language": language,
        "original_language": original if original and original != language else None,
        "original_title": _clean(_first(record, "454", "t")) or _original_title_note(record),
        "edition_statement": _clean(_first(record, "205", "a")),
        "publisher_series": series,
        "publisher_number": number,
    }
    return {k: v for k, v in values.items() if v not in (None, "", [])}


def merge_agreeing(records: list[pymarc.Record]) -> dict:
    """Values from several printings of one ISBN: keep each field only if they all agree."""
    all_values = [to_values(r) for r in records]
    if not all_values:
        return {}
    merged = {}
    for name in all_values[0]:
        values = [v.get(name) for v in all_values]
        if all(v == values[0] for v in values):
            merged[name] = values[0]
    return merged


WORK_FIELDS = ("title", "subtitle", "authors", "translators", "original_title", "original_language",
               "first_published_year")


def work_candidates(records: list[pymarc.Record]) -> list[dict]:
    """One entry per work, merged across its records (as nls.work_candidates)."""
    groups: dict[tuple, list[dict]] = {}
    for record in records:
        v = to_values(record)
        if v.get("title"):
            groups.setdefault((v["title"].lower(), tuple(v.get("authors", []))), []).append(v)
    out = []
    for editions in groups.values():
        work = {}
        for v in editions:
            for k in WORK_FIELDS:
                if k in v and k not in work:
                    work[k] = v[k]
        years = [v["publication_year"] for v in editions if v.get("publication_year")]
        if years:
            work["first_published_year"] = min(years)
        work["seen_in"] = "PORBASE: " + "; ".join(
            ", ".join(str(x) for x in (v.get("publisher"), v.get("publication_year"), v.get("edition_statement")) if x)
            for v in editions[:4])
        out.append(work)
    return out
