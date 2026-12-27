"""People pages: Wikidata links, other names (Homer = Homero), and Wikipedia bios.

The Wikidata and Wikipedia answers here are shaped like the real APIs'
(wbsearchentities, wbgetentities, the REST page summary), trimmed to what is used.
"""

import httpx
import pytest

from shelfmark.config import get_paths
from shelfmark.core import catalogue, db, people, wikidata
from shelfmark.core.catalogue import BookInput, list_books, load_book, save_book
from shelfmark.core.lookup import match_existing
from shelfmark.web import create_app

HOMER = "Q6691"
SEARCH = {"search": [
    {"id": HOMER, "label": "Homer", "description": "ancient Greek epic poet", "match": {"text": "Homer"}},
    {"id": "Q79860", "label": "Homer", "description": "city in Alaska", "match": {"text": "Homer"}},
]}
ENTITY = {"entities": {HOMER: {
    "id": HOMER,
    "labels": {"en": {"language": "en", "value": "Homer"}, "pt": {"language": "pt", "value": "Homero"},
               "fr": {"language": "fr", "value": "Homère"}, "el": {"language": "el", "value": "Όμηρος"}},
    "aliases": {"en": [{"language": "en", "value": "Homeros"}], "it": [{"language": "it", "value": "Omero"}]},
    "descriptions": {"en": {"language": "en", "value": "ancient Greek epic poet"},
                     "pt": {"language": "pt", "value": "poeta épico da Grécia Antiga"}},
    "claims": {
        "P31": [{"mainsnak": {"datavalue": {"value": {"entity-type": "item", "id": "Q5"}}}}],
        "P569": [{"mainsnak": {"datavalue": {"value": {"time": "-0800-00-00T00:00:00Z", "precision": 7},
                                             "type": "time"}}}],
    },
    "sitelinks": {"enwiki": {"site": "enwiki", "title": "Homer"}, "ptwiki": {"site": "ptwiki", "title": "Homero"},
                  "frwiki": {"site": "frwiki", "title": "Homère"}},
}}}
SUMMARIES = {
    "en": {"title": "Homer", "extract": "Homer is the presumed author of the Iliad and the Odyssey.",
           "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Homer"}}},
    "pt": {"title": "Homero", "extract": "Homero foi um poeta épico da Grécia Antiga.",
           "content_urls": {"desktop": {"page": "https://pt.wikipedia.org/wiki/Homero"}}},
}


def fake_wiki(calls: list | None = None, fail: bool = False) -> httpx.Client:
    def handler(request: httpx.Request):
        if calls is not None:
            calls.append(str(request.url))
        if fail:
            return httpx.Response(503)
        if request.url.host == "www.wikidata.org":
            action = request.url.params.get("action")
            return httpx.Response(200, json=SEARCH if action == "wbsearchentities" else ENTITY)
        lang = request.url.host.split(".")[0]
        return httpx.Response(200, json=SUMMARIES[lang]) if lang in SUMMARIES else httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def pid(conn, name):
    return conn.execute("SELECT contributor_id FROM contributor WHERE name = ?", (name,)).fetchone()[0]


# ---------------------------------------------------------------- reading Wikidata

def test_year_labels():
    assert wikidata.year_label({"time": "+1922-11-16T00:00:00Z", "precision": 11}) == "1922"
    assert wikidata.year_label({"time": "-0800-00-00T00:00:00Z", "precision": 9}) == "800 BC"
    assert wikidata.year_label({"time": "-0800-00-00T00:00:00Z", "precision": 7}) == "8th century BC"
    assert wikidata.year_label({"time": "+1901-00-00T00:00:00Z", "precision": 7}) == "20th century"
    assert wikidata.year_label(None) is None


def test_entity_and_search():
    http = fake_wiki()
    assert [c["description"] for c in wikidata.search(http, "Homer")] == ["ancient Greek epic poet", "city in Alaska"]
    ent = wikidata.entity(http, HOMER)
    assert ent["human"] and ent["articles"] == {"en": "Homer", "pt": "Homero"}
    assert {"Homero", "Homère", "Όμηρος", "Omero", "Homeros"} <= set(ent["names"])
    assert set(wikidata.summaries(http, ent)) == {"en", "pt"}


def test_errors_become_wikierror():
    with pytest.raises(wikidata.WikiError):
        wikidata.search(fake_wiki(fail=True), "Homer")


# ---------------------------------------------------------------- linking, names, merging

def test_link_brings_names_and_bios(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    people.link(conn, fake_wiki(), pid(conn, "Homer"), HOMER)
    page = people.page(conn, pid(conn, "Homer"))
    assert page["wikidata_id"] == HOMER and page["born"] == "8th century BC"
    assert page["description"] == "ancient Greek epic poet"
    assert page["bios"]["pt"]["extract"].startswith("Homero foi")
    assert "Homero" in page["other_names"] and page["names_shown"] == ["Homero"]
    assert [b["title"] for b in page["books"]["author"]] == ["Odyssey"]


def test_other_names_file_new_books_under_the_same_person(env):
    """The Lourenço case: PORBASE says 'Homero', the catalogue has 'Homer'."""
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    people.link(conn, fake_wiki(), pid(conn, "Homer"), HOMER)
    code = save_book(conn, paths, BookInput(title="Odisseia", authors=["Homero"], translators=["Frederico Lourenço"]))
    assert load_book(conn, code)["authors"] == ["Homer"]
    assert conn.execute("SELECT count(*) FROM contributor WHERE name = 'Homero'").fetchone()[0] == 0
    assert match_existing(conn, {"authors": ["Homère"]})["authors"] == ["Homer"]
    assert sorted(b["title"] for b in list_books(conn, q="homero")) == ["Odisseia", "Odyssey"]


def test_merge_keeps_the_old_name(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Piranesi", authors=["Susanna Clarke"]))
    save_book(conn, paths, BookInput(title="The Wood at Midwinter", authors=["Susana Clarke"]))
    catalogue.rename_contributor(conn, pid(conn, "Susana Clarke"), "Susanna Clarke", None)
    later = save_book(conn, paths, BookInput(title="The Ladies of Grace Adieu", authors=["Susana Clarke"]))
    assert load_book(conn, later)["authors"] == ["Susanna Clarke"]


def test_linking_two_people_to_one_entry_merges_them(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    save_book(conn, paths, BookInput(title="Odisseia", authors=["Homero"]))
    http = fake_wiki()
    people.link(conn, http, pid(conn, "Homer"), HOMER)
    kept = people.link(conn, http, pid(conn, "Homero"), HOMER)
    assert kept == pid(conn, "Homer")
    assert [b["title"] for b in people.page(conn, kept)["books"]["author"]] == ["Odisseia", "Odyssey"]


def test_duplicates_are_offered_not_merged(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    save_book(conn, paths, BookInput(title="Ilíada", authors=["Homero"]))
    people.link(conn, fake_wiki(), pid(conn, "Homer"), HOMER)
    page = people.page(conn, pid(conn, "Homer"))
    assert [d["name"] for d in page["duplicates"]] == ["Homero"]
    assert conn.execute("SELECT count(*) FROM contributor WHERE name = 'Homero'").fetchone()[0] == 1


def test_unlink_keeps_merged_names(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    save_book(conn, paths, BookInput(title="Iliad", authors=["Homeros"]))
    catalogue.rename_contributor(conn, pid(conn, "Homeros"), "Homer", None)
    people.link(conn, fake_wiki(), pid(conn, "Homer"), HOMER)
    people.unlink(conn, pid(conn, "Homer"))
    page = people.page(conn, pid(conn, "Homer"))
    assert page["wikidata_id"] is None and page["other_names"] == ["Homeros"]


def test_translators_and_illustrators_have_pages(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odisseia", authors=["Homer"], translators=["Frederico Lourenço"]))
    page = people.page(conn, pid(conn, "Frederico Lourenço"))
    assert [b["title"] for b in page["books"]["translator"]] == ["Odisseia"] and "author" not in page["books"]


def test_suggest_lists_unlinked_people_authors_first(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="Odisseia", authors=["Homer"], translators=["Frederico Lourenço"]))
    rows = people.suggest(conn, fake_wiki())
    assert [r["name"] for r in rows] == ["Homer", "Frederico Lourenço"]
    assert rows[0]["candidates"][0]["id"] == HOMER
    assert people.unlinked_count(conn) == 2


# ---------------------------------------------------------------- pages

@pytest.fixture
def web(tmp_path):
    calls = []
    app = create_app(tmp_path, wiki_client=fake_wiki(calls))
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    yield app.test_client(), conn, calls
    conn.close()


def test_link_flow_and_person_page(web):
    c, conn, calls = web
    homer = pid(conn, "Homer")
    page = c.get(f"/people/{homer}").get_data(as_text=True)
    assert "Link to Wikidata" in page and "Odyssey" in page
    choose = c.get(f"/people/{homer}/link").get_data(as_text=True)
    assert "ancient Greek epic poet" in choose and "city in Alaska" in choose
    r = c.post(f"/people/{homer}/link", data={"qid": HOMER}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Linked to Wikidata." in page and "born 8th century BC" in page and "BC –" not in page
    assert 'data-lang="en"' in page and 'data-lang="pt"' in page          # EN | PT tabs
    assert "Homero foi um poeta" in page and "From <a" in page
    n = len(calls)
    c.get(f"/people/{homer}")
    assert len(calls) == n                                                # the page uses the cache


def test_book_page_names_lead_to_person_pages(web):
    c, conn, _ = web
    code = conn.execute("SELECT copy_code FROM copy").fetchone()[0]
    assert "/people/find?name=Homer" in c.get(f"/book/{code}").get_data(as_text=True)
    assert c.get("/people/find?name=Homer").headers["Location"].endswith(f"/people/{pid(conn, 'Homer')}")
    assert c.get("/people/find?name=Nobody").status_code == 404


def test_suggest_page_links_chosen(web):
    c, conn, _ = web
    homer = pid(conn, "Homer")
    assert "ancient Greek epic poet" in c.get("/people/suggest").get_data(as_text=True)
    c.post("/people/suggest", data={f"qid_{homer}": HOMER})
    assert people.page(conn, homer)["wikidata_id"] == HOMER


def test_wikidata_down_is_reported(tmp_path):
    app = create_app(tmp_path, wiki_client=fake_wiki(fail=True))
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    page = app.test_client().get(f"/people/{pid(conn, 'Homer')}/link").get_data(as_text=True)
    assert "Could not search Wikidata" in page


def test_off_in_tests_without_a_client(tmp_path):
    from test_web import fake_lookup_client
    app = create_app(tmp_path, lookup_client=fake_lookup_client())
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    assert "Link to Wikidata" not in app.test_client().get(f"/people/{pid(conn, 'Homer')}").get_data(as_text=True)


def test_no_contact_no_requests(monkeypatch):
    monkeypatch.delenv("SHELFMARK_CONTACT", raising=False)
    with pytest.raises(wikidata.WikiError, match="need an email address"):
        wikidata.client()
    monkeypatch.setenv("SHELFMARK_CONTACT", "me@example.com")
    ua = wikidata.client().headers["User-Agent"]
    assert "me@example.com" in ua and "httpx/" in ua


def test_403_explains(monkeypatch):
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text="Please respect our robot policy")))
    with pytest.raises(wikidata.WikiError, match="Check the email address"):
        wikidata.search(http, "Homer")


def test_pages_say_what_to_set(tmp_path, monkeypatch):
    monkeypatch.delenv("SHELFMARK_CONTACT", raising=False)
    app = create_app(tmp_path)                                   # the real client, not set up
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Odyssey", authors=["Homer"]))
    code = conn.execute("SELECT copy_code FROM copy").fetchone()[0]
    for url in (f"/people/{pid(conn, 'Homer')}/link", "/people/suggest",
                f"/book/{code}/wikipedia", f"/wikipedia?code={code}"):
        page = app.test_client().get(url, follow_redirects=True).get_data(as_text=True)
        assert "run scripts/install.sh again" in page and "Your books are not touched" in page, url
        assert "not available here" not in page, url             # one message, not two


def test_link_page_does_not_preselect(web):
    c, conn, _ = web
    page = c.get(f"/people/{pid(conn, 'Homer')}/link").get_data(as_text=True)
    assert 'name="qid"' in page and "checked" not in page and 'name="typed_id"' in page
    r = c.post(f"/people/{pid(conn, 'Homer')}/link", data={}, follow_redirects=True)
    assert "Pick an entry, or enter its Wikidata ID." in r.get_data(as_text=True)


def test_parse_typed_ids():
    assert wikidata.parse_id("Q6691") == "Q6691" and wikidata.parse_id(" q6691 ") == "Q6691"
    assert wikidata.parse_id("https://www.wikidata.org/wiki/Q6691") == "Q6691"
    assert wikidata.parse_id("https://m.wikidata.org/wiki/Special:EntityPage/Q6691#P31") == "Q6691"
    assert wikidata.parse_id("Homer") is None and wikidata.parse_id("") is None


def test_link_by_typed_id(web):
    c, conn, _ = web
    homer = pid(conn, "Homer")
    r = c.post(f"/people/{homer}/link", data={"typed_id": "https://www.wikidata.org/wiki/Q6691"},
               follow_redirects=True)
    assert "Linked to Wikidata." in r.get_data(as_text=True)
    assert people.page(conn, homer)["wikidata_id"] == HOMER
    r = c.post(f"/people/{homer}/link", data={"typed_id": "the poet"}, follow_redirects=True)
    assert "has no Wikidata ID in it" in r.get_data(as_text=True)


def test_typed_id_wins_over_the_choice_in_suggest(web):
    c, conn, _ = web
    homer = pid(conn, "Homer")
    page = c.get("/people/suggest").get_data(as_text=True)
    assert f'name="typed_{homer}"' in page
    c.post("/people/suggest", data={f"qid_{homer}": "skip", f"typed_{homer}": "q6691"})
    assert people.page(conn, homer)["wikidata_id"] == HOMER


def test_typed_id_shown_when_nothing_found(tmp_path):
    real = fake_wiki()
    def nothing(request):
        if request.url.params.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": []})
        return real.get(str(request.url))
    app = create_app(tmp_path, wiki_client=httpx.Client(transport=httpx.MockTransport(nothing)))
    paths = get_paths(tmp_path)
    conn = db.connect(paths.db)
    save_book(conn, paths, BookInput(title="Small press book", authors=["Unknown Writer"]))
    page = app.test_client().get(f"/people/{pid(conn, 'Unknown Writer')}/link").get_data(as_text=True)
    assert "Nothing found" in page and 'name="typed_id"' in page
