"""The Z39.50 client: BER encoding, PQF queries, and a real conversation with yaz's test server."""

import shutil
import socket
import subprocess
import time

import pytest

from shelfmark.core import iso5426, z3950
from shelfmark.core.z3950 import Op, Term


# ---------------------------------------------------------------- BER

def test_lengths_and_high_tag_numbers():
    assert z3950.tlv(5, b"ab") == b"\x85\x02ab"
    assert z3950.tlv(110, b"x") == b"\x9f\x6e\x01x"                       # tag 110: two-byte form
    assert z3950.tlv(212, b"") == b"\x9f\x81\x54\x00"                      # tag 212: three-byte form
    assert z3950.tlv(1, b"x" * 300)[:4] == b"\x81\x82\x01\x2c"             # long length: 300
    assert z3950.integer(5, 1 << 20) == b"\x85\x03\x10\x00\x00"
    assert z3950.integer(5, 128) == b"\x85\x02\x00\x80"                    # stays positive


def test_object_identifiers_and_bit_strings():
    assert z3950.oid(6, z3950.BIB1, cls=0) == bytes.fromhex("06072a8648ce130301")   # 1.2.840.10003.3.1
    assert z3950.bits(3, 0, 1, 2) == b"\x83\x02\x05\xe0"                   # versions 1-3


def test_decode_round_trip_and_indefinite_length():
    message = z3950.seq(20, z3950.integer(5, 42), z3950.string(110, "shelfmark"))
    node, end = z3950.decode(message)
    assert end == len(message) and node.number == 20 and node.constructed
    assert node.find(5).int() == 42 and node.find(110).content == b"shelfmark"
    indefinite = b"\xb8\x80" + z3950.integer(5, 7) + b"\x00\x00"
    node, end = z3950.decode(indefinite)
    assert end == len(indefinite) and node.find(5).int() == 7
    with pytest.raises(z3950.Z3950Error, match="cut short"):
        z3950.decode(message[:-3])


# ---------------------------------------------------------------- PQF

def test_parse_pqf():
    assert z3950.parse_pqf("@attr 1=7 9789720046710") == Term([(1, 7)], "9789720046710")
    tree = z3950.parse_pqf('@and @attr 1=4 @attr 4=1 "memorial do convento" @attr 1=1003 saramago')
    assert tree == Op("and", Term([(1, 4), (4, 1)], "memorial do convento"), Term([(1, 1003)], "saramago"))
    assert z3950.parse_pqf("@attr bib-1 1=4 x") == Term([(1, 4)], "x")
    for bad in ("@attr 1=4", "@and @attr 1=4 a", "a b", '@attr 1=4 "open', "@attr x=y a"):
        with pytest.raises(z3950.Z3950Error):
            z3950.parse_pqf(bad)


def test_split_target():
    assert z3950.split_target("z3950.porbase.bnportugal.gov.pt:210/porbase") == \
        ("z3950.porbase.bnportugal.gov.pt", 210, "porbase")
    assert z3950.split_target("tcp:localhost:9999/Default") == ("localhost", 9999, "Default")
    assert z3950.split_target("example.org") == ("example.org", 210, "Default")


# ---------------------------------------------------------------- ISO 5426

def test_iso5426_accents_come_before_their_letter():
    assert iso5426.decode(b"Jos\xc2e Saramago") == "José Saramago"
    assert iso5426.decode(b"Ac\xd0c\xc4ao") == "Acção"
    assert iso5426.decode(b"\xa9Cr\xf9nica\xb9") == "\u2018Cr\u00f8nica\u2019"
    assert iso5426.decode(b"\x88O \x89mundo") == "\x98O \x9cmundo"         # non-sort markers, for porbase._clean


@pytest.mark.skipif(not shutil.which("yaz-iconv"), reason="yaz is not installed")
def test_iso5426_matches_yaz():
    import random
    import unicodedata
    random.seed(5426)
    for _ in range(300):
        data = bytes(random.choice([random.randint(0x20, 0x7E), random.randint(0x80, 0xFF)])
                     for _ in range(random.randint(1, 12)))
        if data[-1] in iso5426.COMBINING:
            continue                                     # yaz gives up on an accent with no letter
        yaz = subprocess.run(["yaz-iconv", "-f", "ISO5426", "-t", "UTF-8"], input=data, capture_output=True)
        assert iso5426.decode(data) == unicodedata.normalize("NFC", yaz.stdout.decode()), data


# ---------------------------------------------------------------- a real server

@pytest.fixture
def ztest():
    """yaz's own test server, on a free local port."""
    if not shutil.which("yaz-ztest"):
        pytest.skip("yaz is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(["yaz-ztest", f"@:{port}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    yield f"localhost:{port}"
    server.terminate()


def test_search_and_present(ztest):
    records = z3950.search(f"{ztest}/Default", '@and @attr 1=4 @attr 4=1 "computer science" @attr 1=1003 smith', 3)
    assert len(records) == 3 and all(r.endswith(b"\x1d") for r in records)
    assert len(z3950.search(f"{ztest}/Default", "@attr 1=4 computer", 2, syntax="unimarc")) == 2


def test_same_records_as_yaz_client(ztest, tmp_path):
    if not shutil.which("yaz-client"):
        pytest.skip("yaz is not installed")
    out = tmp_path / "records.mrc"
    subprocess.run(["yaz-client", "-m", str(out), f"{ztest}/Default"], capture_output=True, text=True, timeout=20,
                   input="format usmarc\nfind @attr 1=4 computer\nshow 1\nshow 2\nshow 3\nquit\n")
    assert b"".join(z3950.search(f"{ztest}/Default", "@attr 1=4 computer", 3)) == out.read_bytes()


def test_server_diagnostics_are_reported(ztest):
    with pytest.raises(z3950.Z3950Error, match="109"):
        z3950.search(f"{ztest}/NoSuchDatabase", "@attr 1=4 computer", 2)


def test_a_silent_server_times_out():
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        started = time.monotonic()
        with pytest.raises(z3950.Z3950Error, match="timed out"):
            z3950.search(f"localhost:{silent.getsockname()[1]}/x", "@attr 1=4 a", 2, timeout=1.0)
        assert time.monotonic() - started < 3


def test_unknown_record_syntax():
    with pytest.raises(z3950.Z3950Error, match="syntax"):
        z3950.search("localhost:1/x", "@attr 1=4 a", 1, syntax="dublincore")
