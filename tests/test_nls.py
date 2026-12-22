"""The NLS catalogue: reading MARC records, and talking to a Z39.50 server.

The sample records are real NLS output for "Gardens of the moon" (tests/samples),
as yaz-client prints them. A small parser turns that text back into MARC records.
"""

import shutil
import socket
import subprocess
import time
from pathlib import Path

import pymarc
import pytest
from pymarc import Field, Indicators, Record, Subfield

from shelfmark.core import nls

DATA = Path(__file__).parent / "samples"


def records_from_yaz_text(text: str) -> list[Record]:
    """Parse yaz-client's printed records ('245 10 $a Title : $b Sub') back into MARC."""
    records, current, expect_leader = [], None, False
    for line in text.splitlines():
        if line.startswith("[") and "Record type" in line:
            current = Record(force_utf8=True)
            records.append(current)
            expect_leader = True
            continue
        if current is None or not line.strip():
            continue
        if expect_leader:                          # the first line of each record
            current.leader = pymarc.Leader(line.strip().ljust(24)[:24])
            expect_leader = False
            continue
        tag = line[:3]
        rest = line[4:]
        if int(tag) < 10:
            current.add_field(Field(tag=tag, data=rest))
            continue
        indicators, _, body = rest.partition("$")
        subfields = []
        for p in ("$" + body).split(" $"):
            p = p.lstrip("$").strip()
            if p:
                subfields.append(Subfield(p[0], p[2:] if len(p) > 1 else ""))
        ind = (indicators + "  ")[:2]
        current.add_field(Field(tag=tag, indicators=Indicators(ind[0], ind[1]), subfields=subfields))
    return records


@pytest.fixture(scope="module")
def gardens():
    return records_from_yaz_text((DATA / "nls_gardens_of_the_moon.txt").read_text())


# ---------------------------------------------------------------- reading records

def test_first_edition_record(gardens):
    v = nls.to_values(gardens[0])
    assert v["title"] == "Gardens of the Moon"
    assert v["subtitle"] == "A Tale of the Malazan Book of the Fallen"
    assert v["authors"] == ["Steven Erikson"]
    assert (v["publisher"], v["publication_year"], v["pages"], v["language"]) == ("Bantam Press", 1999, 523, "eng")


def test_anniversary_edition_has_first_published_and_series(gardens):
    v = nls.to_values(gardens[1])
    assert v["publication_year"] == 2009 and v["first_published_year"] == 1999
    assert v["edition_statement"] == "10th anniversary ed"
    assert v["story_series"] == "Malazan Book of the Fallen"
    assert "story_number" not in v                 # libraries rarely record it here


def test_paperback_record(gardens):
    v = nls.to_values(gardens[2])
    assert v["publisher"] == "Bantam Books" and v["publication_year"] == 2007
    assert v["first_published_year"] == 1999
    assert "pages" not in v                         # '1 v.' gives no count
    assert nls.record_isbns(gardens[2]) == {"9780553819571"}


def test_ebook_record_cancelled_isbns_are_not_its_own(gardens):
    assert nls.record_isbns(gardens[3]) == {"9781409083108"}
    v = nls.to_values(gardens[3])
    assert v["pages"] == 728 and v["first_published_year"] == 1999


def test_work_candidates_merge_a_works_editions(gardens):
    works = nls.work_candidates(gardens)
    assert len(works) == 1
    work = works[0]
    assert work["title"] == "Gardens of the Moon"
    assert work["subtitle"] == "A Tale of the Malazan Book of the Fallen"
    assert work["authors"] == ["Steven Erikson"] and work["first_published_year"] == 1999
    assert work["story_series"] == "Malazan Book of the Fallen"
    assert "publisher" not in work and "pages" not in work         # edition fields are not offered
    assert work["seen_in"].startswith("Bantam Press, 1999; Bantam Press, 2009, 10th anniversary ed")


def test_different_works_stay_apart(gardens):
    other = records_from_yaz_text((DATA / "nls_gardens_of_the_moon.txt").read_text())[0]
    other["245"]["a"] = "Memories of ice /"
    assert [w["title"] for w in nls.work_candidates([gardens[0], other])] == ["Gardens of the Moon", "Memories of Ice"]


def test_newer_record_with_264_and_roles():
    r = Record(force_utf8=True)
    r.add_field(Field(tag="008", data="230101s2023    enk           000 1 eng d"))
    r.add_field(Field(tag="020", indicators=Indicators(" ", " "), subfields=[Subfield("a", "9781787637511 (hardback)")]))
    r.add_field(Field(tag="100", indicators=Indicators("1", " "), subfields=[Subfield("a", "Tolkien, J. R. R.,"), Subfield("e", "author.")]))
    r.add_field(Field(tag="245", indicators=Indicators("1", "4"), subfields=[Subfield("a", "The hobbit, or, There and back again /"), Subfield("c", "J.R.R. Tolkien.")]))
    r.add_field(Field(tag="264", indicators=Indicators(" ", "1"), subfields=[Subfield("a", "London :"), Subfield("b", "HarperCollins,"), Subfield("c", "2023.")]))
    r.add_field(Field(tag="264", indicators=Indicators(" ", "4"), subfields=[Subfield("c", "©1937")]))
    r.add_field(Field(tag="300", indicators=Indicators(" ", " "), subfields=[Subfield("a", "310 pages :")]))
    r.add_field(Field(tag="490", indicators=Indicators("1", " "), subfields=[Subfield("a", "Middle-earth ;"), Subfield("v", "book 1")]))
    r.add_field(Field(tag="700", indicators=Indicators("1", " "), subfields=[Subfield("a", "Lee, Alan,"), Subfield("e", "illustrator.")]))
    r.add_field(Field(tag="700", indicators=Indicators("1", " "), subfields=[Subfield("a", "Tolkien, J. R. R."), Subfield("t", "Lord of the rings.")]))
    v = nls.to_values(r)
    assert v["title"] == "The Hobbit, or, There and Back Again"
    assert v["authors"] == ["J. R. R. Tolkien"] and v["illustrators"] == ["Alan Lee"]
    assert (v["publisher"], v["publication_year"], v["first_published_year"], v["pages"]) == ("HarperCollins", 2023, 1937, 310)
    assert (v["story_series"], v["story_number"]) == ("Middle-earth", "1")
    assert nls.record_isbns(r) == {"9781787637511"}


def test_title_case_leaves_names_and_styles_alone():
    assert nls.title_case("the name of the wind") == "The Name of the Wind"
    assert nls.title_case("a song for Arbonne") == "A Song for Arbonne"
    assert nls.title_case("the iPhone and NASA") == "The iPhone and NASA"
    assert nls.title_case("hyperion: a novel") == "Hyperion: A Novel"


def test_non_english_titles_are_left_as_catalogued():
    r = Record(force_utf8=True)
    r.add_field(Field(tag="008", data="230101s2026    po            000 1 por d"))
    r.add_field(Field(tag="245", indicators=Indicators("1", "0"), subfields=[Subfield("a", "Mensagem /")]))
    r.add_field(Field(tag="100", indicators=Indicators("1", " "), subfields=[Subfield("a", "Pessoa, Fernando,"), Subfield("d", "1888-1935.")]))
    v = nls.to_values(r)
    assert (v["title"], v["authors"], v["language"]) == ("Mensagem", ["Fernando Pessoa"], "por")


def test_round_trip_for_storage(gardens):
    back = nls.from_json(nls.as_json(gardens))
    assert [nls.to_values(r) for r in back] == [nls.to_values(r) for r in gardens]


def test_by_isbn_keeps_only_records_with_that_isbn(gardens, monkeypatch):
    queries = []
    monkeypatch.setattr(nls, "search", lambda pqf, limit=8: queries.append(pqf) or gardens)
    found = nls.by_isbn("9780553819571")
    assert found == [gardens[2]]
    assert queries == ["@or @attr 1=7 9780553819571 @attr 1=7 0553819577"]


def test_find_works_query(monkeypatch):
    queries = []
    monkeypatch.setattr(nls, "search", lambda pqf, limit=8: queries.append(pqf) or [])
    nls.find_works('gardens "of" the moon', "Erikson")
    assert queries == ['@and @attr 1=4 @attr 4=1 "gardens  of  the moon" @attr 1=1003 @attr 4=1 "Erikson"']


# ---------------------------------------------------------------- talking to a real Z39.50 server

@pytest.fixture
def ztest(monkeypatch):
    """yaz's own test server, on a free local port."""
    if not shutil.which("yaz-ztest"):
        pytest.skip("yaz is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(["yaz-ztest", f"@:{port}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    monkeypatch.setattr(nls, "SERVER", f"localhost:{port}/Default")
    yield
    server.terminate()


def test_search_against_test_server(ztest):
    records = nls.search("@attr 1=4 computer", limit=3)
    assert len(records) == 3 and nls.to_values(records[0])["title"]


def test_search_with_fewer_hits_than_asked(ztest):
    assert nls.search("@attr 1=4 computer", limit=50)       # out-of-range requests are just skipped


def test_unreachable_server_raises(monkeypatch):
    monkeypatch.setattr(nls, "SERVER", "localhost:1/Default")
    with pytest.raises(nls.NlsError):
        nls.search("@attr 1=4 x")


def test_search_errors_become_nls_errors(monkeypatch):
    def refuse(*args, **kwargs):
        raise nls.z3950.Z3950Error("diagnostic 109: NoSuchDatabase")
    monkeypatch.setattr(nls.z3950, "search", refuse)
    with pytest.raises(nls.NlsError, match="109"):
        nls.search("@attr 1=4 x")
