"""PORBASE: reading UNIMARC records (Latin-1, as Portuguese catalogues send them),
merging printings that share an ISBN, and its place in lookups and title search."""

from pathlib import Path

import pytest
from pymarc import Field, Indicators, Record, Subfield

from shelfmark.core import nls, porbase
from shelfmark.core.lookup import lookup

from test_lookup import NOT_FOUND, conn, fake_client          # noqa: F401  (conn is a fixture)

SAMPLES = Path(__file__).parent / "samples"
MEMORIAL = "9789720046710"


@pytest.fixture(scope="module")
def memorial():
    """A real record, downloaded from zzz.porbase.org: Memorial do convento, 64.ª ed., 2024."""
    return nls.read_records((SAMPLES / "porbase_memorial_do_convento.mrc").read_bytes())[0]


def printing(edition: str, year: int, pages: str = "399, [1] p.") -> Record:
    """Another printing of the same edition, as PORBASE returns several per ISBN."""
    r = Record(force_utf8=True)
    r.add_field(Field(tag="010", indicators=Indicators(" ", " "), subfields=[Subfield("a", "978-972-0-04671-0")]))
    r.add_field(Field(tag="101", indicators=Indicators("0", " "), subfields=[Subfield("a", "por")]))
    r.add_field(Field(tag="200", indicators=Indicators("1", " "),
                      subfields=[Subfield("a", "Memorial do convento"), Subfield("f", "José Saramago")]))
    r.add_field(Field(tag="205", indicators=Indicators(" ", " "), subfields=[Subfield("a", edition)]))
    r.add_field(Field(tag="210", indicators=Indicators(" ", " "),
                      subfields=[Subfield("a", "Porto"), Subfield("c", "Porto Editora"), Subfield("d", str(year))]))
    r.add_field(Field(tag="215", indicators=Indicators(" ", " "), subfields=[Subfield("a", pages)]))
    r.add_field(Field(tag="700", indicators=Indicators(" ", "1"),
                      subfields=[Subfield("a", "Saramago"), Subfield("b", "José"), Subfield("f", "1922-2010")]))
    return r


def test_latin1_record_reads_with_accents(memorial):
    assert memorial["200"]["f"] == "José Saramago" and memorial["205"]["a"] == "64ª ed"


def test_real_record_values(memorial):
    assert porbase.to_values(memorial) == {
        "title": "Memorial do convento", "authors": ["José Saramago"], "publisher": "Porto Editora",
        "publication_year": 2024, "pages": 399, "language": "por", "edition_statement": "64ª ed"}
    assert porbase.record_isbns(memorial) == {MEMORIAL}


def test_utf8_records_still_read():
    r = printing("1ª ed", 2014)
    assert nls.read_records(r.as_marc())[0]["200"]["f"] == "José Saramago"


def test_printings_merge_to_what_they_agree_on(memorial):
    merged = porbase.merge_agreeing([printing("1ª ed", 2014), printing("50ª ed", 2022), memorial])
    assert merged == {"title": "Memorial do convento", "authors": ["José Saramago"],
                      "publisher": "Porto Editora", "pages": 399, "language": "por"}
    assert porbase.merge_agreeing([memorial])["publication_year"] == 2024      # one record: all of it


def test_translation_roles_series_and_markers():
    r = Record(force_utf8=True)
    r.add_field(Field(tag="101", indicators=Indicators("1", " "), subfields=[Subfield("a", "por"), Subfield("c", "eng")]))
    r.add_field(Field(tag="200", indicators=Indicators("1", " "),
                      subfields=[Subfield("a", "<O >senhor dos anéis"), Subfield("e", "a irmandade do anel")]))
    r.add_field(Field(tag="214", indicators=Indicators(" ", "0"),
                      subfields=[Subfield("a", "Lisboa"), Subfield("c", "Europa-América"), Subfield("d", "D.L. 2001")]))
    r.add_field(Field(tag="215", indicators=Indicators(" ", " "), subfields=[Subfield("a", "XII, 446 p.")]))
    r.add_field(Field(tag="225", indicators=Indicators("2", " "),
                      subfields=[Subfield("a", "Livros de bolso Europa-América"), Subfield("v", "560")]))
    r.add_field(Field(tag="454", indicators=Indicators(" ", "1"), subfields=[Subfield("t", "The fellowship of the ring")]))
    r.add_field(Field(tag="700", indicators=Indicators(" ", "1"), subfields=[Subfield("a", "Tolkien"), Subfield("b", "J. R. R.")]))
    r.add_field(Field(tag="702", indicators=Indicators(" ", "1"),
                      subfields=[Subfield("a", "Silva"), Subfield("b", "Fernanda Pinto Rodrigues"), Subfield("4", "730")]))
    r.add_field(Field(tag="702", indicators=Indicators(" ", "1"),
                      subfields=[Subfield("a", "Lee"), Subfield("b", "Alan"), Subfield("4", "440")]))
    v = porbase.to_values(r)
    assert v["title"] == "O senhor dos anéis" and v["subtitle"] == "a irmandade do anel"   # sentence case kept
    assert v["authors"] == ["J. R. R. Tolkien"] and v["translators"] == ["Fernanda Pinto Rodrigues Silva"]
    assert v["illustrators"] == ["Alan Lee"]
    assert (v["publisher"], v["publication_year"], v["pages"]) == ("Europa-América", 2001, 446)
    assert (v["original_language"], v["original_title"]) == ("eng", "The fellowship of the ring")
    assert (v["publisher_series"], v["publisher_number"]) == ("Livros de bolso Europa-América", "560")


def test_portuguese_isbns():
    assert porbase.is_portuguese("9789720046710") and porbase.is_portuguese("9789895706617")
    assert not porbase.is_portuguese("9780593065068") and not porbase.is_portuguese(None)


def test_by_isbn_query_and_filter(monkeypatch, memorial):
    calls = []
    other = printing("1ª ed", 2014)
    other["010"]["a"] = "978-972-0-00000-0"
    monkeypatch.setattr(nls, "search", lambda pqf, limit=8, server=None, syntax="usmarc":
                        calls.append((pqf, server, syntax)) or [memorial, other])
    assert porbase.by_isbn(MEMORIAL) == [memorial]
    assert calls == [(f"@attr 1=7 {MEMORIAL}", porbase.SERVER, "unimarc")]


def test_work_candidates_merge_editions(memorial):
    works = porbase.work_candidates([printing("1ª ed", 2014), memorial])
    assert len(works) == 1
    assert works[0]["authors"] == ["José Saramago"] and works[0]["first_published_year"] == 2014
    assert works[0]["seen_in"].startswith("PORBASE: Porto Editora, 2014, 1ª ed")


# ---------------------------------------------------------------- in the lookup

def test_lookup_asks_porbase_for_portuguese_isbns(conn, memorial):
    asked = []
    result = lookup(conn, MEMORIAL, client=fake_client(NOT_FOUND),
                    porbase_isbn=lambda i: asked.append(("porbase", i)) or [printing("1ª ed", 2014), memorial],
                    nls_isbn=lambda i: asked.append(("nls", i)) or [])
    assert asked[0] == ("porbase", MEMORIAL)
    assert result.values["title"] == "Memorial do convento" and result.values["pages"] == 399
    assert "publication_year" not in result.values and "edition_statement" not in result.values
    assert "porbase" in result.found_in


def test_lookup_skips_porbase_for_other_isbns(conn):
    asked = []
    lookup(conn, "9780593065068", client=fake_client(NOT_FOUND),
           porbase_isbn=lambda i: asked.append(i) or [])
    assert asked == []


def test_porbase_answers_are_cached(conn, memorial):
    asked = []
    for _ in range(2):
        lookup(conn, MEMORIAL, client=fake_client(NOT_FOUND), porbase_isbn=lambda i: asked.append(i) or [memorial])
    assert len(asked) == 1


def test_porbase_errors_reported(conn):
    def down(isbn):
        raise nls.NlsError("could not connect")
    result = lookup(conn, MEMORIAL, client=fake_client(NOT_FOUND), porbase_isbn=down)
    assert result.errors == ["porbase: could not connect"]


# ---------------------------------------------------------------- title search in the app

def test_find_work_asks_both_catalogues(tmp_path, memorial):
    from test_web import FakeNls, fake_lookup_client
    from shelfmark.web import create_app
    pt = FakeNls(title_records=[memorial])
    uk = FakeNls(title_records=[])
    app = create_app(tmp_path, lookup_client=fake_lookup_client(), nls=uk, porbase=pt)
    data = app.test_client().get("/find-work?title=memorial do convento&author=Saramago").get_json()
    assert pt.asked == [("title", "memorial do convento", "Saramago")] and uk.asked
    assert [w["title"] for w in data["works"]] == ["Memorial do convento"]
    assert data["works"][0]["seen_in"].startswith("PORBASE:")


def test_find_work_one_catalogue_down(tmp_path, memorial):
    from test_web import FakeNls, fake_lookup_client
    from shelfmark.web import create_app

    class Down:
        by_isbn = None

        @staticmethod
        def find_works(title, author=None):
            raise nls.NlsError("timed out")
    app = create_app(tmp_path, lookup_client=fake_lookup_client(), nls=Down, porbase=FakeNls(title_records=[memorial]))
    data = app.test_client().get("/find-work?title=memorial").get_json()
    assert data["works"] and data["error"] == "Could not search NLS: timed out."


def test_character_codes_from_the_server_are_turned_back():
    r = printing("1U+00AA ed", 2026)
    assert porbase.to_values(r)["edition_statement"] == "1ª ed"
