"""Scan tests on small generated 'photos' with real barcodes drawn on them."""

import shutil
import time

import pytest
import zxingcpp
from PIL import Image

from shelfmark.core.scan import group_books, scan_file, scan_folder

FMT = zxingcpp.BarcodeFormat


def barcode(text, fmt, scale=3):
    view = memoryview(zxingcpp.create_barcode(text, fmt).to_image(scale=scale, add_quiet_zones=False))
    return Image.frombytes("L", (view.shape[1], view.shape[0]), bytes(view)).convert("RGB")


def photo(*codes, size=(1200, 1600), addon=None):
    img = Image.new("RGB", size, (235, 230, 215))
    x, y = 150, 1100
    for c in codes:
        img.paste((255, 255, 255), (x - 40, y - 40, x + c.width + 40, y + c.height + 40))
        img.paste(c, (x, y))
        x += c.width + 120
    if addon:
        main = codes[0]
        img.paste((255, 255, 255), (150 + main.width, y - 40, 150 + main.width + addon.width + 80, y + main.height + 40))
        img.paste(addon, (150 + main.width + 27, y + main.height - addon.height))
    return img


def save(img, path, taken=None, orientation=None):
    exif = Image.Exif()
    if taken:
        exif[0x8769] = {36867: taken}
    if orientation:
        exif[274] = orientation
    img.save(path, exif=exif.tobytes())
    return path


def test_isbn_found(tmp_path):
    r = scan_file(save(photo(barcode("9780575094185", FMT.EAN13)), tmp_path / "b.jpg", "2026:12:18 10:00:00"))
    assert r.status == "isbn" and r.isbn13 == "9780575094185"
    assert r.time_source == "exif"


def test_front_has_no_barcode(tmp_path):
    assert scan_file(save(photo(), tmp_path / "f.jpg")).status == "no_barcode"


def test_exif_orientation_is_applied(tmp_path):
    sideways = photo(barcode("9780099518471", FMT.EAN13)).rotate(90, expand=True)
    r = scan_file(save(sideways, tmp_path / "s.jpg", orientation=6))
    assert r.isbn13 == "9780099518471"
    assert any("orientation 6" in n for n in r.notes)


def test_upc_is_not_isbn(tmp_path):
    r = scan_file(save(photo(barcode("070999023458", FMT.UPCA)), tmp_path / "u.jpg"))
    assert r.status == "not_isbn"
    assert any("UPC-A" in n for n in r.notes)


def test_price_addon_reported(tmp_path):
    img = photo(barcode("9780141439518", FMT.EAN13), addon=barcode("51299", FMT.EAN5))
    r = scan_file(save(img, tmp_path / "a.jpg"))
    assert r.isbn13 == "9780141439518"
    assert any("12.99" in n for n in r.notes)


def test_isbn_plus_sticker(tmp_path):
    img = photo(barcode("9780007525546", FMT.EAN13), barcode("GLA-0042137", FMT.Code128))
    r = scan_file(save(img, tmp_path / "l.jpg"))
    assert r.status == "isbn"
    assert any("Code 128" in n for n in r.notes)


def test_two_books_in_one_photo(tmp_path):
    img = photo(barcode("9780575094185", FMT.EAN13), barcode("9780141439518", FMT.EAN13), size=(1800, 1600))
    assert scan_file(save(img, tmp_path / "two.jpg")).status == "multiple_isbn"


def test_bad_files(tmp_path):
    (tmp_path / "broken.jpg").write_bytes(b"\xff\xd8\xff not really a jpeg")
    (tmp_path / "notes.txt").write_text("hello")
    assert scan_file(tmp_path / "broken.jpg").status == "unreadable"
    assert scan_file(tmp_path / "notes.txt").status == "not_image"


def test_low_resolution_flagged(tmp_path):
    r = scan_file(save(photo(size=(500, 700)), tmp_path / "small.jpg"))
    assert any("low resolution" in n for n in r.notes)


def test_duplicate_is_the_later_copy(tmp_path):
    original = save(photo(barcode("9780575094185", FMT.EAN13)), tmp_path / "IMG_2.jpg")
    time.sleep(0.05)
    shutil.copy(original, tmp_path / "IMG_2 copy.jpg")
    by_name = {r.name: r for r in scan_folder(tmp_path)}
    assert by_name["IMG_2.jpg"].status == "isbn"
    assert by_name["IMG_2 copy.jpg"].status == "duplicate"


def test_grouping_pairs_front_and_back(tmp_path):
    save(photo(), tmp_path / "1.jpg", "2026:12:18 10:00:00")
    save(photo(barcode("9780575094185", FMT.EAN13)), tmp_path / "2.jpg", "2026:12:18 10:00:10")
    save(photo(), tmp_path / "3.jpg", "2026:12:18 10:01:00")
    save(photo(), tmp_path / "4.jpg", "2026:12:18 10:01:10")       # book without an ISBN
    groups, warnings = group_books(scan_folder(tmp_path), per_book=2)
    assert [g.verdict for g in groups] == ["ok", "check"]
    assert groups[0].isbn13 == "9780575094185"
    assert not warnings


def test_grouping_warns_on_odd_count_and_missing_exif(tmp_path):
    save(photo(), tmp_path / "1.jpg", "2026:12:18 10:00:00")
    save(photo(barcode("9780575094185", FMT.EAN13)), tmp_path / "2.jpg")   # no EXIF time
    save(photo(), tmp_path / "3.jpg", "2026:12:18 10:01:00")
    _, warnings = group_books(scan_folder(tmp_path), per_book=2)
    assert any("not a multiple" in w for w in warnings)
    assert any("no EXIF capture time" in w for w in warnings)
