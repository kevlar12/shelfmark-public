"""Books linked to Wikidata (edition and work), and the closed "From Wikipedia" section."""

import re

import httpx
import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, works
from shelfmark.core.catalogue import BookInput, load_book, save_book
from shelfmark.web import create_app

ODYSSEY, LOURENCO = "Q35160", "Q140761857"
SEARCH = {"search": [
    {"id": LOURENCO, "label": "Odisseia", "description": "tradução de Frederico Lourenço, 2003"},
    {"id": ODYSSEY, "label": "Odyssey", "description": "epic poem attributed to Homer"},
    {"id": "Q1185092", "label": "The Odyssey", "description": "1997 television miniseries"},
]}
ENTITIES = {
    ODYSSEY: {"id": ODYSSEY, "labels": {"en": {"value": "Odyssey"}, "pt": {"value": "Odisseia"}},
              "claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q37484"}}}}]},
              "sitelinks": {"enwiki": {"title": "Odyssey"}, "ptwiki": {"title": "Odisseia"}}},
    # an edition: no Wikipedia article, points to its work with P629
    LOURENCO: {"id": LOURENCO, "labels": {"pt": {"value": "Odisseia"}},
               "claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q3331189"}}}}],
                          "P629": [{"mainsnak": {"datavalue": {"value": {"id": ODYSSEY}}}}]},
               "sitelinks": {}},
}
SUMMARIES = {
    "en": {"title": "Odyssey", "extract": "The Odyssey is one of two major epics attributed to Homer.",
           "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Odyssey"}}},
    "pt": {"title": "Odisseia", "extract": "A Odisseia é um dos dois principais poemas épicos atribuídos a Homero.",
           "content_urls": {"desktop": {"page": "https://pt.wikipedia.org/wiki/Odisseia"}}},
}


def fake_wiki(calls=None) -> httpx.Client:
    def handler(request: httpx.Request):
        if calls is not None:
            calls.append(request.url)
        if request.url.host == "www.wikidata.org":
            if request.url.params.get("action") == "wbsearchentities":
                return httpx.Response(200, json=SEARCH)
            qid = request.url.params.get("ids")
            return httpx.Response(200, json={"entities": {qid: ENTITIES.get(qid, {"missing": ""})}})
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
    bare = save_book(conn, paths, BookInput(title="Os transparentes", authors=["Ondjaki"], language="por"))
    en = save_book(conn, paths, BookInput(title="The Odyssey", authors=["Homer"], language="eng"))
    yield create_app(tmp_path, wiki_client=fake_wiki()).test_client(), conn, pt, en, bare
    conn.close()


def test_a_work_item_goes_on_the_work(site):
    _, conn, pt, _, _ = site
    assert works.link(conn, fake_wiki(), pt, "q35160") == "work"
    text = works.wikipedia(conn, pt)
    assert [l["level"] for l in text["links"]] == ["work"] and text["work_linked"]
    assert [a["lang"] for a in text["articles"]] == ["pt", "en"]          # edition's language first
    assert load_book(conn, pt)["synopsis"] is None                       # never copied into ShelfMark's fields


def test_an_edition_item_goes_on_the_edition_and_brings_its_work(site):
    _, conn, pt, _, _ = site
    assert works.link(conn, fake_wiki(), pt, LOURENCO) == "edition and work"
    text = works.wikipedia(conn, pt)
    assert [(l["level"], l["id"]) for l in text["links"]] == [("edition", LOURENCO), ("work", ODYSSEY)]
    assert text["links"][0]["articles"] == [] and len(text["articles"]) == 2      # the empty one is kept
    works.unlink(conn, pt, "work")
    assert [l["level"] for l in works.wikipedia(conn, pt)["links"]] == ["edition"]


def test_book_page_section_is_closed_and_warns(site):
    c, conn, pt, _, _ = site
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    assert "From Wikipedia" not in page and "Find on Wikipedia" in page
    works.link(conn, fake_wiki(), pt, LOURENCO)
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    section = re.search(r'<details class="wiki">.*?</details>', page, re.S).group(0)
    assert "may contain spoilers" in section and "A Odisseia é" in section
    assert page.index("Tradução de Frederico Lourenço") < page.index("From Wikipedia")
    assert f"Edition: <a" in section and "(no Wikipedia article in English or Portuguese yet)" in section
    assert "Find on Wikipedia" not in page                              # the work is linked


def test_linked_but_empty_still_shows_the_link(site):
    c, conn, pt, _, _ = site
    conn.execute("UPDATE work SET original_title = NULL")
    works.link(conn, fake_wiki(), pt, LOURENCO)
    works.unlink(conn, pt, "work")
    page = c.get(f"/book/{pt}").get_data(as_text=True)
    assert '<details class="wiki">' not in page and LOURENCO in page and "Find on Wikipedia" in page


def test_link_page_takes_several_ticks_and_typed_ids(site):
    c, conn, pt, en, _ = site
    page = c.get(f"/book/{pt}/wikipedia?back=/book/{pt}").get_data(as_text=True)
    assert "epic poem attributed to Homer" in page and 'type="checkbox" name="qid"' in page and "checked" not in page
    r = c.post(f"/book/{pt}/wikipedia", data={"qid": [LOURENCO, ODYSSEY], "back": f"/book/{pt}"})
    assert r.headers["Location"].endswith(f"/book/{pt}")
    assert len(works.wikipedia(conn, pt)["links"]) == 2
    c.post(f"/book/{en}/wikipedia", data={"typed_id": "https://www.wikidata.org/wiki/Q35160"})
    assert works.wikipedia(conn, en)["links"][0]["id"] == ODYSSEY
    r = c.post(f"/book/{en}/wikipedia", data={"typed_id": "Q999"}, follow_redirects=True)
    assert "Could not link Q999" in r.get_data(as_text=True)


def test_batch_page(site):
    c, conn, pt, en, _ = site
    page = c.get(f"/wikipedia?code={pt}&code={en}&back=/").get_data(as_text=True)
    assert f'name="pick:{pt}"' in page and f'name="pick:{en}"' in page and "checked" not in page
    c.post("/wikipedia", data={"code": [pt, en], f"pick:{pt}": LOURENCO, f"typed:{en}": "Q35160", "back": "/"})
    assert [l["id"] for l in works.wikipedia(conn, pt)["links"]] == [LOURENCO, ODYSSEY]
    assert [l["id"] for l in works.wikipedia(conn, en)["links"]] == [ODYSSEY]
    assert "Find on Wikipedia" in c.get("/").get_data(as_text=True)


def test_synopsis_written_on_the_book_page(site):
    c, conn, _, _, bare = site
    assert "Write a synopsis" in c.get(f"/book/{bare}").get_data(as_text=True)
    c.post(f"/book/{bare}/synopsis", data={"synopsis": "Uma cidade e um prédio em Luanda.", "back": f"/book/{bare}"})
    book = load_book(conn, bare)
    assert book["synopsis"] == "Uma cidade e um prédio em Luanda." and book["synopses"][0]["source"] == "manual"
    assert "Write a synopsis" not in c.get(f"/book/{bare}").get_data(as_text=True)   # has text now


def test_synopsis_prompt_only_when_the_book_has_no_text_of_its_own(site):
    c, conn, pt, en, bare = site
    assert "Write a synopsis" not in c.get(f"/book/{pt}").get_data(as_text=True)       # has About text
    assert "Write a synopsis" in c.get(f"/book/{en}").get_data(as_text=True)
    works.link(conn, fake_wiki(), bare, ODYSSEY)                                         # Wikipedia is extra
    assert "Write a synopsis" in c.get(f"/book/{bare}").get_data(as_text=True)
