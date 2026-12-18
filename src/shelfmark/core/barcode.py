"""Find barcodes in a photo.

Tries the photo as it is first, then a few cheap clean-ups, and stops at the
first attempt that finds a retail (EAN/UPC) barcode.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import zxingcpp
from PIL import Image, ImageFilter, ImageOps

from shelfmark.core.isbn import classify_ean13

RETAIL_FORMATS = {"EAN-13", "EAN-8", "UPC-A", "UPC-E"}


@dataclass
class Detection:
    text: str                 # main code, without any add-on
    format: str               # e.g. 'EAN-13', 'Code 128', 'QR Code'
    kind: str                 # isbn, ismn, issn, upc, ean, invalid, other
    explanation: str
    addon: str | None = None

    @property
    def is_retail(self) -> bool:
        return self.format in RETAIL_FORMATS


@dataclass
class DecodeResult:
    detections: list[Detection] = field(default_factory=list)
    attempt: str | None = None   # which attempt found them


def _attempts(img: Image.Image):
    """Yield (name, image, extra reader options), cheapest first."""
    gray = ImageOps.grayscale(img)
    yield "as is", img, {}
    yield "grayscale + contrast", ImageOps.autocontrast(gray, cutoff=1), {}
    yield "fixed threshold", gray, {"binarizer": zxingcpp.Binarizer.FixedThreshold}
    yield "global threshold", gray, {"binarizer": zxingcpp.Binarizer.GlobalHistogram}
    if max(gray.size) > 2000:
        small = gray.copy()
        small.thumbnail((1600, 1600))
        yield "downscaled", small, {}
    sharp = ImageOps.autocontrast(gray.filter(ImageFilter.UnsharpMask(radius=2, percent=200)))
    yield "sharpened", sharp, {}
    yield "sharpened + denoise", sharp, {"try_denoise": True}


def _to_detection(barcode) -> Detection:
    fmt = str(barcode.format)
    extra = barcode.extra or {}
    addon = extra.get("EanAddOn") if isinstance(extra, dict) else None
    text = barcode.text
    if addon and text.endswith(addon):
        text = text[: -len(addon)]
    if fmt == "UPC-A" and len(text) == 12:
        text = "0" + text            # UPC-A is an EAN-13 with a leading 0
    if fmt in ("EAN-13", "UPC-A") and len(text) == 13:
        kind, why = classify_ean13(text)
    elif fmt in RETAIL_FORMATS:
        kind, why = "ean", f"{fmt} retail code, not an ISBN"
    else:
        kind, why = "other", f"{fmt} barcode (e.g. shop or library sticker), not an ISBN"
    return Detection(text=text, format=fmt, kind=kind, explanation=why, addon=addon)


def _merge(found: list[Detection]) -> list[Detection]:
    """zxing may report one code twice (with and without its add-on). Keep one, with the add-on."""
    merged: dict[tuple[str, str], Detection] = {}
    for d in found:
        key = (d.format, d.text)
        if key not in merged or (d.addon and not merged[key].addon):
            merged[key] = d
    return list(merged.values())


def decode(img: Image.Image) -> DecodeResult:
    fallback = DecodeResult()
    for name, candidate, options in _attempts(img):
        raw = zxingcpp.read_barcodes(
            candidate,
            ean_add_on_symbol=zxingcpp.EanAddOnSymbol.Read,
            **options,
        )
        detections = _merge([_to_detection(b) for b in raw])
        if any(d.is_retail for d in detections):
            return DecodeResult(detections, name)
        if detections and not fallback.detections:
            fallback = DecodeResult(detections, name)
    return fallback
