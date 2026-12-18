"""Reading a barcode from a close-up photo."""

import zxingcpp
from PIL import Image

from shelfmark.core.barcode import decode


def close_up(text, fmt, addon=None):
    """A white label with a real barcode on it, like a phone close-up."""
    def render(t, f):
        view = memoryview(zxingcpp.create_barcode(t, f).to_image(scale=4, add_quiet_zones=False))
        return Image.frombytes("L", (view.shape[1], view.shape[0]), bytes(view))

    main = render(text, fmt)
    img = Image.new("L", (main.width + 400, main.height + 200), 255)
    img.paste(main, (100, 100))
    if addon:
        extra = render(addon, zxingcpp.BarcodeFormat.EAN5)
        img.paste(extra, (100 + main.width + 36, 100 + main.height - extra.height))
    return img.convert("RGB")


def test_reads_isbn():
    result = decode(close_up("9780575094185", zxingcpp.BarcodeFormat.EAN13))
    assert [d.text for d in result.detections if d.kind == "isbn"] == ["9780575094185"]


def test_reads_price_addon():
    img = close_up("9780141439518", zxingcpp.BarcodeFormat.EAN13, addon="51299")
    isbn = [d for d in decode(img).detections if d.kind == "isbn"][0]
    assert isbn.addon == "51299"


def test_upc_is_not_isbn():
    result = decode(close_up("070999023458", zxingcpp.BarcodeFormat.UPCA))
    assert [d.kind for d in result.detections] == ["upc"]


def test_blank_image_finds_nothing():
    assert decode(Image.new("RGB", (800, 600), "white")).detections == []
