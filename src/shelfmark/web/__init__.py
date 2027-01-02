"""The web form: add, list, view, edit and delete books.

Adding a book takes two pages:
  1. /add    – photos and (optionally) an ISBN. The server reads the barcode,
               looks the ISBN up, and keeps the photos in a pending folder.
  2. /save   – the review form, pre-filled. Saving moves everything into the catalogue.
A box set follows the same two steps (tick "This is a box set" on /add), then has its
own page, /set/<code>, where books are attached, ordered and removed.
Routes stay thin: the work is done in shelfmark.core.
"""

from __future__ import annotations

import json
import re
import os
import posixpath
import secrets
import shutil
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from markupsafe import Markup

from shelfmark.config import get_paths
from shelfmark.core import blurbs, catalogue, cloud, db, export, isbn as isbn_tools, login, people, refill, trash, wikidata, wishlist, works
from shelfmark.core.barcode import decode
from shelfmark.core import nls as nls_module
from shelfmark.core import porbase as porbase_module
from shelfmark.core.lookup import lookup, match_existing, source_names
from shelfmark.core.photos import VIEWS, open_upright, prepare

REQUIRED_VIEWS = ("front", "back")
SET_REQUIRED_VIEWS = ("front",)
PENDING_MAX_AGE = 24 * 3600      # seconds; unfinished additions are cleared after a day

CONDITIONS = ["fine", "very_good", "good", "fair", "poor"]
FORMATS = ["paperback", "trade_paperback", "mass_market", "hardback", "other"]
STATUSES = ["owned", "lent", "gone"]
SHOW_LABELS = {"unread": "Unread", "read": "Read", "lent": "On loan", "gone": "Gone", "owned": "At home",
               "collectible": "Collectibles", "duplicates": "Duplicates"}
LIST_FIELDS = ("authors", "translators", "illustrators")
INT_FIELDS = ("first_published_year", "publication_year", "pages", "set_position")
LABELS = {"about": "About this edition", "isbn13": "ISBN", "very_good": "Very good", "mass_market": "Mass-market paperback",
          "trade_paperback": "Trade paperback"}
VIEW_LABELS = {"imprint": "Imprint page", "barcode": "Barcode close-up", "cover": "Cover picture (optional)",
               "copy": "Photo of the copy (optional)"}


class NoCatalogue:
    """A library catalogue switched off: not asked in lookups or title search."""
    by_isbn = None
    off = True

    @staticmethod
    def find_works(title, author=None):
        raise nls_module.NlsError("switched off")


NoNls = NoCatalogue      # the old name


def create_app(data_dir: str | Path | None = None, lookup_client=None, nls=None, porbase=None,
               wiki_client=None, portable=None) -> Flask:
    """nls, porbase: the library catalogues (shelfmark.core.nls / .porbase, or fakes in tests).

    Both are used by default, unless SHELFMARK_NLS=off or SHELFMARK_PORBASE=off, or a test
    passes a fake lookup client without fakes for them (so tests never reach a real catalogue).
    """
    def pick_catalogue(given, module, switch):
        if given is not None:
            return given
        if lookup_client is not None or os.environ.get(switch, "on") == "off":
            return NoCatalogue
        return module

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(16),        # only used for flash messages
        MAX_CONTENT_LENGTH=150 * 1024 * 1024,    # five photos from a good camera
        LOOKUP_CLIENT=lookup_client,             # tests pass a fake one
        NLS=pick_catalogue(nls, nls_module, "SHELFMARK_NLS"),
        PORBASE=pick_catalogue(porbase, porbase_module, "SHELFMARK_PORBASE"),
        # Wikidata/Wikipedia for person pages: off in tests unless a fake client is given.
        WIKI_CLIENT=wiki_client if wiki_client is not None else (None if lookup_client is not None else "real"),
        PORTABLE=portable,                       # a core.portable.Portable when run from a drive
    )
    paths = get_paths(data_dir)
    paths.ensure_folders()
    pending_root = paths.cache / "pending"
    pending_root.mkdir(exist_ok=True)
    with db.connect(paths.db) as conn:
        db.migrate(conn)
        with conn:
            catalogue.prune_orphans(conn)     # clear leftovers from older versions
        trash.purge_expired(conn, paths)

    # ------------------------------------------------------------ template filters

    @app.template_filter("thumb")
    def thumb(path: str) -> str:
        return path[:-4] + ".thumb.jpg" if path and path.endswith(".jpg") else path

    @app.template_filter("lines")
    def lines(value) -> str:
        return "\n".join(value) if isinstance(value, list) else (value or "")

    @app.template_filter("label")
    def label(value) -> str:
        text = str(value)
        return LABELS.get(text, text.replace("_", " ").capitalize())

    @app.template_filter("view_label")
    def view_label(view: str) -> str:
        return VIEW_LABELS.get(view, view.capitalize())

    # ------------------------------------------------------------ helpers

    def conn():
        if "conn" not in g:
            g.conn = db.connect(paths.db)
        return g.conn

    @app.teardown_appcontext
    def close_conn(_exc):
        c = g.pop("conn", None)
        if c is not None:
            c.close()

    def suggestions() -> dict:
        """Existing values, offered as suggestions in the form (see _suggest.js.html)."""
        q = lambda sql: [r[0] for r in conn().execute(sql) if r[0]]
        return {
            # Series carry their kind, so picking one can fill in the kind as well.
            "series": [{"name": r[0], "kind": r[1]} for r in
                       conn().execute("SELECT name, kind FROM series ORDER BY name")],
            "story_series": q("SELECT name FROM series WHERE kind = 'narrative' ORDER BY name"),
            "publisher_series": q("SELECT name FROM series WHERE kind = 'publisher' ORDER BY name"),
            "sets": [f"{r[0]} · {r[1]}" for r in conn().execute("SELECT set_code, title FROM box_set ORDER BY title")],
            "books": [{"name": f"{r[1]} · {r[0]}", "code": r[0]} for r in conn().execute(
                "SELECT c.copy_code, e.title FROM copy c JOIN edition e USING (edition_id) ORDER BY e.title")],
            "locations": q("SELECT location FROM copy UNION SELECT location FROM box_set ORDER BY 1"),
            "places": q("SELECT place FROM copy UNION SELECT place FROM box_set ORDER BY 1"),
            "borrowers": q("SELECT DISTINCT lent_to FROM copy ORDER BY 1"),
            "publishers": q("SELECT DISTINCT publisher FROM edition ORDER BY publisher"),
            "people": q("SELECT DISTINCT name FROM contributor ORDER BY name"),
            "shops": q("SELECT name FROM shop ORDER BY name"),
        }

    def clear_old_pending():
        for folder in pending_root.iterdir():
            if time.time() - folder.stat().st_mtime > PENDING_MAX_AGE:
                shutil.rmtree(folder, ignore_errors=True)

    def find_isbn(photos: dict[str, bytes]) -> str | None:
        """Read an ISBN from the barcode close-up, or failing that from the back."""
        for view in ("barcode", "back"):
            if view in photos:
                for d in decode(open_upright(photos[view])).detections:
                    if d.kind == "isbn":
                        return d.text
        return None

    def clean_isbn(text: str) -> str | None:
        code = isbn_tools.normalise(text or "")
        if isbn_tools.is_valid_isbn10(code):
            code = isbn_tools.isbn10_to_13(code)
        return code if isbn_tools.is_valid_isbn13(code) else None

    def form_to_book(form) -> catalogue.BookInput:
        data = {}
        for name in catalogue.BookInput.__dataclass_fields__:
            if name in LIST_FIELDS:
                data[name] = [line.strip() for line in form.get(name, "").splitlines() if line.strip()]
            elif name in ("signed", "read", "collectible"):
                data[name] = form.get(name) == "on"
            else:
                value = form.get(name, "").strip()
                if value == "":
                    value = None
                elif name in INT_FIELDS:
                    value = int(value) if value.isdigit() else None
                elif name == "price_paid":
                    try:
                        value = float(value.replace(",", "."))
                    except ValueError:
                        value = None
                if value is not None or name not in ("status", "isbn_method", "currency"):
                    data[name] = value
        data["title"] = data.get("title") or ""
        data["isbn13"] = clean_isbn(form.get("isbn13", "")) if data.get("isbn13") else None
        return catalogue.BookInput(**data)

    def warn_bad_isbn(book: catalogue.BookInput) -> None:
        typed = request.form.get("isbn13", "").strip()
        if typed and not book.isbn13:
            flash(f"'{typed}' is not a valid ISBN, so it was not saved.")

    def uploads_from_request(views=VIEWS) -> dict[str, catalogue.Upload]:
        """Each photo slot has two inputs: '<view>' (camera) and '<view>_file' (gallery or file)."""
        out = {}
        for view in views:
            for field in (view, f"{view}_file"):
                f = request.files.get(field)
                if f and f.filename:
                    out[view] = catalogue.Upload(f.read(), f.filename)
                    break
        return out

    def form_to_set(form) -> catalogue.SetInput:
        get = lambda k: form.get(k, "").strip() or None
        year = get("publication_year")
        return catalogue.SetInput(title=get("title") or "", subtitle=get("subtitle"),
                                  isbn13=clean_isbn(form.get("isbn13", "")) if get("isbn13") else None,
                                  publisher=get("publisher"),
                                  publication_year=int(year) if year and year.isdigit() else None,
                                  place=get("place"), location=get("location"), notes=get("notes"))

    def render_set_form(box: dict, **extra):
        return render_template("set_form.html", box=box, views=VIEWS, hints=suggestions(), **extra)

    def render_review(book: dict, **extra):
        if not extra.get("editing"):             # a new book: is its ISBN here already?
            extra["same_isbn"] = catalogue.editions_with_isbn(conn(), clean_isbn(book.get("isbn13") or ""))
        else:
            extra["shared_with"] = catalogue.shares_edition_with(conn(), extra["editing"])
        return render_template("review.html", book=book, conditions=CONDITIONS, formats=FORMATS,
                               statuses=STATUSES, views=VIEWS, hints=suggestions(), **extra)

    # ------------------------------------------------------------ pages

    @app.get("/")
    def library():
        trash.purge_expired(conn(), paths)    # here too: a server can run for months without a restart
        filters = {k: request.args.get(k, "").strip() or None for k in catalogue.LIST_FILTERS}
        sort = request.args.get("sort", "recent")
        books = catalogue.list_books(conn(), sort=sort, **filters)
        total = conn().execute("SELECT count(*) FROM copy").fetchone()[0]
        # For each active filter, the address of this page without it (the ✕ on its label).
        remove = {key: url_for("library", sort=sort, **{k: v for k, v in filters.items() if v and k != key})
                  for key, value in filters.items() if value}
        export_url = url_for("export_page", sort=sort, **{k: v for k, v in filters.items() if v})
        context = {"sort": sort, **{k: v for k, v in filters.items() if v}}
        return render_template("library.html", books=books, total=total, filters=filters, context=context,
                               remove=remove, sort=sort, sorts=list(catalogue.SORTS), export_url=export_url, shows=SHOW_LABELS,
                               blurbs_waiting=blurbs.maybe_count(conn()), in_bin=trash.count(conn()),
                               keep_days=trash.KEEP_DAYS, backup_warning=cloud.warning(paths))

    @app.route("/blurbs", methods=["GET", "POST"])
    def blurbs_page():
        """Publisher blurbs already stored from lookups, to save as About this edition or synopsis."""
        if request.method == "POST":
            choices: dict[int, set[str]] = {}
            for key in request.form:
                kind, _, edition_id = key.partition(":")
                if kind in ("about", "synopsis") and edition_id.isdigit():
                    choices.setdefault(int(edition_id), set()).add(kind)
            abouts, synopses = blurbs.apply(conn(), choices)
            flash(f"Saved {abouts} About text{'s' if abouts != 1 else ''} and "
                  f"{synopses} synops{'es' if synopses != 1 else 'is'}." if abouts or synopses else "Nothing saved.")
            return redirect(url_for("blurbs_page"))
        return render_template("blurbs.html", found=blurbs.candidates(conn()))

    @app.get("/series")
    def series_index():
        q = request.args.get("q", "").strip()
        return render_template("series.html", series=catalogue.list_series(conn(), q), q=q,
                               total=len(catalogue.list_series(conn())) if q else None)

    @app.route("/series/<int:series_id>/edit", methods=["GET", "POST"])
    def series_edit(series_id):
        series = catalogue.get_series(conn(), series_id)
        if series is None:
            abort(404)
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if not name:
                flash("A name is required.")
            else:
                try:
                    kept = catalogue.edit_series(conn(), series_id, name, request.form.get("kind", series["kind"]))
                except ValueError as e:
                    flash(str(e))
                else:
                    flash(f"Merged into {name}." if kept != series_id else "Saved.")
                    return redirect(url_for("series_index"))
        return render_template("series_edit.html", series=series, hints=suggestions())

    @app.route("/batch", methods=["GET", "POST"])
    def batch():
        codes = request.values.getlist("code")
        books = [b for b in (catalogue.load_book(conn(), c) for c in codes) if b]
        if not books:
            flash("No books selected.")
            return redirect(url_for("library"))
        if request.method == "POST":
            f = lambda k: request.form.get(k, "").strip() or None
            year = f("publication_year")
            change = catalogue.BatchChange(
                **{n: f(n) for n in catalogue.BATCH_COPY_FIELDS}, read=f("read"),
                collectible=f("collectible"),
                **{n: f(n) for n in catalogue.BATCH_EDITION_FIELDS if n != "publication_year"},
                publication_year=int(year) if year and year.isdigit() else None,
                people_role=request.form.get("people_role", "author"),
                people_add=f("people_add"), people_remove=f("people_remove"),
                series_name=f("series_name"), series_kind=request.form.get("series_kind", "narrative"),
                remove_from_series=request.form.get("remove_from_series") == "1",
                set_code=f("set_code"), remove_from_set=request.form.get("remove_from_set") == "1")
            if change.is_empty():
                flash("Nothing to change: every field was left empty.")
            else:
                try:
                    n = catalogue.batch_update(conn(), [b["copy_code"] for b in books], change)
                except ValueError as e:
                    flash(str(e))
                else:
                    flash(f"Changed {n} book{'s' if n != 1 else ''}.")
                    return redirect(request.form.get("back") or url_for("library"))
        return render_template("batch.html", books=books, hints=suggestions(),
                               back=request.values.get("back") or url_for("library"),
                               statuses=STATUSES, conditions=CONDITIONS, formats=FORMATS,
                               roles=list(catalogue.PEOPLE_ROLES))

    # ------------------------------------------------------------ people pages

    def wiki():
        """The Wikidata/Wikipedia client, or None when switched off or not set up (the reason is flashed)."""
        given = app.config["WIKI_CLIENT"]
        if given == "real":
            try:
                app.config["WIKI_CLIENT"] = given = wikidata.client()
            except wikidata.WikiError as exc:
                flash("Wikidata and Wikipedia need an email address: add yours on the start page."
                      if app.config["PORTABLE"] else f"{exc}.")
                return None
        return given

    def say_wiki_is_off():
        """After wiki() gave None: say so, unless it has already said what is missing."""
        if app.config["WIKI_CLIENT"] is None:
            flash("Wikidata is not available here.")

    @app.get("/people/<int:contributor_id>")
    def person_page(contributor_id):
        person = people.page(conn(), contributor_id)
        if person is None:
            abort(404)
        return render_template("person.html", person=person, languages=wikidata.LANGUAGES,
                               wiki_on=g.can_edit and wiki() is not None)

    @app.get("/people/find")
    def person_find():
        """From a name on a book page to that person's page."""
        name = request.args.get("name", "")
        row = conn().execute("SELECT contributor_id FROM contributor WHERE name = ?", (name,)).fetchone()
        if row is None:
            abort(404)
        return redirect(url_for("person_page", contributor_id=row[0]))

    @app.route("/people/<int:contributor_id>/link", methods=["GET", "POST"])
    def person_link(contributor_id):
        person = people.page(conn(), contributor_id)
        if person is None:
            abort(404)
        http = wiki()
        if http is None:
            say_wiki_is_off()
            return redirect(url_for("person_page", contributor_id=contributor_id))
        if request.method == "POST":
            typed = request.form.get("typed_id", "").strip()
            qid = wikidata.parse_id(typed) if typed else request.form.get("qid", "").strip()
            if typed and not qid:
                flash(f"“{typed}” has no Wikidata ID in it (it looks like Q6691).")
            elif not qid:
                flash("Pick an entry, or enter its Wikidata ID.")
            else:
                try:
                    kept = people.link(conn(), http, contributor_id, qid)
                except wikidata.WikiError as exc:
                    flash(f"Could not link: {exc}.")
                else:
                    flash("Linked to Wikidata." if kept == contributor_id
                          else "Linked. Another person here had the same Wikidata entry, so the two were merged.")
                    return redirect(url_for("person_page", contributor_id=kept))
        query = request.args.get("q", "").strip() or person["name"]
        try:
            found, error = people.candidates(http, query), None
        except wikidata.WikiError as exc:
            found, error = [], str(exc)
        return render_template("person_link.html", person=person, query=query, found=found, error=error)

    @app.post("/people/<int:contributor_id>/refresh")
    def person_refresh(contributor_id):
        http = wiki()
        try:
            if http is not None:
                people.refresh(conn(), http, contributor_id)
                flash("Updated from Wikidata and Wikipedia.")
        except wikidata.WikiError as exc:
            flash(f"Could not update: {exc}.")
        return redirect(url_for("person_page", contributor_id=contributor_id))

    @app.post("/people/<int:contributor_id>/unlink")
    def person_unlink(contributor_id):
        people.unlink(conn(), contributor_id)
        flash("Link to Wikidata removed.")
        return redirect(url_for("person_page", contributor_id=contributor_id))

    @app.post("/people/<int:contributor_id>/merge/<int:other_id>")
    def person_merge(contributor_id, other_id):
        """Merge another person (e.g. 'Homero') into this one ('Homer')."""
        person = catalogue.get_contributor(conn(), contributor_id)
        if person is None or catalogue.get_contributor(conn(), other_id) is None:
            abort(404)
        catalogue.rename_contributor(conn(), other_id, person["name"], None)
        flash("Merged.")
        return redirect(url_for("person_page", contributor_id=contributor_id))

    @app.route("/people/suggest", methods=["GET", "POST"])
    def people_suggest():
        """Likely Wikidata entries for people not yet linked, to confirm in one go."""
        http = wiki()
        if http is None:
            say_wiki_is_off()
            return redirect(url_for("authors_index"))
        if request.method == "POST":
            linked = 0
            ids = [k[4:] for k in request.form if k.startswith("qid_")]
            for person_id in ids:
                typed = request.form.get(f"typed_{person_id}", "").strip()
                qid = wikidata.parse_id(typed) if typed else request.form.get(f"qid_{person_id}")
                if typed and not qid:
                    flash(f"“{typed}” has no Wikidata ID in it (it looks like Q6691).")
                    continue
                if not qid or qid == "skip":
                    continue
                try:
                    people.link(conn(), http, int(person_id), qid)
                    linked += 1
                except (wikidata.WikiError, ValueError) as exc:
                    flash(f"Could not link one person: {exc}.")
            flash(f"Linked {linked} {'person' if linked == 1 else 'people'}.")
            return redirect(url_for("people_suggest") if people.unlinked_count(conn()) else url_for("authors_index"))
        return render_template("people_suggest.html", rows=people.suggest(conn(), http),
                               left=people.unlinked_count(conn()))

    @app.get("/authors")
    def authors_index():
        q = request.args.get("q", "").strip()
        return render_template("authors.html", authors=catalogue.list_authors(conn(), q), q=q,
                               total=len(catalogue.list_authors(conn())) if q else None)

    @app.route("/authors/<int:contributor_id>/edit", methods=["GET", "POST"])
    def author_edit(contributor_id):
        person = catalogue.get_contributor(conn(), contributor_id)
        if person is None:
            abort(404)
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if not name:
                flash("A name is required.")
            else:
                kept = catalogue.rename_contributor(conn(), contributor_id, name, request.form.get("sort_name"))
                flash(f"Merged into {name}." if kept != contributor_id else "Saved.")
                return redirect(url_for("authors_index"))
        return render_template("author_edit.html", person=person)

    @app.get("/images/<path:name>")
    def image(name):
        name = posixpath.normpath(name)           # 'x/../W0001/…' is W0001's too
        if not g.can_edit and name.startswith("W") and not wishlist.is_public_photo(conn(), name):
            abort(404)                            # a copy seen in a shop: private, like the rest of it
        return send_from_directory(paths.images, name)

    @app.get("/pending/<token>/<view>")
    def pending_preview(token, view):
        if not token.isalnum() or view not in VIEWS:
            abort(404)
        return send_from_directory(pending_root / token, f"{view}.jpg")

    @app.route("/add", methods=["GET", "POST"])
    def add():
        in_set = request.values.get("set", "").strip() or None     # "add a book to this set"
        box = catalogue.load_set(conn(), in_set) if in_set else None
        wish = wishlist.load_wish(conn(), request.values.get("wish", ""))        # "Got it" on the wishlist
        offer = next((o for o in wish["offers"] if str(o["offer_id"]) == request.values.get("offer")), None) \
            if wish else None
        is_set = wish["is_set"] if wish else request.form.get("is_set") == "1" and box is None

        def photos_page():
            return render_template("add.html", views=VIEWS, box=box, wish=wish, offer=offer,
                                   required=SET_REQUIRED_VIEWS if wish and is_set else REQUIRED_VIEWS)
        if request.method == "GET":
            return photos_page()

        clear_old_pending()
        uploads = uploads_from_request()
        required = SET_REQUIRED_VIEWS if is_set else REQUIRED_VIEWS
        missing = [v for v in required if v not in uploads]
        if missing:
            flash(f"Please add a photo of the {' and '.join(missing)}.")
            return photos_page(), 400

        # Keep the originals and a small preview until the book is saved.
        token = secrets.token_hex(8)
        folder = pending_root / token
        folder.mkdir()
        for view, upload in uploads.items():
            (folder / f"{view}.orig").write_bytes(upload.data)
            (folder / f"{view}.jpg").write_bytes(prepare(upload.data).thumb)
            (folder / f"{view}.name").write_text(upload.filename or "")

        notes, book, sources = [], {"isbn_method": "none"}, {}
        typed = request.form.get("isbn", "").strip()
        code = clean_isbn(typed) if typed else None
        if typed and not code:
            notes.append(f"'{typed}' is not a valid ISBN; trying the barcode instead.")
        if code:
            book["isbn_method"] = "typed"
        else:
            code = find_isbn({v: u.data for v, u in uploads.items()})
            if code:
                book["isbn_method"] = "barcode"
                notes.append(f"ISBN {code} read from the barcode.")
            elif "barcode" in uploads:
                notes.append("Could not read the barcode photo. Type the ISBN below if there is one.")
        if not code and wish and wish["exact"] and wish["isbn13"]:
            code, book["isbn_method"] = wish["isbn13"], "typed"
            notes.append(f"ISBN {code} taken from your wishlist. Please check it is the one on the {'case' if is_set else 'book'}.")

        if code:
            book["isbn13"] = code
            result = lookup(conn(), code, client=app.config["LOOKUP_CLIENT"],
                            nls_isbn=app.config["NLS"].by_isbn, porbase_isbn=app.config["PORBASE"].by_isbn)
            book.update(result.values)
            sources = result.sources
            if result.found_in:
                notes.append(f"Pre-filled from {source_names(result.found_in)}. Please check.")
            else:
                notes.append("No details found for this ISBN. Please fill in the form.")
            notes += [f"Lookup problem: {e}" for e in result.errors]

        if wish:
            ours = (wishlist.set_values if is_set else wishlist.book_values)(wish, book, code, offer)
            sources = {n: r for n, r in sources.items() if n not in ours}      # typed by me, not looked up
            book.update(ours, wish=wish["wish_code"])
            notes.insert(0, f"“{wish['title']}” comes off the wishlist when you save.")
            if wish["exact"] and wish["isbn13"] and code != wish["isbn13"]:
                notes.insert(1, f"This is not the ISBN on your wishlist ({wish['isbn13']}), and you wanted that "
                                "edition only. Please check it is the right one.")
            for text, what in ((wish["recognise"], "How to recognise it"), (wish["notes"], "Your wishlist notes")):
                if text:
                    notes.append(f"{what}: {text} (Not kept with the {'box set' if is_set else 'book'}, unless you copy it into a field below.)")

        pending = [v for v in VIEWS if v in uploads]
        if is_set:
            return render_set_form({k: book.get(k) for k in catalogue.SET_FIELDS + ("isbn_method", "wish")},
                                   token=token, pending=pending, notes=notes)
        if box:
            book["set_code"] = f"{box['set_code']} · {box['title']}"
            notes.insert(0, f"This book will be added to the box set {box['title']}.")
        return render_review(book, token=token, pending=pending, notes=notes,
                             looked_up=json.dumps({"values": book, "sources": sources}))

    def off_the_wishlist() -> bool:
        """After saving what came from the wishlist: remove the wish that the form names."""
        wish = wishlist.load_wish(conn(), request.form.get("wish", ""))
        if wish:
            wishlist.delete_wish(conn(), paths, wish["wish_code"])
        return wish is not None

    @app.post("/save")
    def save():
        token = request.form.get("token", "")
        folder = pending_root / token
        if not token.isalnum() or not folder.is_dir():
            flash("Those photos have expired. Please start again.")
            return redirect(url_for("add"))
        book = form_to_book(request.form)
        warn_bad_isbn(book)

        def review_again():
            return render_review({**request.form.to_dict(), **{n: getattr(book, n) for n in LIST_FIELDS}},
                                 token=token, pending=[v for v in VIEWS if (folder / f"{v}.jpg").exists()],
                                 looked_up=request.form.get("looked_up", "{}"))
        if not book.title.strip():
            flash("A title is required.")
            return review_again(), 400

        # A field counts as looked up only if it was saved exactly as the lookup gave it.
        looked_up = json.loads(request.form.get("looked_up") or "{}")
        sources = {}
        for name, record_id in looked_up.get("sources", {}).items():
            if getattr(book, name, None) == looked_up["values"].get(name):
                sources[name] = record_id

        uploads = {}
        for orig in folder.glob("*.orig"):
            name_file = folder / f"{orig.stem}.name"
            uploads[orig.stem] = catalogue.Upload(orig.read_bytes(),
                                                  name_file.read_text() if name_file.exists() else None)
        if book.set_code and catalogue.find_set(conn(), book.set_code) is None:
            flash(f"No box set called '{book.set_code}', so the book was not put in one.")
        choice = request.form.get("same_edition", "")        # an edition's id, 'new', or no answer
        same = next((e for e in catalogue.editions_with_isbn(conn(), book.isbn13)
                     if str(e["edition_id"]) == choice), None)
        kept = catalogue.kept_details(conn(), same["edition_id"], book) if same else []
        try:
            code = catalogue.save_book(conn(), paths, book, uploads, sources,
                                       edition=same["edition_id"] if same else None, new_edition=choice == "new")
        except catalogue.SharedIsbn:
            flash("Not saved yet. You already have a book with this ISBN: is this the same edition? "
                  "Please choose below.")
            return review_again(), 400
        shutil.rmtree(folder, ignore_errors=True)
        flash(f"Saved as {code}, and taken off the wishlist." if off_the_wishlist() else f"Saved as {code}.")
        if kept:
            flash(f"This edition's saved details were kept where yours were different: "
                  f"{', '.join(label(n).lower() for n in kept)}. To change them, press Edit.")
        return redirect(url_for("book_page", code=code))

    # ------------------------------------------------------------ export

    FILTERS = catalogue.LIST_FILTERS

    def export_selection() -> tuple[list[str], dict]:
        """The books to export: a selection (code=…) or the library's current filters.

        Returns the copy codes and the parameters that describe them, to pass along.
        """
        codes = request.args.getlist("code")
        if codes:
            return codes, {"code": codes}
        filters = {k: request.args.get(k, "").strip() or None for k in FILTERS}
        sort = request.args.get("sort", "title")
        books = catalogue.list_books(conn(), sort=sort, **filters)
        return [b["copy_code"] for b in books], {"sort": sort, **{k: v for k, v in filters.items() if v}}

    @app.get("/export")
    def export_page():
        codes, carry = export_selection()
        filters = {k: v for k, v in carry.items() if k in FILTERS}
        return render_template("export.html", count=len(codes), carry=carry, filters=filters,
                               selected="code" in carry, columns=export.COLUMNS, groups=export.GROUPS,
                               defaults=list(export.DEFAULTS))

    @app.get("/export/download")
    def export_download():
        codes, _ = export_selection()
        columns = [c for c in export.KEYS if c in request.args.getlist("col")] or list(export.DEFAULTS)
        books = export.rows(conn(), codes)
        stamp = time.strftime("%Y-%m-%d")
        if request.args.get("format") == "json":
            body, kind, name = export.to_json(books, columns), "application/json", f"shelfmark-{stamp}.json"
        else:
            separator = request.args.get("sep", "; ") or "; "
            body = export.to_csv(books, columns, separator=separator, excel=request.args.get("excel") == "1")
            kind, name = "text/csv; charset=utf-8", f"shelfmark-{stamp}.csv"
        return Response(body, mimetype=kind, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/lookup-again")
    def lookup_again():
        """Look selected books up again, and show what could be filled or disagrees."""
        codes = request.args.getlist("code")
        if not codes:
            flash("No books selected.")
            return redirect(url_for("library"))
        refresh = request.args.get("refresh") == "1"
        results = refill.review(conn(), codes, client=app.config["LOOKUP_CLIENT"],
                                nls_isbn=app.config["NLS"].by_isbn, porbase_isbn=app.config["PORBASE"].by_isbn,
                                refresh=refresh)
        return render_template("lookup_again.html", results=results, refresh=refresh,
                               more=max(0, len(codes) - refill.MAX_BOOKS),
                               back=request.args.get("back") or url_for("library"),
                               again=url_for("lookup_again", code=codes, back=request.args.get("back"), refresh="1"))

    @app.post("/lookup-again")
    def lookup_again_apply():
        changed_books = changed_fields = 0
        for code in request.form.getlist("code"):
            try:
                found = json.loads(request.form.get(f"found:{code}") or "{}")
            except ValueError:
                continue
            n = refill.apply(conn(), paths, code, request.form.getlist(f"use:{code}"),
                             found.get("values", {}), {k: int(v) for k, v in found.get("sources", {}).items()})
            changed_books += bool(n)
            changed_fields += n
        flash(f"Updated {changed_fields} field{'s' if changed_fields != 1 else ''} on "
              f"{changed_books} book{'s' if changed_books != 1 else ''}." if changed_fields else "Nothing changed.")
        return redirect(request.form.get("back") or url_for("library"))

    @app.get("/find-work")
    def find_work():
        """Works matching a title (and author), from the library catalogues, for 'Find work by title'."""
        title = request.args.get("title", "").strip()
        if len(title) < 2:
            return jsonify(works=[], error="Type a title first.")
        author = request.args.get("author", "").strip() or None
        works, problems, asked = [], [], 0
        for name, cat, candidates in (("PORBASE", app.config["PORBASE"], porbase_module.work_candidates),
                                      ("NLS", app.config["NLS"], nls_module.work_candidates)):
            if getattr(cat, "off", False):
                continue
            asked += 1
            try:
                works += candidates(cat.find_works(title, author))
            except nls_module.NlsError as exc:
                problems.append(f"{name}: {exc}")
        if not asked:
            return jsonify(works=[], error="The library catalogues are switched off.")
        works = [match_existing(conn(), w) for w in works]
        error = None
        if not works:
            error = "No matching works found." + (f" (Could not search {'; '.join(problems)}.)" if problems else "")
        elif problems:
            error = f"Could not search {'; '.join(problems)}."
        return jsonify(works=works, error=error)

    # ------------------------------------------------------------ box sets

    def pending_uploads(folder: Path) -> dict[str, catalogue.Upload]:
        uploads = {}
        for orig in folder.glob("*.orig"):
            name_file = folder / f"{orig.stem}.name"
            uploads[orig.stem] = catalogue.Upload(orig.read_bytes(),
                                                  name_file.read_text() if name_file.exists() else None)
        return uploads

    @app.post("/set/save")
    def set_save():
        token = request.form.get("token", "")
        folder = pending_root / token
        if not token.isalnum() or not folder.is_dir():
            flash("Those photos have expired. Please start again.")
            return redirect(url_for("add"))
        box = form_to_set(request.form)
        if not box.title:
            flash("A title is required.")
            return render_set_form(request.form.to_dict(), token=token,
                                   pending=[v for v in VIEWS if (folder / f"{v}.jpg").exists()]), 400
        code = catalogue.save_set(conn(), paths, box, pending_uploads(folder), request.form.getlist("member"))
        shutil.rmtree(folder, ignore_errors=True)
        flash(f"Saved as {code}, and taken off the wishlist." if off_the_wishlist() else f"Saved as {code}.")
        return redirect(url_for("set_page", code=code))

    @app.get("/sets")
    def sets_index():
        q = request.args.get("q", "").strip()
        return render_template("sets.html", sets=catalogue.list_sets(conn(), q), q=q,
                               total=len(catalogue.list_sets(conn())) if q else None)

    @app.get("/set/<code>")
    def set_page(code):
        box = catalogue.load_set(conn(), code)
        if box is None:
            abort(404)
        return render_template("set.html", box=box, views=VIEWS, hints=suggestions(), keep_days=trash.KEEP_DAYS)

    @app.route("/set/<code>/edit", methods=["GET", "POST"])
    def set_edit(code):
        box = catalogue.load_set(conn(), code)
        if box is None:
            abort(404)
        if request.method == "GET":
            return render_set_form(box, editing=code)
        new = form_to_set(request.form)
        if not new.title:
            flash("A title is required.")
            return render_set_form(request.form.to_dict(), editing=code), 400
        catalogue.update_set(conn(), paths, code, new, uploads_from_request())
        flash("Changes saved.")
        return redirect(url_for("set_page", code=code))

    @app.post("/set/<code>/attach")
    def set_attach(code):
        if catalogue.load_set(conn(), code) is None:
            abort(404)
        n = catalogue.attach_to_set(conn(), code, request.form.getlist("member"))
        flash(f"Added {n} book{'s' if n != 1 else ''}." if n else "No books added.")
        return redirect(url_for("set_page", code=code))

    @app.post("/set/<code>/order")
    def set_order(code):
        if catalogue.load_set(conn(), code) is None:
            abort(404)
        positions = {k[4:]: int(v) for k, v in request.form.items() if k.startswith("pos_") and v.strip().isdigit()}
        catalogue.reorder_set(conn(), code, positions)
        flash("Order saved.")
        return redirect(url_for("set_page", code=code))

    @app.post("/set/<code>/remove/<book>")
    def set_detach(code, book):
        if catalogue.load_set(conn(), code) is None:
            abort(404)
        catalogue.detach_from_set(conn(), code, book)
        flash(f"Took {book} out of the set. It is still in the library.")
        return redirect(url_for("set_page", code=code))

    @app.post("/set/<code>/delete")
    def set_delete(code):
        """To the recycle bin. Its books stay in the library."""
        try:
            title = trash.move_set(conn(), code)
        except KeyError:
            abort(404)
        flash(Markup("Moved the box set “{}” to the <a href=\"{}\">recycle bin</a>. You can restore it for {} days. "
                     "Its books are still in the library.").format(title, url_for("recycle_bin"), trash.KEEP_DAYS))
        return redirect(url_for("sets_index"))

    @app.get("/book/<code>")
    def book_page(code):
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        return render_template("book.html", book=book, views=VIEWS, nav=book_neighbours(code), keep_days=trash.KEEP_DAYS,
                               wiki_text=works.wikipedia(conn(), code),
                               synopsis_language=catalogue.language_name(book["language"]),
                               duplicates=catalogue.other_copies(conn(), code),
                               read_differs=[b for b in catalogue.same_book(conn(), code)
                                             if bool(b["read"]) != book["read"]],
                               wiki_on=app.config["WIKI_CLIENT"] is not None)

    def back_to_book(code: str):
        back = request.values.get("back", "")
        return redirect(back if back.startswith(f"/book/{code}") else url_for("book_page", code=code))

    def typed_ids(text: str) -> tuple[list[str], list[str]]:
        """IDs typed or pasted (several may be separated by spaces or commas), and what wasn't an ID."""
        ids, bad = [], []
        for part in re.split(r"[\s,;]+", text.strip()):
            if part:
                qid = wikidata.parse_id(part)
                (ids if qid else bad).append(qid or part)
        return ids, bad

    def link_all(http, code: str, qids: list[str]) -> list[str]:
        """Link each entry to the book; flash problems. Returns what was linked, e.g. ['work']."""
        done = []
        for qid in dict.fromkeys(qids):
            try:
                done.append(works.link(conn(), http, code, qid))
            except wikidata.WikiError as exc:
                flash(f"Could not link {qid}: {exc}.")
        return done

    @app.route("/book/<code>/wikipedia", methods=["GET", "POST"])
    def book_wikipedia(code):
        """Find the book on Wikidata (edition or work) and link it, for its Wikipedia summaries."""
        book = works._book(conn(), code)
        if book is None:
            abort(404)
        http = wiki()
        if http is None:
            say_wiki_is_off()
            return back_to_book(code)
        if request.method == "POST":
            ids, bad = typed_ids(request.form.get("typed_id", ""))
            for b in bad:
                flash(f"“{b}” has no Wikidata ID in it (it looks like Q35160).")
            picked = request.form.getlist("qid") + ids
            if not picked and not bad:
                flash("Tick an entry, or enter its Wikidata ID.")
            elif picked:
                done = link_all(http, code, picked)
                if done:
                    flash("Linked: " + ", ".join(done) + ".")
                    return back_to_book(code)
        query = request.args.get("q", "").strip()
        try:
            found = works.candidates(http, book) if not query else wikidata.search(http, query)
            error = None
        except wikidata.WikiError as exc:
            found, error = [], str(exc)
        return render_template("work_link.html", book=book, query=query or book["title"], found=found,
                               error=error, back=request.values.get("back", ""))

    @app.post("/book/<code>/wikipedia/refresh")
    def book_wikipedia_refresh(code):
        http = wiki()
        try:
            if http is not None:
                works.refresh(conn(), http, code)
                flash("Updated from Wikidata and Wikipedia.")
        except wikidata.WikiError as exc:
            flash(f"Could not update: {exc}.")
        return back_to_book(code)

    @app.post("/book/<code>/wikipedia/unlink")
    def book_wikipedia_unlink(code):
        level = request.form.get("level", "")
        works.unlink(conn(), code, level)
        flash(f"The {level}'s link to Wikidata was removed." if level in ("edition", "work") else "Nothing changed.")
        return back_to_book(code)

    @app.route("/wikipedia", methods=["GET", "POST"])
    def wikipedia_batch():
        """Find several selected books on Wikidata at once, like Look up again."""
        http = wiki()
        if http is None:
            say_wiki_is_off()
            return redirect(request.values.get("back") or url_for("library"))
        if request.method == "POST":
            linked = 0
            for code in request.form.getlist("code"):
                ids, bad = typed_ids(request.form.get(f"typed:{code}", ""))
                for b in bad:
                    flash(f"{code}: “{b}” has no Wikidata ID in it.")
                linked += bool(link_all(http, code, request.form.getlist(f"pick:{code}") + ids))
            flash(f"Linked {linked} book{'s' if linked != 1 else ''}." if linked else "Nothing linked.")
            return redirect(request.form.get("back") or url_for("library"))
        codes = request.args.getlist("code")
        if not codes:
            flash("No books selected.")
            return redirect(url_for("library"))
        return render_template("wikipedia_batch.html", entries=works.review(conn(), http, codes),
                               more=max(0, len(codes) - works.MAX_BOOKS),
                               back=request.args.get("back") or url_for("library"))

    @app.post("/book/<code>/synopsis")
    def book_synopsis(code):
        """Write or change the synopsis in the edition's language, from the book page."""
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        with conn():
            catalogue.set_synopsis(conn(), book["work_id"], book["language"], request.form.get("synopsis"))
        flash("Synopsis saved.")
        return back_to_book(code)

    # Book pages remember the list they were opened from (as query parameters), so the
    # arrows move through that same list: the library with its sort and filters, a box set
    # in set order, or one of a person's lists (books, translated, illustrated).
    LIST_KEYS = ("sort", *catalogue.LIST_FILTERS)

    def book_list() -> tuple[list[str], dict, str, str]:
        """(copy codes in order, the context to keep in links, where 'back' goes, its name)."""
        args = request.args
        if args.get("set"):
            box = catalogue.load_set(conn(), args["set"])
            if box:
                return ([b["copy_code"] for b in box["books"]], {"set": box["set_code"]},
                        url_for("set_page", code=box["set_code"]), box["title"])
        if args.get("person", "").isdigit():
            person = people.page(conn(), int(args["person"]))
            role = args.get("role", "author")
            if person:
                return ([b["copy_code"] for b in person["books"].get(role, [])],
                        {"person": person["contributor_id"], "role": role},
                        url_for("person_page", contributor_id=person["contributor_id"]), person["name"])
        context = {k: args[k] for k in LIST_KEYS if args.get(k)}
        filters = {k: v for k, v in context.items() if k != "sort"}
        books = catalogue.list_books(conn(), sort=context.get("sort", "recent"), **filters)
        name = filters.get("series") or filters.get("author") or filters.get("location") or filters.get("place") or \
            SHOW_LABELS.get(filters.get("show")) or \
            (f"“{filters['q']}”" if filters.get("q") else "Library")
        return [b["copy_code"] for b in books], context, url_for("library", **context), name

    def book_neighbours(code: str) -> dict:
        codes, context, back, name = book_list()
        if code not in codes:             # opened from elsewhere, or no longer in that list
            return {"context": {}, "back": url_for("library"), "name": "Library"}
        i = codes.index(code)
        link = lambda c: url_for("book_page", code=c, **context) if c else None
        return {"prev": link(codes[i - 1] if i > 0 else None),
                "next": link(codes[i + 1] if i + 1 < len(codes) else None),
                "position": i + 1, "total": len(codes), "context": context, "back": back, "name": name}

    @app.post("/book/<code>/read-all")
    def book_read_all(code):
        """Give the other copies of the same book this copy's read state."""
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        chosen = set(request.form.getlist("other"))
        for other in catalogue.same_book(conn(), code):
            if other["copy_code"] in chosen:
                catalogue.set_read(conn(), other["copy_code"], book["read"])
        return back_to_book(code)

    @app.post("/book/<code>/read")
    def book_read(code):
        """The Read toggle on a book page: changes only that flag, then back to the same page."""
        if not catalogue.set_read(conn(), code, request.form.get("read") == "1"):
            abort(404)
        back = request.form.get("back", "")
        return redirect(back if back.startswith(f"/book/{code}") else url_for("book_page", code=code))

    @app.post("/book/<code>/collectible")
    def book_collectible(code):
        """The Collectible tick box on a book page: changes only that flag, then back to the same page."""
        if not catalogue.set_collectible(conn(), code, request.form.get("collectible") == "1"):
            abort(404)
        return back_to_book(code)

    @app.route("/book/<code>/edit", methods=["GET", "POST"])
    def edit(code):
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        if request.method == "GET":
            if book["set_code"]:
                book["set_code"] = f"{book['set_code']} · {book['set_title']}"
            return render_review(book, editing=code)
        new = form_to_book(request.form)
        warn_bad_isbn(new)
        if not new.title.strip():
            flash("A title is required.")
            return render_review(request.form.to_dict(), editing=code), 400
        if new.set_code and catalogue.find_set(conn(), new.set_code) is None:
            flash(f"No box set called '{new.set_code}', so the book was not put in one.")
        try:
            catalogue.update_book(conn(), paths, code, new, uploads_from_request(),
                                  share_isbn=bool(request.form.get("share_isbn")),
                                  separate=bool(request.form.get("separate")))
        except ValueError as e:
            taken = isinstance(e, catalogue.SharedIsbn)
            flash(f"Not saved. {e}" + (" If this really is a different edition with the same ISBN, "
                                       "tick the box below the ISBN and save again." if taken else ""))
            return render_review({**request.form.to_dict(), **{n: getattr(new, n) for n in LIST_FIELDS},
                                  "photos": book["photos"]},
                                 editing=code, isbn_taken=taken, separate=request.form.get("separate")), 400
        flash("Changes saved.")
        return redirect(url_for("book_page", code=code))

    @app.post("/book/<code>/delete")
    def delete(code):
        """To the recycle bin, not gone yet."""
        try:
            title = trash.move(conn(), code)
        except KeyError:
            abort(404)
        flash(Markup("Moved “{}” to the <a href=\"{}\">recycle bin</a>. You can restore it for {} days.")
              .format(title, url_for("recycle_bin"), trash.KEEP_DAYS))
        return redirect(url_for("library"))

    def for_each(action, codes: list[str]) -> list[str]:
        """Move or restore several books. Returns their titles; ones already gone are skipped."""
        titles = []
        for code in dict.fromkeys(codes):
            try:
                titles.append(action(conn(), code))
            except KeyError:                         # another tab or device got there first
                pass
        return titles

    @app.post("/delete-selected")
    def delete_selected():
        """The books ticked in the library, to the recycle bin."""
        titles = for_each(trash.move, request.form.getlist("code"))
        if titles:
            flash(Markup("Moved {} to the <a href=\"{}\">recycle bin</a>. You can restore {} for {} days.")
                  .format(f"“{titles[0]}”" if len(titles) == 1 else f"{len(titles)} books", url_for("recycle_bin"),
                          "it" if len(titles) == 1 else "them", trash.KEEP_DAYS))
        else:
            flash("No books selected.")
        back = request.form.get("back", "")
        return redirect(back if back == "/" or back.startswith("/?") else url_for("library"))

    @app.get("/bin")
    def recycle_bin():
        trash.purge_expired(conn(), paths)
        return render_template("bin.html", items=trash.items(conn()), sets=trash.sets(conn()), keep_days=trash.KEEP_DAYS)

    @app.post("/bin/<code>/restore")
    def bin_restore(code):
        try:
            title = trash.restore(conn(), code)
        except KeyError:
            abort(404)
        flash(f"Restored “{title}”.")
        return redirect(url_for("book_page", code=code))

    @app.post("/bin/set/<code>/restore")
    def bin_restore_set(code):
        try:
            title = trash.restore_set(conn(), code)
        except KeyError:
            abort(404)
        flash(f"Restored the box set “{title}”.")
        return redirect(url_for("set_page", code=code))

    def how_many(books: int, sets: int) -> str:
        """'2 books and 1 box set', leaving out what there is none of."""
        return " and ".join(f"{n} {what}{'s' if n != 1 else ''}" for n, what in ((books, "book"), (sets, "box set")) if n)

    @app.post("/bin/restore")
    def bin_restore_all():
        """Every book and box set that the page showed."""
        sets = len(for_each(trash.restore_set, request.form.getlist("set")))
        books = len(for_each(trash.restore, request.form.getlist("code")))
        flash(f"Restored {how_many(books, sets)}." if books or sets else "Nothing to restore.")
        return redirect(url_for("library") if books or sets else url_for("recycle_bin"))

    @app.post("/bin/delete")
    def bin_delete():
        """For good: the books and box sets listed in the form (one, or all that the page showed)."""
        books = trash.purge(conn(), paths, request.form.getlist("code"))
        sets = trash.purge_sets(conn(), paths, request.form.getlist("set"))
        flash(f"Deleted {how_many(books, sets)} for good." if books or sets else "Nothing to delete.")
        return redirect(url_for("recycle_bin"))

    # ------------------------------------------------------------ wishlist

    def text_of(form, name: str) -> str | None:
        return form.get(name, "").strip() or None

    def price_of(form, name: str) -> float | None:
        text = text_of(form, name)
        if text is None:
            return None
        try:
            price = float(text.lstrip("£€$ ").replace(",", "."))
            if 0 <= price < 1e9:                 # also refuses 'nan' and 'inf'
                return price
        except ValueError:
            pass
        flash(f"'{text}' is not a price, so it was not saved.")
        return None

    def date_of(form, name: str) -> str | None:
        text = text_of(form, name)
        try:
            return date.fromisoformat(text).isoformat() if text else None
        except ValueError:
            flash(f"'{text}' is not a date, so it was not saved.")
            return None

    def one_of(form, name: str, allowed, default=None):
        return form.get(name) if form.get(name) in allowed else default

    def form_to_wish(form) -> wishlist.WishInput:
        data = {n: text_of(form, n) for n in wishlist.WISH_FIELDS}
        for name in wishlist.LISTS:
            data[name] = [line.strip() for line in form.get(name, "").splitlines() if line.strip()]
        year = data["publication_year"] or ""
        data.update(title=data["title"] or "", exact=form.get("exact") == "1", is_set=form.get("is_set") == "1",
                    isbn13=clean_isbn(data["isbn13"] or ""),
                    publication_year=int(year) if year.isdecimal() and len(year) < 5 else None,
                    format=one_of(form, "format", FORMATS),
                    status=one_of(form, "status", wishlist.STATUSES, "wanted"),
                    priority=one_of(form, "priority", wishlist.PRIORITIES, "normal"),
                    max_price=price_of(form, "max_price"), currency=data["currency"] or "GBP")
        return wishlist.WishInput(**data)

    def find_wish(code: str) -> dict:
        return wishlist.load_wish(conn(), code) or abort(404)

    def render_wish_form(wish: dict, editing: str | None = None, notes=()):
        return render_template("wish_form.html", wish=wish, editing=editing, notes=notes, formats=FORMATS,
                               priorities=wishlist.PRIORITIES, statuses=wishlist.STATUSES, hints=suggestions())

    @app.get("/wishlist")
    def wishlist_page():
        q = request.args.get("q", "").strip() or None
        shop_id = request.args.get("shop", type=int) if g.can_edit else None
        return render_template("wishlist.html", q=q,
                               shop=wishlist.get_shop(conn(), shop_id) if shop_id is not None else None,
                               wishes=wishlist.list_wishes(conn(), q, shop_id, visitor=not g.can_edit),
                               total=conn().execute("SELECT count(*) FROM wish").fetchone()[0])

    @app.get("/wishlist/<code>")
    def wish_page(code):
        wish = find_wish(code)
        if not g.can_edit:
            return render_template("wish.html", wish=wishlist.public(wish))
        return render_template("wish.html", wish=wish, conditions=CONDITIONS, hints=suggestions(),
                               today=date.today().isoformat(), offer={})

    def isbn_notes(isbn13: str | None, but: str | None = None) -> list[str]:
        """Whether a wished-for ISBN is already in the library or on the wishlist."""
        notes = []
        for e in catalogue.editions_with_isbn(conn(), isbn13):
            if e["copies"]:
                notes.append(f"You already have a book with this ISBN: {e['title']} ({', '.join(e['copies'])}).")
        for s in catalogue.sets_with_isbn(conn(), isbn13):
            notes.append(f"You already have a box set with this ISBN: {s['title']} ({s['set_code']}).")
        for w in wishlist.with_isbn(conn(), isbn13, but):
            notes.append(f"This ISBN is already on your wishlist: {w['title']} ({w['wish_code']}).")
        return notes

    @app.route("/wishlist/add", methods=["GET", "POST"])
    def wish_add():
        """The empty form; the form filled in from an ISBN ("Look up"); or saving it."""
        if request.method == "GET":
            return render_wish_form({"exact": True})
        if "find" in request.form:
            typed, notes = request.form.get("find_isbn", "").strip(), []
            start = {"exact": True, "is_set": request.form.get("is_set") == "1"}
            code = clean_isbn(typed)
            if not code:
                notes.append(f"'{typed}' is not a valid ISBN." if typed else "Type the ISBN to look up.")
                return render_wish_form(start, notes=notes), 400
            result = lookup(conn(), code, client=app.config["LOOKUP_CLIENT"],
                            nls_isbn=app.config["NLS"].by_isbn, porbase_isbn=app.config["PORBASE"].by_isbn)
            notes.append(f"Filled in from {source_names(result.found_in)}. Please check." if result.found_in
                         else "No details found for this ISBN. Please fill in the form.")
            found = {n: v for n, v in result.values.items() if n in wishlist.WISH_FIELDS}
            return render_wish_form({**found, **start, "isbn13": code}, notes=notes + isbn_notes(code))
        return save_the_wish(None)

    def save_the_wish(code: str | None):
        wish = form_to_wish(request.form)
        warn_bad_isbn(wish)
        cover = uploads_from_request(("cover",)).get("cover")
        try:
            new = wishlist.save_wish(conn(), paths, wish, cover.data if cover else None, code)
        except ValueError as e:                  # no title, or not a picture
            flash(f"Not saved. {e}")
            return render_wish_form({**vars(wish), "photo": find_wish(code)["photo"] if code else None}, code), 400
        flash("Changes saved." if code else "Added to the wishlist. Now you can say where to get it.")
        if not code:
            for note in isbn_notes(wish.isbn13, new):
                flash(note)
        return redirect(url_for("wish_page", code=new))

    @app.route("/wishlist/<code>/edit", methods=["GET", "POST"])
    def wish_edit(code):
        wish = find_wish(code)
        return render_wish_form(wish, code) if request.method == "GET" else save_the_wish(code)

    @app.post("/wishlist/<code>/delete")
    def wish_delete(code):
        find_wish(code)
        flash(f"Took “{wishlist.delete_wish(conn(), paths, code)}” off the wishlist.")
        return redirect(url_for("wishlist_page"))

    @app.post("/wishlist/<code>/offer")
    def offer_add(code):
        find_wish(code)
        return save_the_offer(code, None)

    def save_the_offer(code: str, offer_id: int | None):
        form = request.form
        online = form.get("online") == "1"
        offer = wishlist.OfferInput(
            **{n: text_of(form, n) for n in ("shop", "address", "hold_name", "note")},
            url=text_of(form, "url") if online else None, price=price_of(form, "price"),
            currency=text_of(form, "currency") or "GBP", seen_on=date_of(form, "seen_on"),
            condition=one_of(form, "condition", CONDITIONS), on_hold=form.get("on_hold") == "on",
            hold_until=date_of(form, "hold_until"))
        photo = uploads_from_request(("copy",)).get("copy")
        try:
            if online and not offer.url:
                raise ValueError(f"Paste the link to the {'box set' if find_wish(code)['is_set'] else 'book'}'s own page in the shop.")
            wishlist.save_offer(conn(), paths, code, offer, photo.data if photo else None, offer_id)
        except ValueError as e:
            flash(f"Not saved. {e}")
            return render_template("offer.html", wish=find_wish(code), offer={**vars(offer), "offer_id": offer_id},
                                   online=online, conditions=CONDITIONS, hints=suggestions(),
                                   today=date.today().isoformat()), 400
        flash("Changes saved." if offer_id else "Added.")
        return redirect(url_for("wish_page", code=code))

    @app.route("/wishlist/<code>/offer/<int:offer_id>", methods=["GET", "POST"])
    def offer_edit(code, offer_id):
        wish = find_wish(code)
        offer = next((o for o in wish["offers"] if o["offer_id"] == offer_id), None) or abort(404)
        if request.method == "POST":
            return save_the_offer(code, offer_id)
        return render_template("offer.html", wish=wish, offer=offer, online=bool(offer["url"]),
                               conditions=CONDITIONS, hints=suggestions(), today=date.today().isoformat())

    @app.post("/wishlist/<code>/offer/<int:offer_id>/delete")
    def offer_delete(code, offer_id):
        try:
            wishlist.delete_offer(conn(), paths, code, offer_id)
        except KeyError:
            abort(404)
        flash("Removed.")
        return redirect(url_for("wish_page", code=code))

    @app.get("/shops")
    def shops_page():
        return render_template("shops.html", shops=wishlist.list_shops(conn()))

    @app.route("/shops/<int:shop_id>/edit", methods=["GET", "POST"])
    def shop_edit(shop_id):
        shop = wishlist.get_shop(conn(), shop_id) or abort(404)
        if request.method == "GET":
            return render_template("shop_edit.html", shop=shop)
        new = {n: text_of(request.form, n) for n in ("name", "address", "notes")}
        try:
            wishlist.update_shop(conn(), shop_id, **new)
        except ValueError as e:
            flash(f"Not saved. {e}")
            return render_template("shop_edit.html", shop={**shop, **new}), 400
        flash("Changes saved.")
        return redirect(url_for("shops_page"))

    @app.post("/shops/<int:shop_id>/delete")
    def shop_delete(shop_id):
        try:
            wishlist.delete_shop(conn(), shop_id)
            flash("Shop deleted.")
        except ValueError as e:
            flash(str(e))
        return redirect(url_for("shops_page"))

    # ------------------------------------------------------------ portable mode

    if portable is not None:
        install_portable(app, portable, paths)
    install_login(app, paths, needed=portable is None)

    return app


# ---------------------------------------------------------------- admin login

LOGIN_COOKIE = "shelfmark_login"
# The pages for browsing. Everything else needs the login, when there is one: a page added
# later is protected until it is listed here. Only reading them is open (GET), never a form.
OPEN_PAGES = {"library", "book_page", "series_index", "authors_index", "person_page", "person_find",
              "sets_index", "set_page", "image", "export_page", "export_download", "static",
              "wishlist_page", "wish_page"}      # these two show visitors only wishlist.public


def install_login(app: Flask, paths, needed: bool) -> None:
    """Changes only for whoever signed in with the admin password (core/login.py).

    Without a password set, everyone may make changes, as before. Never needed in portable
    mode, which has its own access code. Templates get can_edit, to leave out the buttons
    that would only lead to the sign-in page, and signed_in, for Sign out.
    """
    attempts = login.Attempts()

    def give_cookie(response, settings: dict):
        # Lax: not sent with forms on other websites, so they can't make changes here.
        response.set_cookie(LOGIN_COOKIE, login.new_token(settings), max_age=login.MAX_AGE,
                            httponly=True, samesite="Lax", secure=request.is_secure)
        return response

    def local_path(target: str | None) -> str:
        """Where to go after signing in: a page here, never another website."""
        target = (target or "").rstrip("?")
        if re.fullmatch(r"/(?![/\\])[^\x00-\x20\\]*", target):
            return target
        return url_for("library")

    def sign_in_page(status: int = 200, **extra):
        return render_template("login.html", broken=g.login_broken, **extra), status

    @app.before_request
    def login_guard():
        g.login, g.login_broken, g.login_age = None, False, None
        try:
            g.login = login.load(paths) if needed else None
        except login.LoginBroken:
            g.login_broken = True
        if g.login:
            g.login_age = login.token_age(g.login, request.cookies.get(LOGIN_COOKIE, ""))
        g.can_edit = g.login_age is not None or not (g.login or g.login_broken)
        reading = request.method in ("GET", "HEAD")
        if (g.can_edit or request.endpoint in (None, "sign_in", "sign_out")
                or (reading and request.endpoint in OPEN_PAGES)):
            return None
        if reading:
            return redirect(url_for("sign_in", next=request.full_path.rstrip("?")))
        came_from = urlsplit(request.referrer or "")
        back = f"{came_from.path}?{came_from.query}".rstrip("?") if came_from.netloc == request.host else None
        return sign_in_page(401, unsaved=True, next=local_path(back))

    @app.after_request
    def login_renew(response):
        """A device in use stays signed in. Not when this response signs it in or out."""
        age = g.get("login_age")                 # None: not signed in, so never given a cookie here
        if age is not None and age > login.RENEW_AFTER and request.endpoint not in ("sign_in", "sign_out"):
            give_cookie(response, g.login)
        return response

    @app.context_processor
    def login_context():
        return {"can_edit": g.get("can_edit", False), "signed_in": g.get("login_age") is not None}

    @app.route("/login", methods=["GET", "POST"])
    def sign_in():
        target = local_path(request.values.get("next"))
        if g.can_edit:
            return redirect(target)
        if request.method == "GET" or g.login_broken:
            return sign_in_page(next=target)
        password = request.form.get("password", "")
        right, wait = attempts.check(request.remote_addr or "", lambda: login.password_ok(g.login, password))
        if right:
            return give_cookie(redirect(target), g.login)
        if wait:
            minutes = -(-wait // 60)
            pause = f"{wait} seconds" if wait < 60 else f"{minutes} minute{'s' if minutes != 1 else ''}"
            return sign_in_page(429, next=target, error=f"Too many wrong passwords. Wait {pause}, then try again.")
        return sign_in_page(401, next=target, error="That password isn't right.")

    @app.post("/logout")
    def sign_out():
        response = redirect(url_for("library"))
        if g.login_age is not None:
            response.delete_cookie(LOGIN_COOKIE, httponly=True, samesite="Lax", secure=request.is_secure)
        return response


# ---------------------------------------------------------------- portable mode

ACCESS_COOKIE = "shelfmark_access"
LOCAL_ADDRESSES = {"127.0.0.1", "::1"}


def install_portable(app: Flask, portable, paths) -> None:
    """Who may use a shelfmark running from a drive, and its start and stop pages.

    - The laptop itself (requests from localhost) may do everything.
    - Another device needs the access code: scanning the QR code on the start page
      opens /join?code=..., which stores it in a cookie. Anyone else on the network
      gets a page saying to scan the code.
    - Forms are only accepted from shelfmark's own pages (the Origin header), and only
      under its own addresses (the Host header), so a web page elsewhere cannot use the
      laptop's browser to change the catalogue.
    - The start page, the email setting and Stop are for the laptop only.
    """
    import threading

    import segno

    from shelfmark.core import portable as portable_tools

    def is_local() -> bool:
        return request.remote_addr in LOCAL_ADDRESSES

    def known_host() -> bool:
        host = request.host.rsplit(":", 1)[0].strip("[]").lower() if request.host else ""
        names = {"localhost", "127.0.0.1", "::1", portable.hostname.lower(), f"{portable.hostname.lower()}.local"}
        if portable.lan_address:
            names.add(portable.lan_address)
        return host in names

    @app.before_request
    def portable_guard():
        if not known_host():
            abort(403)
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
                abort(403)
        if is_local() or request.endpoint in ("portable_join", "static"):
            return None
        if secrets.compare_digest(request.cookies.get(ACCESS_COOKIE, ""), portable.access_code):
            return None
        return render_template("portable_locked.html", wrong=False), 403

    @app.context_processor
    def portable_context():
        return {"portable_local": is_local()}

    def local_only():
        if not is_local():
            abort(403)

    @app.get("/join")
    def portable_join():
        code = request.args.get("code", "")
        if not secrets.compare_digest(code, portable.access_code):
            return render_template("portable_locked.html", wrong=True), 403
        response = redirect(url_for("library"))
        response.set_cookie(ACCESS_COOKIE, portable.access_code, max_age=365 * 24 * 3600,
                            httponly=True, samesite="Lax")
        return response

    @app.get("/start")
    def portable_start():
        local_only()
        qr = segno.make(portable.phone_url, error="m").svg_inline(scale=6, border=2) if portable.phone_url else None
        settings = portable_tools.load_settings(paths)
        return render_template("portable_start.html", portable=portable, qr=qr,
                               contact=settings.get("contact", ""),
                               address=f"http://{portable.lan_address}:{portable.port}" if portable.lan_address else None)

    @app.post("/start/contact")
    def portable_contact():
        local_only()
        contact = request.form.get("contact", "").strip()
        if contact and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact):
            flash("That doesn't look like an email address.")
            return redirect(url_for("portable_start"))
        settings = portable_tools.load_settings(paths)
        settings["contact"] = contact
        portable_tools.save_settings(paths, settings)
        if contact:
            os.environ["SHELFMARK_CONTACT"] = contact
        else:
            os.environ.pop("SHELFMARK_CONTACT", None)
        if app.config["WIKI_CLIENT"] is not None and app.config["WIKI_CLIENT"] != "real":
            app.config["WIKI_CLIENT"] = "real"          # made again with the new address
        flash("Email saved." if contact else "Email removed.")
        return redirect(url_for("portable_start"))

    @app.post("/stop")
    def portable_stop():
        local_only()
        if callable(portable.stop):
            threading.Timer(0.8, portable.stop).start()   # after this page has been sent
        return render_template("portable_stopped.html")
