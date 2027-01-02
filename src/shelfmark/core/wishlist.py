"""The wishlist: books and box sets I want, which edition, and where to get them.

A wish is not a book in the catalogue. It has its own tables, and becomes a book or a box set
only through the add form ("Got it"), which `book_values` or `set_values` pre-fills.
Visitors see the book, its edition and its online links; `public` is what keeps the rest
(holds, shops, prices I would pay, notes) from them.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass, field, fields
from datetime import date
from urllib.parse import urlsplit

from shelfmark.config import Paths
from shelfmark.core import photos as photo_tools
from shelfmark.core.db import fold

PEOPLE = ("authors", "translators", "illustrators")
LISTS = PEOPLE + ("contents",)             # kept one per line
PRIORITIES = ("high", "normal", "someday")
STATUSES = ("wanted", "ordered")

# What a visitor may see. Anything not named here is private, also when a field is added later.
PUBLIC_WISH = ("wish_code", "title", "subtitle", "authors", "translators", "illustrators", "language",
               "story_series", "story_number", "exact", "isbn13", "publisher", "publication_year", "format",
               "edition_statement", "printing", "publisher_series", "publisher_number", "recognise", "photo",
               "is_set", "contents")
PUBLIC_OFFER = ("shop", "url", "price", "currency", "seen_on")

# Shops known by their web address. Others are named after it.
KNOWN_SHOPS = {"waterstones": "Waterstones", "fnac": "Fnac", "wook": "Wook", "bertrand": "Bertrand",
               "blackwells": "Blackwell's", "abebooks": "AbeBooks", "worldofbooks": "World of Books",
               "ebay": "eBay", "foyles": "Foyles", "bookshop": "Bookshop.org"}


@dataclass
class WishInput:
    """What the wishlist form holds. Only the title is required."""
    title: str
    subtitle: str | None = None
    authors: list[str] = field(default_factory=list)
    translators: list[str] = field(default_factory=list)
    illustrators: list[str] = field(default_factory=list)
    language: str | None = None
    story_series: str | None = None
    story_number: str | None = None
    exact: bool = False
    isbn13: str | None = None
    publisher: str | None = None
    publication_year: int | None = None
    format: str | None = None
    edition_statement: str | None = None
    printing: str | None = None
    publisher_series: str | None = None
    publisher_number: str | None = None
    recognise: str | None = None
    status: str = "wanted"
    priority: str = "normal"
    max_price: float | None = None
    currency: str = "GBP"
    notes: str | None = None
    is_set: bool = False
    contents: list[str] = field(default_factory=list)     # of a box set: the titles in it


@dataclass
class OfferInput:
    """Somewhere to get it: a product page (with a url), or a copy in a shop (without)."""
    shop: str | None = None              # may be left out for a link: named after the website
    address: str | None = None           # fills in the shop's address if it has none yet
    url: str | None = None
    price: float | None = None
    currency: str = "GBP"
    seen_on: str | None = None
    condition: str | None = None
    on_hold: bool = False
    hold_until: str | None = None
    hold_name: str | None = None
    note: str | None = None


WISH_FIELDS = tuple(f.name for f in fields(WishInput))
OFFER_FIELDS = tuple(f.name for f in fields(OfferInput) if f.name not in ("shop", "address"))


def shop_name(url: str) -> str:
    """'https://www.waterstones.com/book/…' -> 'Waterstones'; Amazon keeps its country."""
    host = re.sub(r"^www\d?\.", "", (urlsplit(url).hostname or "").lower())
    names = host.split(".")
    if "amazon" in names:
        return "Amazon." + host.split("amazon.", 1)[1]
    return next((KNOWN_SHOPS[n] for n in names if n in KNOWN_SHOPS), host)


def clean_url(text: str | None) -> str | None:
    """A web address that is safe to show as a link. ValueError if it is not one."""
    text = (text or "").strip()
    if not text:
        return None
    if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", text):
        text = "https://" + text
    try:
        parts = urlsplit(text)
        good = parts.scheme.lower() in ("http", "https") and "." in (parts.hostname or "") and not re.search(r"\s", text)
    except ValueError:
        good = False
    if not good:
        raise ValueError(f"'{text}' is not a web address. Copy it from the browser's address bar.")
    return parts._replace(scheme=parts.scheme.lower()).geturl()


# ---------------------------------------------------------------- photos

def _store(paths: Paths, code: str, stem: str, data: bytes) -> tuple[str, str]:
    """Save a photo and its thumbnail. The name carries part of the photo's fingerprint, so a
    replaced photo is never confused with the old one. Returns (path, sha256)."""
    try:
        photo = photo_tools.prepare(data)
    except Exception:                    # Pillow raises many kinds, depending on the file
        raise ValueError("That picture can't be read. Try another one, or a screenshot of it.") from None
    folder = paths.images / code
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{stem}-{photo.sha256[:12]}"
    (folder / f"{name}.jpg").write_bytes(photo.jpeg)
    (folder / f"{name}.thumb.jpg").write_bytes(photo.thumb)
    return f"{code}/{name}.jpg", photo.sha256


def _remove(paths: Paths, photo: str | None) -> None:
    if photo:
        (paths.images / photo).unlink(missing_ok=True)
        (paths.images / photo).with_suffix(".thumb.jpg").unlink(missing_ok=True)


def is_public_photo(conn: sqlite3.Connection, name: str) -> bool:
    """Whether a visitor may see this photo of a wish: covers, but not copies seen in shops."""
    name = re.sub(r"\.thumb\.jpg$", ".jpg", name)
    return conn.execute("SELECT 1 FROM wish WHERE photo = ?", (name,)).fetchone() is not None


# ---------------------------------------------------------------- wishes

def _values(wish: WishInput) -> list:
    return ["\n".join(v) or None if isinstance(v, list) else int(v) if isinstance(v, bool) else v
            for v in (getattr(wish, n) for n in WISH_FIELDS)]


def _row(conn, code: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM wish WHERE wish_code = ?", (code,)).fetchone()
    if row is None:
        raise KeyError(code)
    return row


def save_wish(conn: sqlite3.Connection, paths: Paths, wish: WishInput, cover: bytes | None = None,
              code: str | None = None) -> str:
    """Add a wish, or change the one with this code. A new cover replaces the old one. Returns the code."""
    if not (wish.title or "").strip():
        raise ValueError("A title is required.")
    old = _row(conn, code) if code else None
    new_photo = None
    try:
        with conn:
            if old is None:
                # Codes are never used again, so a form left open can't take another wish off the list.
                last = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'wish'").fetchone()
                n = (last[0] if last else 0) + 1
                code = f"W{n:04d}"
                conn.execute(f"INSERT INTO wish (wish_id, wish_code, {', '.join(WISH_FIELDS)}) "
                             f"VALUES (?, ?, {', '.join('?' * len(WISH_FIELDS))})", (n, code, *_values(wish)))
            else:
                conn.execute(f"UPDATE wish SET {', '.join(f'{n} = ?' for n in WISH_FIELDS)}, "
                             "updated_at = datetime('now') WHERE wish_code = ?", (*_values(wish), code))
            if cover:
                new_photo, sha = _store(paths, code, "cover", cover)
                conn.execute("UPDATE wish SET photo = ?, photo_sha256 = ? WHERE wish_code = ?", (new_photo, sha, code))
    except Exception:
        if not (old and old["photo"] == new_photo):
            _remove(paths, new_photo)
        raise
    if old and new_photo and old["photo"] != new_photo:
        _remove(paths, old["photo"])
    return code


def _unpack(row: sqlite3.Row) -> dict:
    wish = dict(row)
    for name in LISTS:
        wish[name] = (wish[name] or "").splitlines()
    wish["exact"], wish["is_set"] = bool(wish["exact"]), bool(wish["is_set"])
    return wish


def _offers(conn, wish_id: int) -> list[dict]:
    """Holds first, soonest first; then the cheapest."""
    out = []
    for r in conn.execute(
            "SELECT o.*, s.name AS shop, s.address FROM offer o JOIN shop s USING (shop_id) WHERE o.wish_id = ? "
            "ORDER BY o.on_hold DESC, o.hold_until IS NULL, o.hold_until, o.price IS NULL, o.price, o.offer_id", (wish_id,)):
        offer = dict(r)
        offer["on_hold"] = bool(offer["on_hold"])
        offer["hold_over"] = bool(offer["on_hold"] and offer["hold_until"]
                                  and offer["hold_until"] < date.today().isoformat())
        out.append(offer)
    return out


def public(wish: dict) -> dict:
    """What a visitor may see of a wish."""
    out = {n: wish[n] for n in PUBLIC_WISH}
    out["offers"] = [{n: o[n] for n in PUBLIC_OFFER} for o in
                     sorted((o for o in wish["offers"] if o["url"]),
                            key=lambda o: (o["price"] is None, o["price"] or 0, o["offer_id"]))]
    return out


def load_wish(conn: sqlite3.Connection, code: str) -> dict | None:
    """A wish with its `offers`, and `hold`: the offer on hold that runs out first, if any."""
    row = conn.execute("SELECT * FROM wish WHERE wish_code = ?", (code,)).fetchone()
    if row is None:
        return None
    wish = _unpack(row)
    wish["offers"] = _offers(conn, wish["wish_id"])
    wish["hold"] = next((o for o in wish["offers"] if o["on_hold"]), None)
    return wish


def list_wishes(conn: sqlite3.Connection, q: str | None = None, shop_id: int | None = None,
                visitor: bool = False) -> list[dict]:
    """The wishes matching every word of `q`. Mine: holds first, soonest first, then by priority and
    title. A visitor's: by title only, as the order would give the private details away."""
    wishes = [load_wish(conn, r[0]) for r in conn.execute("SELECT wish_code FROM wish")]
    if visitor:
        wishes = [public(w) for w in wishes]
    elif shop_id is not None:
        wishes = [w for w in wishes if any(o["shop_id"] == shop_id for o in w["offers"])]

    def text(w):
        return fold(" ".join([w["title"], w["subtitle"] or "", *w["authors"], w["story_series"] or "",
                              w["publisher_series"] or "", w["publisher"] or "", w["isbn13"] or "",
                              *w["contents"], "box set" if w["is_set"] else ""]))
    words = fold(q).split()
    wishes = [w for w in wishes if all(word in text(w) for word in words)]

    def order(w):
        title = conn.execute("SELECT title_sort_key(?, ?, NULL)", (w["title"], w["language"])).fetchone()[0]
        if visitor:
            return (title,)
        hold = w["hold"]
        return (hold is None, (hold and hold["hold_until"]) or "9999", PRIORITIES.index(w["priority"]), title)
    return sorted(wishes, key=order)


def with_isbn(conn: sqlite3.Connection, isbn13: str | None, but: str | None = None) -> list[dict]:
    """The wishes with this ISBN, except the one with code `but`."""
    return [dict(r) for r in conn.execute(
        "SELECT wish_code, title FROM wish WHERE isbn13 = ? AND wish_code <> ? ORDER BY wish_id",
        (isbn13, but or ""))] if isbn13 else []


def delete_wish(conn: sqlite3.Connection, paths: Paths, code: str) -> str:
    """Remove a wish, its offers and its photos. Its shops stay. Returns its title."""
    title = _row(conn, code)["title"]
    with conn:
        conn.execute("DELETE FROM wish WHERE wish_code = ?", (code,))
    shutil.rmtree(paths.images / code, ignore_errors=True)
    return title


# ---------------------------------------------------------------- where to get it

def _shop_id(conn, name: str, address: str | None) -> int:
    row = conn.execute("SELECT shop_id, address FROM shop WHERE name = ?", (name,)).fetchone()
    if row is None:
        return conn.execute("INSERT INTO shop (name, address) VALUES (?, ?)", (name, address)).lastrowid
    if address and not row["address"]:
        conn.execute("UPDATE shop SET address = ? WHERE shop_id = ?", (address, row["shop_id"]))
    return row["shop_id"]


def save_offer(conn: sqlite3.Connection, paths: Paths, code: str, offer: OfferInput, photo: bytes | None = None,
               offer_id: int | None = None) -> int:
    """Add somewhere to get a wish, or change it. ValueError if the shop or link won't do."""
    wish_id = _row(conn, code)["wish_id"]
    old = None
    if offer_id is not None:
        old = conn.execute("SELECT * FROM offer WHERE offer_id = ? AND wish_id = ?", (offer_id, wish_id)).fetchone()
        if old is None:
            raise KeyError(offer_id)
    url = clean_url(offer.url)
    name = " ".join((offer.shop or "").split()) or (shop_name(url) if url else "")
    if not name:
        raise ValueError("Type the name of the shop.")
    data = {n: getattr(offer, n) for n in OFFER_FIELDS} | {"url": url}
    if url:                                       # a web page has no copy to hold or judge
        data |= {"on_hold": False, "condition": None}
    if not data["on_hold"]:
        data |= {"hold_until": None, "hold_name": None}
    data["on_hold"] = int(data["on_hold"])
    new_photo = None
    try:
        with conn:
            data["shop_id"] = _shop_id(conn, name, (offer.address or "").strip() or None)
            if photo:
                new_photo, data["photo_sha256"] = _store(paths, code, "offer", photo)
                data["photo"] = new_photo
            if old is None:
                offer_id = conn.execute(f"INSERT INTO offer (wish_id, {', '.join(data)}) "
                                        f"VALUES (?, {', '.join('?' * len(data))})", (wish_id, *data.values())).lastrowid
            else:
                conn.execute(f"UPDATE offer SET {', '.join(f'{n} = ?' for n in data)} WHERE offer_id = ?",
                             (*data.values(), offer_id))
    except Exception:
        _remove_unused(conn, paths, new_photo)
        raise
    if old and new_photo and old["photo"] != new_photo:
        _remove_unused(conn, paths, old["photo"])
    return offer_id


def _remove_unused(conn, paths: Paths, photo: str | None) -> None:
    """Remove a photo unless another offer shows it too (one photo of a shelf, for example)."""
    if photo and not conn.execute("SELECT 1 FROM offer WHERE photo = ?", (photo,)).fetchone():
        _remove(paths, photo)


def delete_offer(conn: sqlite3.Connection, paths: Paths, code: str, offer_id: int) -> None:
    row = conn.execute("SELECT o.photo FROM offer o JOIN wish w USING (wish_id) "
                       "WHERE w.wish_code = ? AND o.offer_id = ?", (code, offer_id)).fetchone()
    if row is None:
        raise KeyError(offer_id)
    with conn:
        conn.execute("DELETE FROM offer WHERE offer_id = ?", (offer_id,))
    _remove_unused(conn, paths, row["photo"])


# ---------------------------------------------------------------- shops

def list_shops(conn: sqlite3.Connection) -> list[dict]:
    """Every shop, with how many wishes it has."""
    return [dict(r) for r in conn.execute(
        "SELECT s.*, (SELECT count(DISTINCT wish_id) FROM offer o WHERE o.shop_id = s.shop_id) AS wishes "
        "FROM shop s ORDER BY fold(s.name)")]


def get_shop(conn: sqlite3.Connection, shop_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM shop WHERE shop_id = ?", (shop_id,)).fetchone()
    return dict(row) if row else None


def update_shop(conn: sqlite3.Connection, shop_id: int, name: str, address: str | None, notes: str | None) -> None:
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("A shop needs a name.")
    try:
        with conn:
            conn.execute("UPDATE shop SET name = ?, address = ?, notes = ? WHERE shop_id = ?",
                         (name, address, notes, shop_id))
    except sqlite3.IntegrityError:
        raise ValueError(f"There is already a shop called “{name}”.") from None


def delete_shop(conn: sqlite3.Connection, shop_id: int) -> None:
    """Only a shop with no books: its links and holds would go with it."""
    with conn:
        if conn.execute("SELECT 1 FROM offer WHERE shop_id = ?", (shop_id,)).fetchone():
            raise ValueError("This shop still has books on your wishlist, so it was not deleted.")
        conn.execute("DELETE FROM shop WHERE shop_id = ?", (shop_id,))


# ---------------------------------------------------------------- got it

_WORK = ("title", "subtitle", "authors", "story_series", "story_number")
_EDITION = ("translators", "illustrators", "language", "publisher", "publication_year", "format",
            "edition_statement", "printing", "publisher_series", "publisher_number")


def book_values(wish: dict, found: dict, isbn13: str | None, offer: dict | None = None) -> dict:
    """What the wishlist adds to the add form: values to put over what the lookup `found`.

    `isbn13` is the ISBN of the book in hand. If it is the wished-for one, or there is none to
    compare for a wish for one edition only, what I typed in the wishlist wins. Otherwise the book
    may be another edition: only gaps about the book itself are filled.
    """
    same = isbn13 == wish["isbn13"] if isbn13 else wish["exact"]
    out = {}
    for name in _WORK + (_EDITION if same else ()):
        if wish[name] not in (None, "", []) and (same or found.get(name) in (None, "", [])):
            out[name] = wish[name]
    if not same and out.get("story_number") and "story_series" not in out:
        del out["story_number"]                  # the number of another series
    if offer:
        out["acquired_from"] = offer["shop"]
        for ours, theirs in (("price_paid", "price"), ("currency", "currency"), ("condition", "condition")):
            if offer[theirs] is not None:
                out[ours] = offer[theirs]
    out["acquired_date"] = date.today().isoformat()
    return out


def set_values(wish: dict, found: dict, isbn13: str | None, offer: dict | None = None) -> dict:
    """What the wishlist adds to the box set form, like `book_values` for a book.

    A box set has no fields for its shop and price, and its books are added one by one afterwards.
    So those go in its notes, where I can change them before saving.
    """
    values = book_values(wish, found, isbn13, offer)
    out = {n: values[n] for n in ("title", "subtitle", "publisher", "publication_year") if n in values}
    bought = [f"from {offer['shop']}"] if offer else []
    if offer and offer["price"] is not None:
        bought.append(f"for {offer['price']:.2f} {offer['currency']}")
    lines = [f"Bought {' '.join([*bought, 'on ' + values['acquired_date']])}."]
    if wish["contents"]:
        lines += ["Books in it:", *(f"- {title}" for title in wish["contents"])]
    return out | {"notes": "\n".join(lines)}
