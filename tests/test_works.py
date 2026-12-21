"""Works linked to Wikidata, and the closed "From Wikipedia" section on book pages."""

import re

import httpx
import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, works
from shelfmark.core.catalogue import BookInput, load_book, save_book
from shelfmark.web import create_app

ODYSSEY = "Q35160"
SEARCH = {"search": [
    {"id": ODYSSEY, "label": "Odyssey", "description": "epic poem attributed to Homer"},
    {"id": "Q1185092", "label": "The Odyssey", "description": "1997 television miniseries"},
]}
ENTITY = {"entities": {ODYSSEY: {
    "id": ODYSSEY,
    "labels": {"en": {"value": "Odyssey"}, "pt": {"value": "Odisseia"}},
    "descriptions": {"en": {"value": "epic poem attributed to Homer"}},
    "claims": {},
    "sitelinks": {"enwiki": {"title": "Odyssey"}, "ptwiki": {"title": "Odisseia"}},
}}}
SUMMARIES = {
    "en": {"title": "Odyssey", "extract": "The Odyssey is one of two major epics attributed to Homer.",
           "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Odyssey"}}},
    "pt": {"title": "Odisseia", "extract": "A Odisseia é um dos dois principais poemas épicos atribuídos a Homero.",
           "content_urls": {"desktop": {"page": "https://pt.wikipedia.org/wiki/Odisseia"}}},
}


def fake_wiki() -> httpx.Client:
    def handler(request: httpx.Request):
        if request.url.host == "www.wikidata.org":
            if request.url.params.get("action") == "wbsearchentities":
                return httpx.Response(200, json=SEARCH)
            ids = request.url.params.get("ids")
            return httpx.Response(200, json=ENTITY if ids == ODYSSEY else {"entities": {ids: {"missing": ""}}})
        lang = request.url.host.split(".")[0]
        return httpx.Response(200, json=SUMMARIES[lang]) if lang in SUMMARIES else httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def site(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    pt = save_book(conn, paths, BookInput(title="Odisseia", authors=["Homero"], language="por",
                                          about="Tradução de Frederico Lourenço."))
    en = save_book(conn, paths, BookInput(title="The Odyssey", authors=["Homer"], language="eng"))
    yield create_app(tmp_path, wiki_client=fake_wiki()).test_client(), conn, pt, en
    conn.close()


def test_link_and_articles_in_the_editions_language_first(site):
    _, conn, pt, _ = site
    work = load_book(conn, pt)["work_id"]
    works.link(conn, fake_wiki(), work, "q35160")
    text = works.wikipedia(conn, work, "por")
    assert text["wikidata_id"] == ODYSSEY and text["label"] == "Odisseia"
    assert [a["lang"] for a in text["articles"]] == ["pt", "en"]
    assert [a["lang"] for a in works.wikipedia(conn, work, "eng")["articles"]] == ["en", "pt"]
    assert load_book(conn, pt)["synopsis"] is None             # never copied into ShelfMark's fields
    works.unlink(conn, work)
    assert works.wikipedia(conn, work) == {}


def test_book_page_section_is_closed_and_warns(site):
    c, conn, pt, _ = site
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    assert "From Wikipedia" not in page and "Find on Wikipedia" in page
    works.link(conn, fake_wiki(), load_book(conn, pt)["work_id"], ODYSSEY)
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    section = re.search(r'<details class="wiki">.*?</details>', page, re.S).group(0)
    assert "<details class=\"wiki\">" in section and " open" not in section.split(">")[0]
    assert "may contain spoilers" in section and "A Odisseia é" in section
    assert page.index("Tradução de Frederico Lourenço") < page.index("From Wikipedia")   # below the edition text
    assert "Find on Wikipedia" not in page


def test_link_page_searches_by_title_and_accepts_a_typed_id(site):
    c, conn, pt, _ = site
    work = load_book(conn, pt)["work_id"]
    page = c.get(f"/work/{work}/link?back=/book/{pt}").get_data(as_text=True)
    assert "epic poem attributed to Homer" in page and 'value="Odisseia"' in page and "checked" not in page
    r = c.post(f"/work/{work}/link", data={"typed_id": "https://www.wikidata.org/wiki/Q35160", "back": f"/book/{pt}"})
    assert r.headers["Location"].endswith(f"/book/{pt}")
    assert works.wikipedia(conn, work)["wikidata_id"] == ODYSSEY
    r = c.post(f"/work/{work}/link", data={"typed_id": "Q999"}, follow_redirects=True)
    assert "Could not link: no Wikidata entry Q999" in r.get_data(as_text=True)
