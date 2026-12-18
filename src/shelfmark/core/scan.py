"""Scan a folder of photos for ISBN barcodes. Read-only: nothing is moved or stored.

Used for the M2 barcode pilot.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from shelfmark.core.barcode import Detection, decode
from shelfmark.core.isbn import describe_addon, isbn13_to_10

try:  # phone photos are often HEIC
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff"}
LOW_RES_PIXELS = 800          # shorter side below this is flagged
EXIF_IFD = 0x8769
TAG_DATETIME_ORIGINAL = 36867
TAG_DATETIME = 306
TAG_ORIENTATION = 274


@dataclass
class FileResult:
    path: Path
    status: str = "no_barcode"
    isbn13: str | None = None
    detections: list[Detection] = field(default_factory=list)
    attempt: str | None = None
    taken_at: datetime | None = None
    time_source: str = "file"
    width: int | None = None
    height: int | None = None
    sha256: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def has_barcode(self) -> bool:
        return self.status in ("isbn", "not_isbn", "multiple_isbn")


@dataclass
class BookGroup:
    number: int
    files: list[FileResult]
    verdict: str           # ok, check
    isbn13: str | None
    message: str


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _capture_time(img: Image.Image, path: Path) -> tuple[datetime, str]:
    exif = img.getexif()
    raw = exif.get_ifd(EXIF_IFD).get(TAG_DATETIME_ORIGINAL) or exif.get(TAG_DATETIME)
    if raw:
        try:
            return datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S"), "exif"
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime), "file"


def scan_file(path: Path) -> FileResult:
    result = FileResult(path=path)
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        result.status = "not_image"
        result.notes.append(f"skipped: '{path.suffix or 'no extension'}' is not a photo type")
        return result

    result.sha256 = _sha256(path)
    try:
        with Image.open(path) as opened:
            opened.load()
            result.taken_at, result.time_source = _capture_time(opened, path)
            orientation = opened.getexif().get(TAG_ORIENTATION, 1)
            img = ImageOps.exif_transpose(opened)
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        result.status = "unreadable"
        result.notes.append(f"cannot open image: {exc.__class__.__name__}")
        result.taken_at = datetime.fromtimestamp(path.stat().st_mtime)
        return result

    result.width, result.height = img.size
    if orientation not in (None, 1):
        result.notes.append(f"EXIF orientation {orientation} applied")
    if result.time_source == "file":
        result.notes.append("no EXIF capture time; order uses the file's date")
    if min(img.size) < LOW_RES_PIXELS:
        result.notes.append(f"low resolution ({img.width}×{img.height})")

    decoded = decode(img.convert("RGB"))
    result.detections = decoded.detections
    result.attempt = decoded.attempt
    if decoded.attempt and decoded.attempt != "as is":
        result.notes.append(f"found only after: {decoded.attempt}")

    isbns = sorted({d.text for d in result.detections if d.kind == "isbn"})
    retail_other = [d for d in result.detections if d.is_retail and d.kind != "isbn"]
    others = [d for d in result.detections if not d.is_retail]

    if len(isbns) == 1:
        result.status, result.isbn13 = "isbn", isbns[0]
    elif len(isbns) > 1:
        result.status = "multiple_isbn"
        result.notes.append("more than one ISBN in the photo: " + ", ".join(isbns))
    elif retail_other:
        result.status = "not_isbn"
    elif others:
        result.status = "other_barcode"
    else:
        result.status = "no_barcode"

    for d in result.detections:
        if d.kind != "isbn":
            result.notes.append(f"{d.format} {d.text}: {d.explanation}")
        if d.addon:
            result.notes.append(describe_addon(d.addon))
    return result


def scan_folder(folder: Path) -> list[FileResult]:
    files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")]
    # Oldest file first, so that when two files are identical the later copy is the duplicate.
    files.sort(key=lambda p: (p.stat().st_mtime, p.name))
    results = [scan_file(p) for p in files]

    # Duplicates and repeated ISBNs
    seen_hash: dict[str, str] = {}
    seen_isbn: dict[str, str] = {}
    for r in results:
        if r.sha256:
            if r.sha256 in seen_hash:
                r.notes.insert(0, f"identical file to {seen_hash[r.sha256]}")
                r.status = "duplicate"
                continue
            seen_hash[r.sha256] = r.name
        if r.isbn13:
            if r.isbn13 in seen_isbn:
                r.notes.append(f"same ISBN as {seen_isbn[r.isbn13]} (second copy, or a re-shoot?)")
            else:
                seen_isbn[r.isbn13] = r.name

    results.sort(key=lambda r: (r.taken_at or datetime.min, r.name))
    return results


def group_books(results: list[FileResult], per_book: int) -> tuple[list[BookGroup], list[str]]:
    """Test the 'fixed number of photos per book, in capture order' rule (question Q2)."""
    usable = [r for r in results if r.status not in ("not_image", "unreadable", "duplicate")]
    warnings = []
    if len(usable) % per_book:
        warnings.append(
            f"{len(usable)} usable photos is not a multiple of {per_book}: "
            "a photo is missing or extra, so later groups may be out of step"
        )
    no_exif = [r.name for r in usable if r.time_source == "file"]
    if no_exif and len(no_exif) < len(usable):
        warnings.append(
            f"{len(no_exif)} photo(s) have no EXIF capture time ({', '.join(no_exif)}); "
            "they are ordered by file date, which can put them in the wrong place"
        )
    groups = []
    for i in range(0, len(usable), per_book):
        files = usable[i : i + per_book]
        with_code = [f for f in files if f.has_barcode]
        isbns = {f.isbn13 for f in files if f.isbn13}
        if len(files) < per_book:
            verdict, isbn, msg = "check", None, f"only {len(files)} photo(s) in the last group"
        elif not with_code:
            verdict, isbn, msg = "check", None, "no barcode in this group: book without an ISBN, or the back photo is missing"
        elif len(with_code) > 1:
            verdict, isbn, msg = "check", None, "more than one barcode photo: groups may be out of step"
        elif not isbns:
            verdict, isbn, msg = "check", None, "the barcode is not an ISBN"
        else:
            verdict, isbn, msg = "ok", isbns.pop(), "one ISBN"
        groups.append(BookGroup(len(groups) + 1, files, verdict, isbn, msg))
    return groups, warnings


def write_csv(results: list[FileResult], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "status", "isbn13", "isbn10", "barcodes", "attempt",
                    "taken_at", "time_source", "width", "height", "sha256", "notes"])
        for r in results:
            w.writerow([
                r.name, r.status, r.isbn13 or "", (isbn13_to_10(r.isbn13) if r.isbn13 else "") or "",
                "; ".join(f"{d.format}:{d.text}" + (f"+{d.addon}" if d.addon else "") for d in r.detections),
                r.attempt or "", r.taken_at.isoformat(sep=" ") if r.taken_at else "", r.time_source,
                r.width or "", r.height or "", r.sha256, " | ".join(r.notes),
            ])
