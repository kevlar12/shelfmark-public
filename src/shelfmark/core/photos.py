"""Prepare uploaded photos for storage.

Every photo is turned upright (using its EXIF orientation), stripped of all
EXIF data (which removes any GPS location), shrunk so its longest side is at
most MAX_SIDE, and saved as JPEG. A small thumbnail is made for the list page.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import datetime

from PIL import Image, ImageOps

try:  # phone photos are often HEIC
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

MAX_SIDE = 2000        # px; enough to read the text on a cover
THUMB_SIDE = 400       # px; for the list page
JPEG_QUALITY = 88

VIEWS = ("front", "back", "spine", "imprint", "barcode")


@dataclass
class PreparedPhoto:
    jpeg: bytes
    thumb: bytes
    width: int
    height: int
    sha256: str
    taken_at: str | None    # ISO date-time from EXIF, if the camera recorded it


def _taken_at(img: Image.Image) -> str | None:
    exif = img.getexif()
    raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)    # DateTimeOriginal, DateTime
    try:
        return datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S").isoformat(sep=" ")
    except (TypeError, ValueError):
        return None


def _jpeg(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "JPEG", quality=JPEG_QUALITY)    # no exif= argument, so no EXIF is written
    return out.getvalue()


def open_upright(data: bytes) -> Image.Image:
    """Open an uploaded photo and turn it the right way up."""
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        return ImageOps.exif_transpose(img).convert("RGB")


def prepare(data: bytes) -> PreparedPhoto:
    """Turn uploaded bytes into a stored JPEG and a thumbnail."""
    with Image.open(io.BytesIO(data)) as original:
        original.load()
        taken_at = _taken_at(original)
        img = ImageOps.exif_transpose(original).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    jpeg = _jpeg(img)
    thumb = img.copy()
    thumb.thumbnail((THUMB_SIDE, THUMB_SIDE))
    return PreparedPhoto(
        jpeg=jpeg,
        thumb=_jpeg(thumb),
        width=img.width,
        height=img.height,
        sha256=hashlib.sha256(jpeg).hexdigest(),
        taken_at=taken_at,
    )
