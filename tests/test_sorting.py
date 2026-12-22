"""Titles file without a leading article, in the edition's language."""

import pymarc
import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, porbase
from shelfmark.core.catalogue import BookInput, list_books, list_series, load_book, save_book
from shelfmark.core.db import title_sort_key as key
from shelfmark.web import create_app


def first(k: str) -> str:
    return k.split("  ")[0]


@pytest.mark.parametrize("title, language, files_as", [
    ("O século dos imbecis", "por", "seculo dos imbecis"),
    ("Os Lusíadas", "por", "lusiadas"),
    ("As intermitências da morte", "por", "intermitencias da morte"),
    ("A viagem do elefante", "por", "viagem do elefante"),
    ("Um livro", "por", "livro"),
    ("The Hobbit", "eng", "hobbit"),
    ("A Song of Ice and Fire", "eng", "song of ice and fire"),
    ("As I Lay Dying", "eng", "as i lay dying"),           # 'As' is an article only in Portuguese
    ("I, Robot", "eng", "i, robot"),
    ("L'Étranger", "fra", "etranger"),
    ("I promessi sposi", "ita", "promessi sposi"),
    ("Der Steppenwolf", "deu", "steppenwolf"),
    ("El nombre del viento", "spa", "nombre del viento"),
    ("'Salem's Lot", "eng", "salem's lot"),                # leading quote ignored
    ("The", "eng", "the"),                                 # an article alone stays
    ("Mensagem", "por", "mensagem"),
    ("Theodore Boone", "eng", "theodore boone"),          # 'the' only as a whole word
])
def test_title_files_without_its_article(title, language, files_as):
    assert first(key(title, language)) == files_as


def test_sort_as_wins_and_unknown_language_uses_common_articles():
    assert first(key("The Hobbit", "eng", "Hobbit, The")) == "hobbit, the"
    assert first(key("Os Lusíadas", None)) == "lusiadas"
    assert first(key("The Wheel of Time", None)) == "wheel of time"


def test_ties_are_broken_by_the_full_title():
    assert key("A Odisseia", "por") != key("Odisseia", "por")
    assert sorted(["A Odisseia", "Odisseia"], key=lambda t: key(t, "por")) == ["A Odisseia", "Odisseia"]


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths, tmp_path
    conn.close()


def test_library_and_series_order(env):
    conn, paths, _ = env
    for title, lang, series in [("O século dos imbecis", "por", None), ("Mensagem", "por", None),
                                ("The Hobbit", "eng", "The Legendarium"), ("Dune", "eng", "Dune"),
                                ("Ensaio sobre a cegueira", "por", None), ("Zorro", "spa", "A Zorro saga")]:
        save_book(conn, paths, BookInput(title=title, language=lang, story_series=series))
    assert [b["title"] for b in list_books(conn, sort="title")] == [
        "Dune", "Ensaio sobre a cegueira", "The Hobbit", "Mensagem", "O século dos imbecis", "Zorro"]
    assert [s["name"] for s in list_series(conn)] == ["Dune", "The Legendarium", "A Zorro saga"]


def test_sort_as_saved_from_the_form(env):
    conn, paths, data = env
    code = save_book(conn, paths, BookInput(title="The The: a biography", language="eng"))
    c = create_app(data, lookup_client=object()).test_client()
    assert 'name="sort_title"' in c.get(f"/book/{code}/edit").get_data(as_text=True)
    c.post(f"/book/{code}/edit", data={"title": "The The: a biography", "language": "eng",
                                       "sort_title": "The The", "status": "owned"})
    assert load_book(conn, code)["sort_title"] == "The The"


def test_porbase_markers_give_the_filing_title():
    record = pymarc.Record(force_utf8=True)
    record.add_field(pymarc.Field(tag="200", indicators=pymarc.Indicators("1", " "),
                                  subfields=[pymarc.Subfield("a", "?O ?século dos imbecis")]))
    values = porbase.to_values(record)
    assert values["title"] == "O século dos imbecis" and values["sort_title"] == "século dos imbecis"
    record["200"].subfields = [pymarc.Subfield("a", "\x98Os \x9cLusíadas")]
    assert porbase.to_values(record)["sort_title"] == "Lusíadas"
    record["200"].subfields = [pymarc.Subfield("a", "Mensagem")]
    assert porbase.to_values(record).get("sort_title") is None
