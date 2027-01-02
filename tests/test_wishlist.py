"""The wishlist: which edition, where to get it, what visitors see, and moving a book into the library."""

import io

import pytest
from test_web import ISBN, client, fake_lookup_client, files, photo, save  # noqa: F401  (client is a fixture)

from shelfmark.config import get_paths
from shelfmark.core import db, login, wishlist
from shelfmark.core.catalogue import BookInput, SetInput, save_book, save_set
from shelfmark.core.wishlist import OfferInput, WishInput, clean_url, load_wish, save_offer, save_wish, shop_name
from shelfmark.web import create_app

LINK = "https://www.waterstones.com/book/x/9780356521633"
SECRETS = ("Voltaire", "Glasgow", "Jota", "2030-01-02", "77.77", "secret-wish-note", "secret-offer-note",
           "secret-link-note", "High", "Ordered", "33.33")


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


@pytest.fixture
def full(env):
    """A wish with everything filled in: a link, and a held copy in a shop."""
    conn, paths = env
    code = save_wish(conn, paths, WishInput(
        title="Consider Phlebas", authors=["Iain M. Banks"], exact=True, isbn13=ISBN, publisher="Orbit",
        publication_year=1988, publisher_series="Culture", publisher_number="1", recognise="Yellow spine",
        status="ordered", priority="high", max_price=77.77, notes="secret-wish-note"), photo())
    save_offer(conn, paths, code, OfferInput(url=LINK, price=9.99, seen_on="2026-12-01", note="secret-link-note"))
    save_offer(conn, paths, code, OfferInput(
        shop="Voltaire", address="Glasgow", price=33.33, condition="good", on_hold=True, hold_until="2030-01-02",
        hold_name="Jota", note="secret-offer-note"), photo())
    return conn, paths, code


def start(client, **data):
    """The photos page, with form fields such as wish=… and offer=…"""
    return client.post("/add", data={**files(front=photo(), back=photo()), **data}, content_type="multipart/form-data")


def get(client, url):
    return client.get(url).get_data(as_text=True)


# ---------------------------------------------------------------- core

@pytest.mark.parametrize("bad", ["javascript:alert(1)", "data:text/html,x", "ftp://a.b/c", "nonsense", "https://",
                                 "https://a b.com", "file:///etc/passwd", "https://[x"])
def test_links_that_are_refused(bad):
    with pytest.raises(ValueError, match="not a web address"):
        clean_url(bad)


def test_links_and_shop_names():
    assert clean_url(" amazon.co.uk/dp/1 ") == "https://amazon.co.uk/dp/1" and clean_url("") is None
    names = {LINK: "Waterstones", "https://www.amazon.co.uk/dp/1": "Amazon.co.uk", "https://amazon.es/x": "Amazon.es",
             "https://www.fnac.pt/x": "Fnac", "https://smile.amazon.com/x": "Amazon.com", "https://shop.example.org/x": "shop.example.org"}
    assert {u: shop_name(u) for u in names} == names


def test_order_holds_then_priority_then_title(env):
    conn, paths = env
    make = lambda title, **k: save_wish(conn, paths, WishInput(title=title, **k))
    make("The Beta")
    make("Alpha", priority="someday")
    make("Zed", priority="high")
    late, soon, open_ended = make("Late"), make("Soon"), make("Open")
    for code, until in ((late, "2030-02-01"), (soon, "2030-01-01"), (open_ended, None)):
        save_offer(conn, paths, code, OfferInput(shop="Shop", on_hold=True, hold_until=until))
    titles = lambda **k: [w["title"] for w in wishlist.list_wishes(conn, **k)]
    assert titles() == ["Soon", "Late", "Open", "Zed", "The Beta", "Alpha"]
    assert titles(visitor=True) == ["Alpha", "The Beta", "Late", "Open", "Soon", "Zed"]
    assert titles(q="beta") == ["The Beta"] and titles(shop_id=1) == ["Soon", "Late", "Open"]


def test_past_holds_are_marked(env):
    conn, paths = env
    code = save_wish(conn, paths, WishInput(title="T"))
    save_offer(conn, paths, code, OfferInput(shop="S", on_hold=True, hold_until="2020-01-01"))
    assert load_wish(conn, code)["hold"]["hold_over"] is True
    save_offer(conn, paths, code, OfferInput(shop="S", hold_until="2020-01-01", hold_name="J"), offer_id=1)
    assert load_wish(conn, code)["hold"] is None and load_wish(conn, code)["offers"][0]["hold_name"] is None


def test_shops_are_shared_and_kept(env):
    conn, paths = env
    a, b = (save_wish(conn, paths, WishInput(title=t)) for t in "AB")
    save_offer(conn, paths, a, OfferInput(shop="Voltaire & Rousseau"))
    save_offer(conn, paths, b, OfferInput(shop=" voltaire &  rousseau ", address="Otago Lane"))
    save_offer(conn, paths, b, OfferInput(shop="Voltaire & Rousseau", address="Elsewhere"))
    [shop] = wishlist.list_shops(conn)
    assert (shop["name"], shop["address"], shop["wishes"]) == ("Voltaire & Rousseau", "Otago Lane", 2)
    with pytest.raises(ValueError, match="still has books"):
        wishlist.delete_shop(conn, shop["shop_id"])
    for code in (a, b):
        wishlist.delete_wish(conn, paths, code)
    assert len(wishlist.list_shops(conn)) == 1
    wishlist.delete_shop(conn, shop["shop_id"])
    assert wishlist.list_shops(conn) == []


def test_photos_are_replaced_and_removed(full):
    conn, paths, code = full
    folder = paths.images / code
    assert len(list(folder.iterdir())) == 4                      # cover and copy, each with a thumbnail
    old = load_wish(conn, code)["photo"]
    save_wish(conn, paths, WishInput(title="T"), photo("9780306406157"), code)
    assert load_wish(conn, code)["photo"] != old and len(list(folder.iterdir())) == 4
    save_wish(conn, paths, WishInput(title="T2"), None, code)     # no new cover: the old one stays
    assert load_wish(conn, code)["photo"]
    held = load_wish(conn, code)["hold"]["offer_id"]
    wishlist.delete_offer(conn, paths, code, held)
    assert len(list(folder.iterdir())) == 2
    wishlist.delete_wish(conn, paths, code)
    assert not folder.exists() and conn.execute("SELECT count(*) FROM offer").fetchone()[0] == 0
    assert save_wish(conn, paths, WishInput(title="Next")) == "W0002"       # codes are not used again


def test_a_bad_photo_changes_nothing(env):
    conn, paths = env
    with pytest.raises(ValueError, match="can't be read"):
        save_wish(conn, paths, WishInput(title="T"), b"not a photo")
    assert wishlist.list_wishes(conn) == []


# ---------------------------------------------------------------- visitors

def test_visitors_see_only_the_public_part(full, tmp_path):
    conn, paths, code = full
    login.set_password(paths, "a long password")
    app = create_app(tmp_path, lookup_client=fake_lookup_client())
    visitor, me = app.test_client(), app.test_client()
    me.post("/login", data={"password": "a long password"})
    wish = load_wish(conn, code)
    pages = get(visitor, "/wishlist") + get(visitor, f"/wishlist/{code}") + get(visitor, "/wishlist?shop=2") \
        + get(visitor, "/wishlist?q=voltaire")
    for shown in ("Consider Phlebas", "Iain M. Banks", "Yellow spine", "Orbit", LINK, "£9.99", "Culture #1"):
        assert shown in pages, shown
    for secret in SECRETS + (wish["hold"]["photo"], "For me", "hints"):
        assert secret not in pages, secret
    assert 'method="post"' not in pages and "/add" not in pages and "Got it" not in pages
    mine = get(me, "/wishlist") + get(me, f"/wishlist/{code}")
    for secret in SECRETS:
        assert secret in mine, secret

    thumb = lambda p: p[:-4] + ".thumb.jpg"
    for path in (wish["photo"], thumb(wish["photo"])):
        assert visitor.get(f"/images/{path}").status_code == 200
    for path in (wish["hold"]["photo"], thumb(wish["hold"]["photo"])):
        for url in (f"/images/{path}", f"/images/./{path}", f"/images/B1/../{path}", f"/images/B1/%2e%2e/{path}"):
            assert visitor.get(url).status_code == 404, url
        assert me.get(f"/images/{path}").status_code == 200
    for url in ("/shops", "/shops/1/edit", "/wishlist/add", f"/wishlist/{code}/edit", f"/wishlist/{code}/offer/1"):
        assert visitor.get(url).status_code == 302, url
    assert visitor.post(f"/wishlist/{code}/delete").status_code == 401


def test_every_field_is_public_or_known_to_be_private(full):
    """A new field has to be put on one side or the other here."""
    conn, _, code = full
    wish = load_wish(conn, code)
    assert set(wish) - set(wishlist.PUBLIC_WISH) == {
        "wish_id", "photo_sha256", "status", "priority", "max_price", "currency", "notes", "created_at",
        "updated_at", "offers", "hold"}
    assert set(wish["offers"][0]) - set(wishlist.PUBLIC_OFFER) == {
        "offer_id", "wish_id", "shop_id", "condition", "photo", "photo_sha256", "on_hold", "hold_until",
        "hold_name", "note", "address", "hold_over"}


# ---------------------------------------------------------------- in the browser

def test_adding_by_isbn_and_links(client):  # noqa: F811
    assert "The wishlist is empty" in get(client, "/wishlist")
    page = client.post("/wishlist/add", data={"find": "1", "find_isbn": ISBN}).get_data(as_text=True)
    assert 'value="Consider Phlebas"' in page and "Filled in from Open Library" in page and 'value="2023"' in page
    assert f'value="{ISBN}"' in page and 'name="barcode"' not in page and 'class="pastebox"' in page
    assert client.post("/wishlist/add", data={"find": "1", "find_isbn": "123"}).status_code == 400
    assert client.post("/wishlist/add", data={"find": "1"}).status_code == 400

    r = client.post("/wishlist/add", data={"title": "<b>Phlebas</b>", "authors": "A\nB", "exact": "1", "isbn13": ISBN,
                                           "max_price": "£12,50", "cover_file": (io.BytesIO(photo()), "c.jpg")})
    assert r.headers["Location"] == "/wishlist/W0001"
    page = get(client, "/wishlist/W0001")
    assert "&lt;b&gt;Phlebas" in page and "A, B" in page and "£12.50" in page and "This edition only" in page
    again = client.post("/wishlist/add", data={"find": "1", "find_isbn": ISBN}).get_data(as_text=True)
    assert "already on your wishlist" in again

    page = client.post("/wishlist/W0001/offer", data={"online": "1", "url": LINK, "price": "abc", "seen_on": "x"},
                       follow_redirects=True).get_data(as_text=True)
    assert f'href="{LINK}" rel="noopener noreferrer"' in page and "<strong>Waterstones</strong>" in page
    assert "is not a price" in page and "is not a date" in page.replace("&#39;", "'")
    for url in ("javascript:alert(1)", ""):
        r = client.post("/wishlist/W0001/offer", data={"online": "1", "url": url, "note": "keep me"})
        assert r.status_code == 400 and "keep me" in r.get_data(as_text=True)
    assert client.post("/wishlist/W0001/offer", data={"online": "0"}).status_code == 400


def test_pictures_from_shops(client):  # noqa: F811
    """Shops use WebP and AVIF, and pasted pictures are PNG, sometimes with a transparent background."""
    from PIL import Image
    for n, (kind, mode) in enumerate((("WEBP", "RGB"), ("AVIF", "RGB"), ("PNG", "RGBA"), ("PNG", "P")), 1):
        out = io.BytesIO()
        Image.new(mode, (300, 450)).save(out, kind)
        out.seek(0)
        client.post("/wishlist/add", data={"title": "T", "cover_file": (out, "image")})
        assert "/images/W000%d/cover-" % n in get(client, f"/wishlist/W000{n}"), kind
    r = client.post("/wishlist/add", data={"title": "Kept", "cover_file": (io.BytesIO(b"<svg/>"), "x.svg")})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "picture can" in page and 'value="Kept"' in page
    client.post("/wishlist/W0001/offer", data={"online": "0", "shop": "S"})
    r = client.post("/wishlist/W0001/offer", data={"online": "0", "shop": "S", "copy_file": (io.BytesIO(b"x"), "x")})
    assert r.status_code == 400


def test_editing_wishes_offers_and_shops(client):  # noqa: F811
    client.post("/wishlist/add", data={"title": "Ubik", "exact": "0"})
    client.post("/wishlist/W0001/offer", data={"online": "0", "shop": "Voltaire", "address": "Glasgow", "on_hold": "on",
                                               "hold_until": "2030-01-02", "copy": (io.BytesIO(photo()), "c.jpg")})
    assert "On hold until 2030-01-02" in get(client, "/wishlist") and "Any edition" in get(client, "/wishlist")
    assert 'value="2030-01-02"' in get(client, "/wishlist/W0001/offer/1")
    client.post("/wishlist/W0001/offer/1", data={"online": "0", "shop": "Voltaire", "price": "4"})
    page = get(client, "/wishlist/W0001")
    assert "£4.00" in page and "On hold" not in page and "/images/W0001/offer-" in page       # the photo stays
    assert 'value="Ubik"' in get(client, "/wishlist/W0001/edit")
    client.post("/wishlist/W0001/edit", data={"title": "Ubik 2", "status": "ordered"})
    assert "Ubik 2" in get(client, "/wishlist") and "Ordered" in get(client, "/wishlist")
    assert client.post("/wishlist/W0001/edit", data={"title": " "}).status_code == 400

    assert "1 on the wishlist<" in get(client, "/shops")
    assert client.post("/shops/1/edit", data={"name": ""}).status_code == 400
    client.post("/shops/1/edit", data={"name": "V&R", "notes": "Closed Mondays"})
    assert "V&amp;R" in get(client, "/wishlist?shop=1") and "Closed Mondays" in get(client, "/wishlist?shop=1")
    assert "still has books" in client.post("/shops/1/delete", follow_redirects=True).get_data(as_text=True)
    client.post("/wishlist/W0001/offer/1/delete")
    client.post("/shops/1/delete")
    assert "Shops <span class=\"muted\">(0)" in get(client, "/shops")
    client.post("/wishlist/W0001/delete")
    for url in ("/wishlist/W0001", "/wishlist/W0001/edit", "/wishlist/W0001/offer/1", "/shops/1/edit"):
        assert client.get(url).status_code == 404, url
    assert client.post("/wishlist/W0001/offer/1/delete").status_code == 404


def test_got_it(full, tmp_path):
    conn, paths, code = full
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    held = load_wish(conn, code)["hold"]["offer_id"]
    page = get(client, f"/add?wish={code}&offer={held}")
    assert "From your wishlist" in page and "from Voltaire" in page and "This is a box set" not in page
    page = start(client, wish=code, offer=str(held)).get_data(as_text=True)
    assert "taken from your wishlist" in page and f'name="wish" value="{code}"' in page
    for value in ("Orbit", "1988", "Voltaire", "33.33", "Culture", ISBN):       # mine, not the lookup's
        assert f'value="{value}"' in page, value
    assert "secret-wish-note (Not kept" in page
    assert load_wish(conn, code)                                  # still there until the book is saved
    r = save(client, page, title="", wish=code)
    assert r.status_code == 400 and f'name="wish" value="{code}"' in r.get_data(as_text=True)
    r = save(client, page, publisher="Orbit", publication_year="1988", wish=code)
    assert "taken off the wishlist" in get(client, r.headers["Location"])
    assert load_wish(conn, code) is None and not (paths.images / code).exists()
    rules = dict(conn.execute("SELECT field, rule FROM field_provenance WHERE entity = 'edition'"))
    assert rules["publisher"] == "manual" and rules["publication_year"] == "manual"


def test_got_another_isbn(full, tmp_path):
    conn, paths, code = full
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    page = start(client, isbn="9780306406157", wish=code).get_data(as_text=True)
    assert "This is not the ISBN on your wishlist" in page
    assert 'value="Consider Phlebas"' in page and 'value="Orbit"' not in page and 'value="1988"' not in page


def test_got_it_when_the_isbn_is_in_the_library(full, tmp_path):
    """Both features together: the wished-for edition shares its ISBN with one I have."""
    conn, paths, code = full
    save_book(conn, paths, BookInput(title="Consider Phlebas", isbn13=ISBN, publisher="Macmillan"))
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    page = start(client, wish=code).get_data(as_text=True)
    assert "Is this the same edition?" in page
    assert save(client, page, wish=code).status_code == 400 and load_wish(conn, code)
    assert save(client, page, wish=code, same_edition="new").status_code == 302 and load_wish(conn, code) is None
    assert [r[0] for r in conn.execute("SELECT publisher FROM edition ORDER BY edition_id")] == ["Macmillan", "Little, Brown"]


def test_the_library_does_not_count_wishes(full, tmp_path):
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    assert "No books yet" in get(client, "/") and "Banks" not in get(client, "/authors")
    assert "Consider" not in get(client, "/export/download")


# ---------------------------------------------------------------- box sets

SET_ISBN = "9780306406157"


@pytest.fixture
def boxed(env):
    conn, paths = env
    code = save_wish(conn, paths, WishInput(
        title="Culture Box", authors=["Iain M. Banks"], exact=True, isbn13=SET_ISBN, publisher="Orbit",
        publication_year=2012, is_set=True, contents=["Consider Phlebas", "The Player of Games"]), photo())
    save_offer(conn, paths, code, OfferInput(url=LINK, price=45))
    return conn, paths, code


def start_set(client, code, **data):
    return client.post("/add", data={"front": (io.BytesIO(photo()), "case.jpg"), "wish": code, **data},
                       content_type="multipart/form-data")


def test_a_box_set_on_the_wishlist(boxed, tmp_path):
    conn, paths, code = boxed
    login.set_password(paths, "a long password")
    visitor = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()
    page = get(visitor, "/wishlist")
    assert "Box set · 2 books" in page and "Culture Box" in page
    page = get(visitor, f"/wishlist/{code}")
    assert "Books in it" in page and "<li>The Player of Games</li>" in page and "Got it" not in page
    assert [w["wish_code"] for w in wishlist.list_wishes(conn, "player games")] == [code]
    assert [w["wish_code"] for w in wishlist.list_wishes(conn, "box set")] == [code]


def test_the_form_for_a_box_set(env, tmp_path):
    conn, paths = env
    save_set(conn, paths, SetInput(title="Mine", isbn13=SET_ISBN))
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    ticked = 'id="is_set" value="1" checked'
    assert ticked not in get(client, "/wishlist/add")
    page = client.post("/wishlist/add", data={"find": "1", "find_isbn": SET_ISBN, "is_set": "1"}).get_data(as_text=True)
    assert ticked in page and "already have a box set with this ISBN: Mine (S0001)" in page
    r = client.post("/wishlist/add", data={"title": "New box", "is_set": "1", "contents": "One\n\n Two "})
    wish = load_wish(conn, "W0001")
    assert r.status_code == 302 and wish["is_set"] is True and wish["contents"] == ["One", "Two"]
    page = get(client, "/wishlist/W0001/edit")
    assert ticked in page and "One\nTwo</textarea>" in page
    client.post("/wishlist/W0001/edit", data={"title": "New box"})
    assert load_wish(conn, "W0001")["is_set"] is False


def test_got_a_box_set(boxed, tmp_path):
    conn, paths, code = boxed
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    page = get(client, f"/add?wish={code}&offer=1")
    assert "Add a box set" in page and "only the front is needed" in page and "Back *" not in " ".join(page.split())
    assert client.post("/add", data={"wish": code}, content_type="multipart/form-data").status_code == 400
    page = start_set(client, code, offer="1").get_data(as_text=True)
    assert "Check and complete the box set" in page and f'name="wish" value="{code}"' in page
    for value in ("Culture Box", "Orbit", "2012", SET_ISBN):
        assert f'value="{value}"' in page, value
    assert "Bought from Waterstones for 45.00 GBP on " in page and "- The Player of Games" in page
    assert load_wish(conn, code)                                  # still there until the set is saved
    token = page.split('name="token" value="')[1].split('"')[0]
    r = client.post("/set/save", data={"token": token, "title": "", "wish": code})
    assert r.status_code == 400 and f'name="wish" value="{code}"' in r.get_data(as_text=True)
    r = client.post("/set/save", data={"token": token, "title": "Culture Box", "wish": code})
    assert r.headers["Location"].endswith("/set/S0001") and "taken off the wishlist" in get(client, "/set/S0001")
    assert load_wish(conn, code) is None and not (paths.images / code).exists()


def test_got_a_box_set_with_another_isbn(boxed, tmp_path):
    conn, paths, code = boxed
    client = create_app(tmp_path, lookup_client=fake_lookup_client()).test_client()  # noqa: F811
    page = start_set(client, code, isbn=ISBN).get_data(as_text=True)
    assert "This is not the ISBN on your wishlist" in page and 'value="2012"' not in page


def test_an_older_wishlist_is_all_books(tmp_path, monkeypatch):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    every = db.available_migrations()
    conn = db.connect(paths.db)
    monkeypatch.setattr(db, "available_migrations", lambda: every[:15])
    db.migrate(conn)
    conn.execute("INSERT INTO wish (wish_code, title) VALUES ('W0001', 'Old')")
    conn.commit()
    monkeypatch.setattr(db, "available_migrations", lambda: every)
    assert db.migrate(conn) == ["0016_trash_sets.sql", "0017_wish_sets.sql"]
    wish = load_wish(conn, "W0001")
    assert (wish["title"], wish["is_set"], wish["contents"]) == ("Old", False, [])
