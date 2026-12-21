"""The National Library of Scotland catalogue, over Z39.50.

NLS gets a legal deposit copy of every UK book, and its catalogue includes the
British National Bibliography (BNB). Its Z39.50 server is open: no login.
BNB records may be downloaded one by one for non-commercial cataloguing.

Z39.50 is an old library protocol, not HTTP, so this module runs `yaz-client`
(from the `yaz` package) and reads the MARC records it saves. MARC is the library
record format: numbered fields such as 245 (title) and 100 (author), each with
lettered subfields ($a, $b, ...).

Two uses:
- by_isbn: a third ISBN source, after Open Library and Google Books.
- find_works: search by title, to fill the work-level fields of a book whose
  own edition is not catalogued (common for small-press limited editions).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import pymarc

from shelfmark.core import isbn as isbn_tools

SERVER = os.environ.get("SHELFMARK_Z3950", "nls.alma.exlibrisgroup.com:1921/44NLS_INST")
TIMEOUT = 20.0      # seconds for one whole search
MAX_RECORDS = 8


class NlsError(Exception):
    """The catalogue could not be asked (not installed, unreachable, timed out)."""


# ---------------------------------------------------------------- talking to the server

def _quote(text: str) -> str:
    """A search term in the PQF query language: quoted, with characters that would break it removed."""
    return '"' + re.sub(r'["\\{}]', " ", text).strip() + '"'


def read_records(data: bytes) -> list[pymarc.Record]:
    """MARC records from ISO 2709 bytes (MARC 21 or UNIMARC).

    Each record is read as UTF-8 if it is valid UTF-8, otherwise as Latin-1:
    Portuguese catalogues send Latin-1 even when the record says otherwise.
    """
    records = []
    for chunk in data.split(b"\x1d"):
        chunk = chunk.strip(b"\r\n")
        if len(chunk) < 24:
            continue
        chunk += b"\x1d"
        try:
            chunk.decode("utf-8")
            record = pymarc.Record(data=chunk, to_unicode=True, force_utf8=True)
        except UnicodeDecodeError:
            try:
                record = _latin1_record(chunk)
            except Exception:
                continue
        except Exception:
            continue
        records.append(_composed(record))
    return records


def _composed(record: pymarc.Record) -> pymarc.Record:
    """Use the composed form of accented letters (NFC), as typed text has.

    Converted records can hold 'e' + a separate accent mark; it looks the same as 'é'
    but does not compare equal, so 'José' would become a second person.
    """
    nfc = lambda v: unicodedata.normalize("NFC", v) if isinstance(v, str) else v
    for f in record.fields:
        if f.is_control_field():
            f.data = nfc(f.data)
        else:
            f.subfields = [pymarc.Subfield(sf.code, nfc(sf.value)) for sf in f.subfields]
    return record


def to_utf8(data: bytes, charset: str) -> bytes:
    """Convert MARC records from an old library character set (e.g. ISO5426) to UTF-8, with yaz-marcdump.

    yaz-marcdump rewrites each record properly (lengths and directory), which a plain
    text conversion of the bytes would break.
    """
    if not shutil.which("yaz-marcdump"):
        raise NlsError("yaz-marcdump is not installed")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "in.mrc"
        source.write_bytes(data)
        run = subprocess.run(["yaz-marcdump", "-f", charset, "-t", "UTF-8", "-o", "marc", str(source)],
                             capture_output=True, timeout=TIMEOUT)
        if run.returncode != 0:
            raise NlsError(f"could not convert records from {charset}")
        return run.stdout


def _latin1_record(chunk: bytes) -> pymarc.Record:
    """Read a record whose text is Latin-1: parse it as raw bytes, then decode each value."""
    raw = pymarc.Record(data=chunk, to_unicode=False)
    text = lambda v: v.decode("iso8859-1") if isinstance(v, bytes) else v
    record = pymarc.Record(force_utf8=True)
    record.leader = pymarc.Leader(text(str(raw.leader)))
    for f in raw.fields:
        if f.is_control_field():
            record.add_field(pymarc.Field(tag=f.tag, data=text(f.data)))
        else:
            record.add_field(pymarc.Field(
                tag=f.tag, indicators=pymarc.Indicators(*(text(i) for i in f.indicators)),
                subfields=[pymarc.Subfield(text(sf.code), text(sf.value)) for sf in f.subfields]))
    return record


def search(pqf: str, limit: int = MAX_RECORDS, server: str | None = None,
           syntax: str = "usmarc", charset: str | None = None) -> list[pymarc.Record]:
    """Run one search (in PQF, yaz's query language) and return up to `limit` MARC records.

    Records are asked for one at a time, so a search with fewer hits than `limit`
    simply returns what there is. `server` defaults to NLS; PORBASE passes its own,
    with syntax 'unimarc' and charset 'ISO5426' (the character set its records use).
    """
    if not shutil.which("yaz-client"):
        raise NlsError("yaz-client is not installed")
    commands = [f"format {syntax}", f"find {pqf}"] + [f"show {n}" for n in range(1, limit + 1)] + ["quit"]
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "records.mrc"
        try:
            # yaz-client also prints the records, in whatever character set they use:
            # read that output leniently, it is only checked for the connection message.
            run = subprocess.run(["yaz-client", "-m", str(out), server or SERVER], input="\n".join(commands) + "\n",
                                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise NlsError("timed out") from None
        if "Connecting...OK" not in run.stdout:
            raise NlsError("could not connect")
        if not out.exists():
            return []
        data = out.read_bytes()
        return read_records(to_utf8(data, charset) if charset else data)


def by_isbn(isbn13: str) -> list[pymarc.Record]:
    """Records whose own ISBN (020 $a) is this one, as ISBN-13 or ISBN-10."""
    isbn10 = isbn_tools.isbn13_to_10(isbn13)
    forms = [isbn13] + ([isbn10] if isbn10 else [])
    pqf = f"@attr 1=7 {forms[0]}" if len(forms) == 1 else f"@or @attr 1=7 {forms[0]} @attr 1=7 {forms[1]}"
    return [r for r in search(pqf) if isbn13 in record_isbns(r)]


def find_works(title: str, author: str | None = None) -> list[pymarc.Record]:
    """Records whose title (and author, if given) matches."""
    pqf = f"@attr 1=4 @attr 4=1 {_quote(title)}"
    if author and author.strip():
        pqf = f"@and {pqf} @attr 1=1003 @attr 4=1 {_quote(author)}"
    return search(pqf)


# ---------------------------------------------------------------- MARC record -> form fields

SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of",
               "on", "or", "so", "the", "to", "up", "with", "yet"}


def title_case(text: str | None) -> str | None:
    """Library records use sentence case ('Gardens of the moon'). English titles get title case.

    Only all-lowercase words change, so names and styled words ('iPhone', 'NASA') are safe.
    """
    if not text:
        return text
    words = text.split(" ")
    out = []
    for i, word in enumerate(words):
        starts = i == 0 or out[-1].endswith((":", "—", "-", "."))
        bare = word.strip(",;:.!?()")
        if word.islower() and (starts or i == len(words) - 1 or bare not in SMALL_WORDS):
            word = word[0].upper() + word[1:]
        out.append(word)
    return " ".join(out)


def _clean(text: str | None) -> str | None:
    """Strip the punctuation libraries put between fields: 'Gardens of the moon :' -> 'Gardens of the moon'."""
    if text is None:
        return None
    text = re.sub(r"\s*[:;/,=]\s*$", "", text.strip())
    # A final full stop goes, unless it ends an initial ('Tolkien, J. R. R.').
    if text.endswith(".") and not re.search(r"(?:^|[\s.])\w\.$", text):
        text = text[:-1]
    return text.strip() or None


def _sub(record: pymarc.Record, tag: str, code: str) -> str | None:
    for f in record.get_fields(tag):
        values = f.get_subfields(code)
        if values:
            return values[0]
    return None


def _person(name: str | None) -> str | None:
    """'Erikson, Steven.' -> 'Steven Erikson'."""
    name = _clean(name)
    if not name:
        return None
    if "," in name:
        surname, _, given = name.partition(",")
        name = f"{given.strip()} {surname.strip()}"
    return name


def record_isbns(record: pymarc.Record) -> set[str]:
    """The record's own ISBNs (020 $a), as ISBN-13."""
    found = set()
    for f in record.get_fields("020"):
        for value in f.get_subfields("a"):
            digits = re.sub(r"[^0-9Xx]", "", value.split()[0]) if value.split() else ""
            if len(digits) == 10 and isbn_tools.is_valid_isbn10(digits):
                digits = isbn_tools.isbn10_to_13(digits)
            normal = digits
            if normal and isbn_tools.is_valid_isbn13(normal):
                found.add(normal)
    return found


def _year(text: str | None) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", text or "")
    return int(match.group(1)) if match else None


def _first_published(record: pymarc.Record) -> int | None:
    """From a copyright date ('2009, c1999', '©1999') or a note ('Originally published: 1999')."""
    for tag in ("264", "260"):
        for f in record.get_fields(tag):
            for c in f.get_subfields("c"):
                match = re.search(r"(?:c|©|℗)\s?(1[5-9]\d\d|20\d\d)", c)
                if match:
                    return int(match.group(1))
    for f in record.get_fields("500"):
        text = " ".join(f.get_subfields("a"))
        if re.search(r"originally published|first published", text, re.I):
            return _year(text)
    return None


def _publication(record: pymarc.Record) -> tuple[str | None, int | None]:
    """Publisher and year: from 264 (publication, newer records) or 260 (older records)."""
    for f in record.get_fields("264"):
        if f.indicator2 == "1":
            return _clean((f.get_subfields("b") or [None])[0]), _year((f.get_subfields("c") or [""])[0])
    for f in record.get_fields("260"):
        return _clean((f.get_subfields("b") or [None])[0]), _year((f.get_subfields("c") or [""])[0])
    return None, None


def _pages(record: pymarc.Record) -> int | None:
    """'xiv, 523 p.' or '728 pages' -> the largest page count. '1 v.' -> None."""
    text = " ".join(" ".join(f.get_subfields("a")) for f in record.get_fields("300"))
    counts = [int(n) for n in re.findall(r"(\d+)\s*(?:p\b|pages)", text)]
    return max(counts) if counts else None


def _people(record: pymarc.Record) -> dict[str, list[str]]:
    """Authors from 100 and 700; translators and illustrators from 700 $e (relator term)."""
    people = {"authors": [], "translators": [], "illustrators": []}
    main = _person(_sub(record, "100", "a"))
    if main:
        people["authors"].append(main)
    for f in record.get_fields("700"):
        if f.get_subfields("t"):            # a related work, not a person on this book
            continue
        name = _person((f.get_subfields("a") or [None])[0])
        role = " ".join(f.get_subfields("e") + f.get_subfields("4")).lower()
        if not name:
            continue
        if "translat" in role or "trl" in role:
            people["translators"].append(name)
        elif "illustrat" in role or "ill" in role.split():
            people["illustrators"].append(name)
        elif not role or "author" in role or "aut" in role.split():
            people["authors"].append(name)
    return {k: list(dict.fromkeys(v)) for k, v in people.items()}


def _series(record: pymarc.Record) -> tuple[str | None, str | None]:
    """Series name and number: 490 (as printed), else 800 $t / 830 $a (standard form)."""
    for tag, name_code in (("490", "a"), ("800", "t"), ("830", "a")):
        for f in record.get_fields(tag):
            name = _clean((f.get_subfields(name_code) or [None])[0])
            if name:
                number = _clean((f.get_subfields("v") or [None])[0])
                number = re.sub(r"^(?:v|vol|book|bk|no)\.?\s*", "", number, flags=re.I) if number else None
                return name, number
    return None, None


def to_values(record: pymarc.Record) -> dict:
    """The form fields this record can fill."""
    lang = record["008"].data[35:38].strip() if record["008"] and len(record["008"].data) >= 38 else None
    english = lang == "eng"
    tidy = title_case if english else (lambda s: s)
    publisher, year = _publication(record)
    series, number = _series(record)
    original = _sub(record, "041", "h")
    values = {
        "title": tidy(_clean(_sub(record, "245", "a"))),
        "subtitle": tidy(_clean(_sub(record, "245", "b"))),
        **_people(record),
        "publisher": publisher,
        "publication_year": year,
        "first_published_year": _first_published(record),
        "pages": _pages(record),
        "language": lang or None,
        "original_language": original if original and original != lang else None,
        "edition_statement": _clean(_sub(record, "250", "a")),
        "story_series": tidy(series),
        "story_number": number,
    }
    return {k: v for k, v in values.items() if v not in (None, "", [])}


# Fields that describe the work, not one edition: what "Find work by title" fills.
WORK_FIELDS = ("title", "subtitle", "authors", "translators", "first_published_year",
               "original_language", "story_series", "story_number")


def work_candidates(records: list[pymarc.Record]) -> list[dict]:
    """One entry per work in the records, merged across that work's editions.

    Records with the same title and authors are one work: each field comes from the
    first record that has it, and the first-published year is the earliest year seen
    (a first edition's publication year counts). 'seen_in' lists the editions, so
    you can tell what the records were.
    """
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
        years = [y for v in editions for y in (v.get("first_published_year"), v.get("publication_year")) if y]
        if years:
            work["first_published_year"] = min(years)
        work["seen_in"] = "; ".join(
            ", ".join(str(x) for x in (v.get("publisher"), v.get("publication_year"), v.get("edition_statement")) if x)
            for v in editions[:4])
        out.append(work)
    return out


def as_json(records: list[pymarc.Record]) -> list[dict]:
    """Records as plain data, to keep raw in source_record."""
    return [r.as_dict() for r in records]


def from_json(data: list[dict]) -> list[pymarc.Record]:
    return pymarc.parse_json_to_array(io.StringIO(json.dumps(data))) if data else []
