"""ISBN lookups, with the web services replaced by sample responses."""

import json

import httpx
import pytest

from shelfmark.core import db
from shelfmark.core.lookup import lookup

ISBN = "9780356521633"

# Shapes follow each service's documented response format.
OPEN_LIBRARY_FOUND = {
    f"ISBN:{ISBN}": {
        "title": "Consider Phlebas",
        "authors": [{"url": "https://openlibrary.org/authors/OL1A", "name": "Iain M. Banks"}],
        "publishers": [{"name": "Orbit"}],
        "publish_date": "Jan 04, 2024",
    }
}
GOOGLE_FOUND = {
    "totalItems": 1,
    "items": [{"volumeInfo": {
        "title": "Consider Phlebas (Culture 1)",
        "authors": ["Iain M. Banks"],
        "publisher": "Orbit",
        "publishedDate": "2024-01-04",
        "pageCount": 512,
        "language": "en",
    }}],
}
NOT_FOUND = {"openlibrary": {}, "googlebooks": {"totalItems": 0}}


def service(request: httpx.Request) -> str:
    return "openlibrary" if "openlibrary" in request.url.host else "googlebooks"


def fake_client(responses: dict, calls: list | None = None) -> httpx.Client:
    """responses: service name -> JSON body, an int (HTTP status), or an exception."""
    def handler(request):
        name = service(request)
        if calls is not None:
            calls.append(name)
        answer = responses[name]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer)
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    db.migrate(c)
    yield c
    c.close()


def test_open_library_first_then_google_fills_gaps(conn):
    r = lookup(conn, ISBN, fake_client({"openlibrary": OPEN_LIBRARY_FOUND, "googlebooks": GOOGLE_FOUND}))
    assert r.values["title"] == "Consider Phlebas"          # Open Library wins where it has a value
    assert r.values["publication_year"] == 2024
    assert r.values["pages"] == 512                          # only Google had pages
    assert r.values["language"] == "eng"                     # 'en' mapped to ISO 639-3
    assert r.found_in == ["openlibrary", "googlebooks"]
    sources = dict(conn.execute("SELECT record_id, source FROM source_record").fetchall())
    assert sources[r.sources["title"]] == "openlibrary"
    assert sources[r.sources["pages"]] == "googlebooks"


def test_raw_responses_are_stored(conn):
    lookup(conn, ISBN, fake_client({"openlibrary": OPEN_LIBRARY_FOUND, "googlebooks": GOOGLE_FOUND}))
    raw = conn.execute("SELECT raw_json FROM source_record WHERE source = 'openlibrary'").fetchone()[0]
    assert json.loads(raw) == OPEN_LIBRARY_FOUND


def test_only_google_has_it(conn):
    r = lookup(conn, ISBN, fake_client({"openlibrary": {}, "googlebooks": GOOGLE_FOUND}))
    assert r.values["title"] == "Consider Phlebas (Culture 1)"
    assert r.found_in == ["googlebooks"]


def test_not_found_anywhere(conn):
    r = lookup(conn, ISBN, fake_client(NOT_FOUND))
    assert r.values == {} and r.found_in == [] and r.errors == []
    assert conn.execute("SELECT count(*) FROM source_record WHERE found = 0").fetchone()[0] == 2


def test_service_down_is_reported_not_raised(conn):
    r = lookup(conn, ISBN, fake_client({"openlibrary": httpx.ConnectError("down"), "googlebooks": 503}))
    assert r.values == {}
    assert r.errors == ["openlibrary: ConnectError", "googlebooks: HTTP 503"]


def test_second_lookup_uses_the_cache(conn):
    calls = []
    client = fake_client({"openlibrary": OPEN_LIBRARY_FOUND, "googlebooks": GOOGLE_FOUND}, calls)
    first = lookup(conn, ISBN, client)
    second = lookup(conn, ISBN, client)
    assert calls == ["openlibrary", "googlebooks"]           # no new requests the second time
    assert second.values == first.values


def test_refresh_asks_again(conn):
    calls = []
    client = fake_client({"openlibrary": OPEN_LIBRARY_FOUND, "googlebooks": GOOGLE_FOUND}, calls)
    lookup(conn, ISBN, client)
    lookup(conn, ISBN, client, refresh=True)
    assert calls == ["openlibrary", "googlebooks"] * 2


def test_google_api_key_is_used_but_not_stored(conn, monkeypatch):
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "secret123")
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={} if "openlibrary" in request.url.host else GOOGLE_FOUND)
    lookup(conn, ISBN, httpx.Client(transport=httpx.MockTransport(handler)))
    assert any("key=secret123" in u for u in seen)
    stored = [r[0] for r in conn.execute("SELECT request_url FROM source_record")]
    assert not any("secret123" in u for u in stored)
