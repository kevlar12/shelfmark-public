"""The web form: add, list, view, edit and delete books.

Adding a book takes two pages:
  1. /add    – photos and (optionally) an ISBN. The server reads the barcode,
               looks the ISBN up, and keeps the photos in a pending folder.
  2. /save   – the review form, pre-filled. Saving moves everything into the catalogue.
Routes stay thin: the work is done in shelfmark.core.
"""

from __future__ import annotations

import json
import secrets
import shutil
import time
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, send_from_directory, url_for

from shelfmark.config import get_paths
from shelfmark.core import catalogue, db, isbn as isbn_tools
from shelfmark.core.barcode import decode
from shelfmark.core.lookup import lookup
from shelfmark.core.photos import VIEWS, open_upright, prepare

REQUIRED_VIEWS = ("front", "back")
PENDING_MAX_AGE = 24 * 3600      # seconds; unfinished additions are cleared after a day

CONDITIONS = ["fine", "very_good", "good", "fair", "poor"]
FORMATS = ["paperback", "trade_paperback", "mass_market", "hardback", "other"]
STATUSES = ["owned", "lent", "gone"]
LIST_FIELDS = ("authors", "translators")
INT_FIELDS = ("first_published_year", "publication_year", "pages")
LABELS = {"isbn13": "ISBN", "very_good": "Very good", "mass_market": "Mass-market paperback",
          "trade_paperback": "Trade paperback"}
VIEW_LABELS = {"imprint": "Imprint page", "barcode": "Barcode close-up"}


def create_app(data_dir: str | Path | None = None, lookup_client=None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(16),        # only used for flash messages
        MAX_CONTENT_LENGTH=150 * 1024 * 1024,    # five photos from a good camera
        LOOKUP_CLIENT=lookup_client,             # tests pass a fake one
    )
    paths = get_paths(data_dir)
    paths.ensure_folders()
    pending_root = paths.cache / "pending"
    pending_root.mkdir(exist_ok=True)
    with db.connect(paths.db) as conn:
        db.migrate(conn)
        with conn:
            catalogue.prune_orphans(conn)     # clear leftovers from older versions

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
            "locations": q("SELECT DISTINCT location FROM copy ORDER BY location"),
            "publishers": q("SELECT DISTINCT publisher FROM edition ORDER BY publisher"),
            "people": q("SELECT DISTINCT name FROM contributor ORDER BY name"),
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
            elif name == "signed":
                data[name] = form.get("signed") == "on"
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
                if value is not None or name not in ("status", "series_kind", "isbn_method", "currency"):
                    data[name] = value
        data["title"] = data.get("title") or ""
        data["isbn13"] = clean_isbn(form.get("isbn13", "")) if data.get("isbn13") else None
        return catalogue.BookInput(**data)

    def warn_bad_isbn(book: catalogue.BookInput) -> None:
        typed = request.form.get("isbn13", "").strip()
        if typed and not book.isbn13:
            flash(f"'{typed}' is not a valid ISBN, so it was not saved.")

    def uploads_from_request() -> dict[str, catalogue.Upload]:
        """Each photo slot has two inputs: '<view>' (camera) and '<view>_file' (gallery or file)."""
        out = {}
        for view in VIEWS:
            for field in (view, f"{view}_file"):
                f = request.files.get(field)
                if f and f.filename:
                    out[view] = catalogue.Upload(f.read(), f.filename)
                    break
        return out

    def render_review(book: dict, **extra):
        return render_template("review.html", book=book, conditions=CONDITIONS, formats=FORMATS,
                               statuses=STATUSES, views=VIEWS, hints=suggestions(), **extra)

    # ------------------------------------------------------------ pages

    @app.get("/")
    def library():
        filters = {k: request.args.get(k, "").strip() or None for k in ("q", "author", "series", "location")}
        sort = request.args.get("sort", "recent")
        books = catalogue.list_books(conn(), sort=sort, **filters)
        total = conn().execute("SELECT count(*) FROM copy").fetchone()[0]
        # For each active filter, the address of this page without it (the ✕ on its label).
        remove = {key: url_for("library", sort=sort, **{k: v for k, v in filters.items() if v and k != key})
                  for key, value in filters.items() if value}
        return render_template("library.html", books=books, total=total, filters=filters,
                               remove=remove, sort=sort, sorts=list(catalogue.SORTS))

    @app.get("/series")
    def series_index():
        return render_template("series.html", series=catalogue.list_series(conn()))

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
                kept = catalogue.edit_series(conn(), series_id, name, request.form.get("kind", series["kind"]))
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
            change = catalogue.BatchChange(
                location=f("location"), status=f("status"), acquired_from=f("acquired_from"),
                publisher=f("publisher"), series_name=f("series_name"),
                series_kind=request.form.get("series_kind", "narrative"),
                remove_from_series=request.form.get("remove_from_series") == "1")
            if change.is_empty():
                flash("Nothing to change: every field was left empty.")
            else:
                n = catalogue.batch_update(conn(), [b["copy_code"] for b in books], change)
                flash(f"Changed {n} book{'s' if n != 1 else ''}.")
                return redirect(request.form.get("back") or url_for("library"))
        return render_template("batch.html", books=books, hints=suggestions(),
                               back=request.values.get("back") or url_for("library"),
                               statuses=catalogue.BATCH_STATUSES)

    @app.get("/authors")
    def authors_index():
        return render_template("authors.html", authors=catalogue.list_authors(conn()))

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
        return send_from_directory(paths.images, name)

    @app.get("/pending/<token>/<view>")
    def pending_preview(token, view):
        if not token.isalnum() or view not in VIEWS:
            abort(404)
        return send_from_directory(pending_root / token, f"{view}.jpg")

    @app.route("/add", methods=["GET", "POST"])
    def add():
        if request.method == "GET":
            return render_template("add.html", views=VIEWS, required=REQUIRED_VIEWS)

        clear_old_pending()
        uploads = uploads_from_request()
        missing = [v for v in REQUIRED_VIEWS if v not in uploads]
        if missing:
            flash(f"Please add a photo of the {' and '.join(missing)}.")
            return render_template("add.html", views=VIEWS, required=REQUIRED_VIEWS), 400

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

        if code:
            book["isbn13"] = code
            result = lookup(conn(), code, client=app.config["LOOKUP_CLIENT"])
            book.update(result.values)
            sources = result.sources
            if result.found_in:
                notes.append("Pre-filled from " + " and ".join(result.found_in) + ". Please check.")
            else:
                notes.append("No details found for this ISBN. Please fill in the form.")
            notes += [f"Lookup problem: {e}" for e in result.errors]

        return render_review(book, token=token, pending=[v for v in VIEWS if v in uploads], notes=notes,
                             looked_up=json.dumps({"values": book, "sources": sources}))

    @app.post("/save")
    def save():
        token = request.form.get("token", "")
        folder = pending_root / token
        if not token.isalnum() or not folder.is_dir():
            flash("Those photos have expired. Please start again.")
            return redirect(url_for("add"))
        book = form_to_book(request.form)
        warn_bad_isbn(book)
        if not book.title.strip():
            flash("A title is required.")
            return render_review(request.form.to_dict(), token=token,
                                 pending=[v for v in VIEWS if (folder / f"{v}.jpg").exists()],
                                 looked_up=request.form.get("looked_up", "{}")), 400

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
        code = catalogue.save_book(conn(), paths, book, uploads, sources)
        shutil.rmtree(folder, ignore_errors=True)
        flash(f"Saved as {code}.")
        return redirect(url_for("book_page", code=code))

    @app.get("/book/<code>")
    def book_page(code):
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        return render_template("book.html", book=book, views=VIEWS)

    @app.route("/book/<code>/edit", methods=["GET", "POST"])
    def edit(code):
        book = catalogue.load_book(conn(), code)
        if book is None:
            abort(404)
        if request.method == "GET":
            return render_review(book, editing=code)
        new = form_to_book(request.form)
        warn_bad_isbn(new)
        if not new.title.strip():
            flash("A title is required.")
            return render_review(request.form.to_dict(), editing=code), 400
        catalogue.update_book(conn(), paths, code, new, uploads_from_request())
        flash("Changes saved.")
        return redirect(url_for("book_page", code=code))

    @app.post("/book/<code>/delete")
    def delete(code):
        catalogue.delete_book(conn(), paths, code)
        flash(f"Deleted {code}.")
        return redirect(url_for("library"))

    return app
