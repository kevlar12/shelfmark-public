"""ISO 5426: the character set older library catalogues use, PORBASE among them.

Bytes below 0x80 are ASCII. Above, ISO 5426 has special characters (Æ, Ł, ß, quotes)
and non-spacing accents. An accent comes *before* its letter ("Jos" 0xC2 "e" is José),
the opposite of Unicode, where the combining mark follows the letter.

The tables were generated from yaz's own converter (`yaz-iconv -f ISO5426`, byte by
byte), so this gives the same text shelfmark got when it used yaz. Like yaz, unassigned
bytes are dropped (any accent waiting before one is kept where it stands). 0x88 and 0x89 become U+0098 and U+009C, the "non-sort" markers
that porbase._clean removes.
"""

from __future__ import annotations

import unicodedata

COMBINING = {
    0xC0: "\u0309",   # COMBINING HOOK ABOVE
    0xC1: "\u0300",   # COMBINING GRAVE ACCENT
    0xC2: "\u0301",   # COMBINING ACUTE ACCENT
    0xC3: "\u0302",   # COMBINING CIRCUMFLEX ACCENT
    0xC4: "\u0303",   # COMBINING TILDE
    0xC5: "\u0304",   # COMBINING MACRON
    0xC6: "\u0306",   # COMBINING BREVE
    0xC7: "\u0307",   # COMBINING DOT ABOVE
    0xC8: "\u0308",   # COMBINING DIAERESIS
    0xC9: "\u0308",   # COMBINING DIAERESIS
    0xCA: "\u030a",   # COMBINING RING ABOVE
    0xCB: "\u0315",   # COMBINING COMMA ABOVE RIGHT
    0xCC: "\u0313",   # COMBINING COMMA ABOVE
    0xCD: "\u030b",   # COMBINING DOUBLE ACUTE ACCENT
    0xCE: "\u031b",   # COMBINING HORN
    0xCF: "\u030c",   # COMBINING CARON
    0xD0: "\u0327",   # COMBINING CEDILLA
    0xD1: "\u031c",   # COMBINING LEFT HALF RING BELOW
    0xD2: "\u0326",   # COMBINING COMMA BELOW
    0xD3: "\u0328",   # COMBINING OGONEK
    0xD4: "\u0325",   # COMBINING RING BELOW
    0xD5: "\u032e",   # COMBINING BREVE BELOW
    0xD6: "\u0323",   # COMBINING DOT BELOW
    0xD7: "\u0324",   # COMBINING DIAERESIS BELOW
    0xD8: "\u0332",   # COMBINING LOW LINE
    0xD9: "\u0333",   # COMBINING DOUBLE LOW LINE
    0xDA: "\u0329",   # COMBINING VERTICAL LINE BELOW
    0xDB: "\u032d",   # COMBINING CIRCUMFLEX ACCENT BELOW
    0xDD: "\u0360",   # COMBINING DOUBLE TILDE
}

CHARACTERS = {
    0x88: "\u0098",   # control
    0x89: "\u009c",   # control
    0xA1: "\u00a1",   # INVERTED EXCLAMATION MARK
    0xA2: "\u201e",   # DOUBLE LOW-9 QUOTATION MARK
    0xA3: "\u00a3",   # POUND SIGN
    0xA4: "\u0024",   # DOLLAR SIGN
    0xA5: "\u00a5",   # YEN SIGN
    0xA6: "\u2020",   # DAGGER
    0xA7: "\u00a7",   # SECTION SIGN
    0xA8: "\u2032",   # PRIME
    0xA9: "\u2018",   # LEFT SINGLE QUOTATION MARK
    0xAA: "\u201c",   # LEFT DOUBLE QUOTATION MARK
    0xAB: "\u00ab",   # LEFT-POINTING DOUBLE ANGLE QUOTATION MARK
    0xAC: "\u266d",   # MUSIC FLAT SIGN
    0xAD: "\u00a9",   # COPYRIGHT SIGN
    0xAE: "\u2117",   # SOUND RECORDING COPYRIGHT
    0xAF: "\u00ae",   # REGISTERED SIGN
    0xB0: "\u02bb",   # MODIFIER LETTER TURNED COMMA
    0xB1: "\u02bc",   # MODIFIER LETTER APOSTROPHE
    0xB2: "\u201a",   # SINGLE LOW-9 QUOTATION MARK
    0xB6: "\u2021",   # DOUBLE DAGGER
    0xB7: "\u00b7",   # MIDDLE DOT
    0xB8: "\u2033",   # DOUBLE PRIME
    0xB9: "\u2019",   # RIGHT SINGLE QUOTATION MARK
    0xBA: "\u201d",   # RIGHT DOUBLE QUOTATION MARK
    0xBB: "\u00bb",   # RIGHT-POINTING DOUBLE ANGLE QUOTATION MARK
    0xBC: "\u266f",   # MUSIC SHARP SIGN
    0xBD: "\u02b9",   # MODIFIER LETTER PRIME
    0xBE: "\u02ba",   # MODIFIER LETTER DOUBLE PRIME
    0xBF: "\u00bf",   # INVERTED QUESTION MARK
    0xE1: "\u00c6",   # LATIN CAPITAL LETTER AE
    0xE2: "\u0110",   # LATIN CAPITAL LETTER D WITH STROKE
    0xE6: "\u0132",   # LATIN CAPITAL LIGATURE IJ
    0xE8: "\u0141",   # LATIN CAPITAL LETTER L WITH STROKE
    0xE9: "\u00d8",   # LATIN CAPITAL LETTER O WITH STROKE
    0xEA: "\u0152",   # LATIN CAPITAL LIGATURE OE
    0xEC: "\u00de",   # LATIN CAPITAL LETTER THORN
    0xF1: "\u00e6",   # LATIN SMALL LETTER AE
    0xF2: "\u0111",   # LATIN SMALL LETTER D WITH STROKE
    0xF3: "\u00f0",   # LATIN SMALL LETTER ETH
    0xF5: "\u0131",   # LATIN SMALL LETTER DOTLESS I
    0xF6: "\u0133",   # LATIN SMALL LIGATURE IJ
    0xF8: "\u0142",   # LATIN SMALL LETTER L WITH STROKE
    0xF9: "\u00f8",   # LATIN SMALL LETTER O WITH STROKE
    0xFA: "\u0153",   # LATIN SMALL LIGATURE OE
    0xFB: "\u00df",   # LATIN SMALL LETTER SHARP S
    0xFC: "\u00fe",   # LATIN SMALL LETTER THORN
}


def decode(data: bytes) -> str:
    """ISO 5426 bytes to Unicode text, composed (NFC): 'e' + acute becomes 'é'."""
    out: list[str] = []
    pending: list[str] = []              # accents waiting for their letter
    for byte in data:
        if byte < 0x80:
            out.append(chr(byte))
            out.extend(pending)
            pending.clear()
        elif byte in COMBINING:
            pending.append(COMBINING[byte])
        elif byte in CHARACTERS:
            out.append(CHARACTERS[byte])
            out.extend(pending)
            pending.clear()
        else:
            # unassigned: dropped, but like yaz it takes any waiting accents
            out.extend(pending)
            pending.clear()
    out.extend(pending)                  # an accent with no letter after it
    return unicodedata.normalize("NFC", "".join(out))
