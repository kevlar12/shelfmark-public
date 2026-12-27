"""Saving, loading, editing and deleting books, with photos."""

import io

import pytest
from PIL import Image

from shelfmark.config import get_paths
from shelfmark.core import db, trash
from shelfmark.core.catalogue import (BookInput, Upload, book_input_from,
                                      list_books, load_book, save_book, update_book)
from shelfmark.core.photos import prepare


def jpeg(size=(3000, 4000), colour=(200, 120, 40), gps=False, orientation=None):
    """A fake phone photo, optionally with GPS and an orientation tag."""
    exif = Image.Exif()
    exif[0x8769] = {36867: "2026:12:18 10:00:00"}
    if gps:
        exif[0x8825] = {1: "N", 2: (55.0, 51.0, 0.0)}     # GPS IFD: somewhere in Glasgow
    if orientation:
        exif[274] = orientation
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


@pytest.fixture
def env(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    yield conn, paths
    conn.close()


def test_schema_is_at_version_12(env):
    conn, _ = env
    assert db.schema_version(conn) == 12


def test_photo_is_resized_upright_and_stripped(tmp_path):
    p = prepare(jpeg(size=(4000, 3000), gps=True, orientation=6))
    img = Image.open(io.BytesIO(p.jpeg))
    assert max(img.size) == 2000
    assert img.size == (1500, 2000)          # orientation 6 turned it upright
    assert len(img.getexif()) == 0           # no EXIF at all, so no GPS
    assert p.taken_at == "2026-12-18 10:00:00"
    assert max(Image.open(io.BytesIO(p.thumb)).size) == 400


def test_save_and_load(env):
    conn, paths = env
    book = BookInput(title="Consider Phlebas", authors=["Iain M. Banks"], isbn13="9780356521633",
                     publisher="Orbit", publication_year=2024, isbn_method="barcode",
                     story_series="The Culture", story_number="1",
                     condition="very_good", location="Shelf A3", price_paid=10.99)
    code = save_book(conn, paths, book, {"front": Upload(jpeg(), "f.jpg"), "back": Upload(jpeg(), "b.jpg")})
    assert code == "B000001"

    loaded = load_book(conn, code)
    assert loaded["title"] == "Consider Phlebas"
    assert loaded["authors"] == ["Iain M. Banks"]
    assert loaded["story_series"] == "The Culture" and loaded["story_number"] == "1"
    assert loaded["photos"] == {"front": "B000001/front.jpg", "back": "B000001/back.jpg"}
    assert (paths.images / "B000001" / "front.thumb.jpg").exists()
    assert list_books(conn)[0]["front"] == "B000001/front.jpg"


def test_copy_notes_are_not_mixed_with_edition_notes(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="T", notes="my copy has a torn jacket"))
    assert load_book(conn, code)["notes"] == "my copy has a torn jacket"


def test_second_copy_reuses_edition(env):
    conn, paths = env
    book = BookInput(title="Piranesi", authors=["Susanna Clarke"], isbn13="9781526622426")
    save_book(conn, paths, book)
    save_book(conn, paths, book)
    assert conn.execute("SELECT count(*) FROM edition").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM copy").fetchone()[0] == 2


def test_book_without_isbn(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Hyperion", authors=["Dan Simmons"],
                                            edition_statement="The Broken Binding edition"))
    loaded = load_book(conn, code)
    assert loaded["isbn13"] is None
    assert loaded["edition_statement"] == "The Broken Binding edition"


def test_publisher_series_attaches_to_edition(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="The Shadow and the Claw", isbn13="9781473216495",
                                     publisher_series="SF Masterworks"))
    row = conn.execute("SELECT work_id, edition_id FROM series_entry").fetchone()
    assert row["work_id"] is None and row["edition_id"] is not None


def test_typed_fields_are_recorded_as_manual(env):
    conn, paths = env
    save_book(conn, paths, BookInput(title="T", publisher="Orbit"))
    rules = {r["field"]: r["rule"] for r in conn.execute("SELECT field, rule FROM field_provenance")}
    assert rules["title"] == "manual" and rules["publisher"] == "manual"


def test_update_and_replace_photo(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="Gardens of the Moon"), {"back": Upload(jpeg(colour=(0, 0, 0)))})
    data = load_book(conn, code)
    data.update(title="Gardens of the Moon", authors=["Steven Erikson"], location="Shelf B1")
    update_book(conn, paths, code, book_input_from(data), {"back": Upload(jpeg(colour=(255, 255, 255)))})
    loaded = load_book(conn, code)
    assert loaded["authors"] == ["Steven Erikson"] and loaded["location"] == "Shelf B1"
    assert conn.execute("SELECT count(*) FROM image").fetchone()[0] == 1
    pixel = Image.open(paths.images / code / "back.jpg").getpixel((10, 10))
    assert pixel[0] > 200                     # the new, white photo


def test_delete_removes_copy_and_photos(env):
    conn, paths = env
    code = save_book(conn, paths, BookInput(title="T"), {"front": Upload(jpeg())})
    trash.move(conn, code)
    trash.purge(conn, paths, [code])
    assert load_book(conn, code) is None
    assert not (paths.images / code).exists()


def test_title_is_required(env):
    conn, paths = env
    with pytest.raises(ValueError):
        save_book(conn, paths, BookInput(title="  "))
