"""ISBN checks and the meaning of EAN-13 prefixes on book covers."""

from __future__ import annotations

import re

_NON_ISBN_CHARS = re.compile(r"[^0-9X]")


def normalise(value: str) -> str:
    """Keep digits and a final X; drop hyphens, spaces and the 'ISBN' label."""
    return _NON_ISBN_CHARS.sub("", value.upper())


def is_valid_isbn13(value: str) -> bool:
    if len(value) != 13 or not value.isdigit():
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(value))
    return total % 10 == 0


def is_valid_isbn10(value: str) -> bool:
    if len(value) != 10 or not value[:9].isdigit() or not (value[9].isdigit() or value[9] == "X"):
        return False
    digits = [int(d) for d in value[:9]] + [10 if value[9] == "X" else int(value[9])]
    return sum((10 - i) * d for i, d in enumerate(digits)) % 11 == 0


def isbn10_to_13(isbn10: str) -> str:
    core = "978" + isbn10[:9]
    check = (10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core)) % 10) % 10
    return core + str(check)


def isbn13_to_10(isbn13: str) -> str | None:
    """Only 978- ISBNs have an ISBN-10 form."""
    if not isbn13.startswith("978"):
        return None
    core = isbn13[3:12]
    total = sum((10 - i) * int(d) for i, d in enumerate(core))
    check = (11 - total % 11) % 11
    return core + ("X" if check == 10 else str(check))


def classify_ean13(code: str) -> tuple[str, str]:
    """Return (kind, explanation) for a 13-digit EAN found on a book.

    kind is one of: isbn, ismn, issn, upc, ean, invalid.
    """
    if not is_valid_isbn13(code):  # same check-digit rule as any EAN-13
        return "invalid", "check digit does not match"
    if code.startswith("9790"):
        return "ismn", "ISMN (printed music), not an ISBN"
    if code.startswith(("978", "979")):
        return "isbn", "ISBN"
    if code.startswith("977"):
        return "issn", "ISSN (magazine or periodical), not an ISBN"
    if code.startswith("0"):
        return "upc", "UPC-A product code (common on US mass-market paperbacks); ISBN is usually inside the book"
    return "ean", f"retail product code (prefix {code[:3]}), not an ISBN"


def describe_addon(addon: str) -> str:
    """Explain a 2- or 5-digit add-on printed to the right of the main barcode.

    Checked against real covers: 01299 = UK £12.99; 90250 = UK £2.50 on an older UK paperback.
    """
    if len(addon) == 5:
        price = int(addon[1:]) / 100
        if addon == "90000":
            return "add-on 90000 (no suggested price)"
        if addon[0] == "0":
            return f"add-on {addon} (UK price £{price:.2f})"
        if addon[0] == "5":
            return f"add-on {addon} (US price ${price:.2f})"
        if addon[0] == "6":
            return f"add-on {addon} (Canadian price ${price:.2f})"
        if addon[0] == "9":
            return f"add-on {addon} (price {price:.2f}; on older UK books, £{price:.2f})"
    return f"add-on {addon}"
