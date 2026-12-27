"""The web form, end to end, with a fake lookup service."""

import html
import io
import re

import httpx
import pytest
import zxingcpp
from PIL import Image

from shelfmark.web import create_app

ISBN = "9780356521633"
OPEN_LIBRARY = {f"ISBN:{ISBN}": {"title": "Consider Phlebas", "authors": [{"name": "Iain Banks"}],
                                 "publishers": [{"name": "Little, Brown"}], "publish_date": "2023"}}


def photo(barcode: str | None = None) -> bytes:
    """A JPEG 'photo', optionally a close-up of a real barcode."""
    img = Image.new("L", (900, 600), 230)
    if barcode:
        view = memoryview(zxingcpp.create_barcode(barcode, zxingcpp.BarcodeFormat.EAN13)
                          .to_image(scale=4, add_quiet_zones=True))
        code = Image.frombytes("L", (view.shape[1], view.shape[0]), bytes(view))
        img.paste(code, (100, 100))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG")
    return out.getvalue()


def fake_lookup_client():
    def handler(request):
        if "openlibrary" in request.url.host:
            return httpx.Response(200, json=OPEN_LIBRARY)
        return httpx.Response(429)
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, lookup_client=fake_lookup_client())
    app.config["TESTING"] = True
    return app.test_client()


def files(**views):
    return {name: (io.BytesIO(data), f"{name}.jpg") for name, data in views.items()}


def hidden(page: str, name: str) -> str:
    return html.unescape(re.search(rf'name="{name}" value="([^"]*)"', page).group(1))


def start(client, isbn="", **extra):
    data = files(front=photo(), back=photo(), **extra)
    data["isbn"] = isbn
    return client.post("/add", data=data, content_type="multipart/form-data")


def test_empty_library(client):
    assert "No books yet" in client.get("/").get_data(as_text=True)


def test_front_and_back_are_required(client):
    r = client.post("/add", data=files(front=photo()), content_type="multipart/form-data")
    assert r.status_code == 400 and "photo of the back" in r.get_data(as_text=True)


def test_barcode_close_up_fills_the_form(client):
    page = start(client, barcode=photo(ISBN)).get_data(as_text=True)
    assert f"ISBN {ISBN} read from the barcode" in page
    assert 'value="Consider Phlebas"' in page
    assert "Lookup problem: Google Books is busy just now" in page
    assert "Pre-filled from Open Library. Please check." in page        # the name, not 'openlibrary'


def test_typed_isbn10_is_accepted(client):
    page = start(client, isbn="0-356-52163-X").get_data(as_text=True)    # ISBN-10 of the same book
    assert 'value="Consider Phlebas"' in page and f'value="{ISBN}"' in page


def test_invalid_typed_isbn_is_reported(client):
    page = start(client, isbn="0-356-52163-1").get_data(as_text=True)    # wrong check digit
    assert "is not a valid ISBN" in page


def save(client, page: str, **changes):
    form = {"token": hidden(page, "token"), "looked_up": hidden(page, "looked_up"),
            "isbn_method": hidden(page, "isbn_method"), "title": "Consider Phlebas",
            "authors": "Iain Banks", "isbn13": ISBN, "publisher": "Little, Brown",
            "publication_year": "2023", "status": "owned", "series_kind": "narrative"}
    form.update(changes)
    return client.post("/save", data=form)


def test_save_view_edit_delete(client):
    page = start(client, barcode=photo(ISBN)).get_data(as_text=True)
    r = save(client, page, authors="Iain M. Banks", location="Shelf A3", story_series="The Culture")
    assert r.status_code == 302 and r.headers["Location"].endswith("/book/B000001")

    book = client.get("/book/B000001").get_data(as_text=True)
    assert "Iain M. Banks" in book and "Shelf A3" in book and "Barcode close-up" in book
    assert client.get("/images/B000001/front.thumb.jpg").status_code == 200
    assert "Consider Phlebas" in client.get("/").get_data(as_text=True)

    edit = client.get("/book/B000001/edit").get_data(as_text=True)
    assert "Iain M. Banks" in edit
    r = client.post("/book/B000001/edit", data={"title": "Consider Phlebas", "authors": "Iain M. Banks",
                                                "location": "Shelf B2", "status": "owned"},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    assert "Shelf B2" in client.get("/book/B000001").get_data(as_text=True)

    r = client.post("/book/B000001/delete", follow_redirects=True)
    assert "Moved “Consider Phlebas” to the" in r.get_data(as_text=True)
    assert client.get("/book/B000001").status_code == 404


def test_changed_fields_count_as_typed(client, tmp_path):
    from shelfmark.core import db
    page = start(client, isbn=ISBN).get_data(as_text=True)
    save(client, page, publisher="Orbit")                    # title kept, publisher corrected
    conn = db.connect(tmp_path / "shelfmark.db")
    rules = dict(conn.execute("SELECT field, rule FROM field_provenance WHERE entity = 'edition'"))
    assert rules["title"] == "lookup" and rules["publisher"] == "manual"


def test_expired_photos_send_you_back(client):
    r = client.post("/save", data={"token": "abc123", "title": "T"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/add")


def test_gallery_inputs_are_accepted(client):
    data = {"front_file": (io.BytesIO(photo()), "front.jpg"),
            "back_file": (io.BytesIO(photo()), "back.jpg"), "isbn": ""}
    page = client.post("/add", data=data, content_type="multipart/form-data").get_data(as_text=True)
    assert "Check and complete" in page


def test_add_page_offers_camera_and_gallery(client):
    page = client.get("/add").get_data(as_text=True)
    assert 'name="front" accept="image/*" capture="environment"' in page
    assert 'name="front_file" accept="image/*"' in page


def test_existing_series_are_offered_in_the_right_box(client):
    page = start(client, isbn=ISBN).get_data(as_text=True)
    save(client, page, publisher_series="SF Masterworks", story_series="Book of the New Sun")
    page = start(client).get_data(as_text=True)
    assert 'data-suggest="story_series"' in page and 'data-suggest="publisher_series"' in page
    assert '"publisher_series": ["SF Masterworks"]' in page
    assert '"story_series": ["Book of the New Sun"]' in page


# ---------------------------------------------------------------- NLS: third source and title search

class FakeNls:
    """Stands in for shelfmark.core.nls in the web app."""
    def __init__(self, isbn_records=(), title_records=()):
        self.isbn_records, self.title_records, self.asked = list(isbn_records), list(title_records), []

    def by_isbn(self, isbn13):
        self.asked.append(("isbn", isbn13))
        return self.isbn_records

    def find_works(self, title, author=None):
        self.asked.append(("title", title, author))
        return self.title_records


def gardens():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from test_nls import DATA, records_from_yaz_text
    return records_from_yaz_text((DATA / "nls_gardens_of_the_moon.txt").read_text())


def test_nls_used_in_lookup_when_given(tmp_path):
    fake = FakeNls(isbn_records=[gardens()[1]])
    app = create_app(tmp_path, lookup_client=fake_lookup_client(), nls=fake)
    page = start(app.test_client(), isbn=ISBN).get_data(as_text=True)
    assert ("isbn", ISBN) in fake.asked
    assert 'value="1999"' in page and "Malazan Book of the Fallen" in page


def test_nls_off_in_tests_by_default(client):
    page = start(client, isbn=ISBN).get_data(as_text=True)
    assert "nls" not in page.lower().split("pre-filled from")[-1][:60]


def test_find_work_route(tmp_path):
    fake = FakeNls(title_records=gardens())
    app = create_app(tmp_path, lookup_client=fake_lookup_client(), nls=fake)
    c = app.test_client()
    data = c.get("/find-work?title=gardens of the moon&author=Erikson").get_json()
    assert fake.asked == [("title", "gardens of the moon", "Erikson")]
    assert [w["title"] for w in data["works"]] == ["Gardens of the Moon"]
    first = data["works"][0]
    assert first["authors"] == ["Steven Erikson"] and first["first_published_year"] == 1999
    assert "publisher" not in first and data["error"] is None
    assert c.get("/find-work?title=x").get_json()["error"] == "Type a title first."


def test_find_work_reports_problems(client):
    data = client.get("/find-work?title=gardens").get_json()
    assert data["works"] == [] and "switched off" in data["error"]


def test_form_has_find_work_button(client):
    page = start(client).get_data(as_text=True)
    assert 'id="findwork"' in page and "/find-work" in page
