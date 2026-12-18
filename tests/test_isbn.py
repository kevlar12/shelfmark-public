import pytest

from shelfmark.core import isbn


@pytest.mark.parametrize("code", ["9780575094185", "9780141439518", "9791032305690"])
def test_valid_isbn13(code):
    assert isbn.is_valid_isbn13(code)


def test_invalid_isbn13_check_digit():
    assert not isbn.is_valid_isbn13("9780575094186")


def test_isbn10_round_trip():
    assert isbn.isbn13_to_10("9780575094185") == "0575094184"
    assert isbn.isbn10_to_13("0575094184") == "9780575094185"
    assert isbn.is_valid_isbn10("0575094184")


def test_isbn10_with_x():
    assert isbn.is_valid_isbn10("080442957X")
    assert isbn.isbn13_to_10(isbn.isbn10_to_13("080442957X")) == "080442957X"


def test_979_has_no_isbn10():
    assert isbn.isbn13_to_10("9791032305690") is None


def test_normalise():
    assert isbn.normalise("ISBN 978-0-575-09418-5") == "9780575094185"


@pytest.mark.parametrize(
    "code, kind",
    [
        ("9780575094185", "isbn"),
        ("9790060115615", "ismn"),
        ("9771234567003", "issn"),
        ("0070999023458", "upc"),
        ("5012345678900", "ean"),
        ("9780575094186", "invalid"),
    ],
)
def test_classify_ean13(code, kind):
    assert isbn.classify_ean13(code)[0] == kind


def test_describe_addon():
    assert "US price $12.99" in isbn.describe_addon("51299")
    assert "no suggested price" in isbn.describe_addon("90000")


def test_describe_addon_uk():
    # From real covers: Tolkien (UK £12.99) and an older UK paperback (U.K. £2.50)
    assert "UK price £12.99" in isbn.describe_addon("01299")
    assert "£2.50" in isbn.describe_addon("90250")
