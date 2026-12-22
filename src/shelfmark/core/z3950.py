"""A small Z39.50 client: enough to search a library catalogue and fetch MARC records.

Z39.50 is the protocol library catalogues have spoken since the 1990s. It is not
HTTP: a client opens a TCP connection and exchanges binary messages encoded in BER
(the Basic Encoding Rules of ASN.1). Each value is written as tag, length, content;
values nest. The messages are defined in the standard (ANSI/NISO Z39.50-2003).

shelfmark needs four of them:
  Init      say hello, agree on version and message sizes
  Search    run a query; the server keeps the hits as a "result set"
  Present   fetch records 1..n of that result set, in MARC
  Close     say goodbye

Queries are written in PQF, the notation yaz uses, e.g.
  @attr 1=7 9789720046710                      ISBN
  @and @attr 1=4 "memorial" @attr 1=1003 "saramago"   title and author
Only what shelfmark uses is supported: @and, @or, @not, @attr type=value, terms.
"""

from __future__ import annotations

import re
import shlex
import socket
import time
from dataclasses import dataclass

__all__ = ["Z3950Error", "search", "parse_pqf"]

# Object identifiers from the standard.
BIB1 = "1.2.840.10003.3.1"            # the usual set of search attributes
SYNTAXES = {"usmarc": "1.2.840.10003.5.10", "marc21": "1.2.840.10003.5.10", "unimarc": "1.2.840.10003.5.1"}

CONTEXT, UNIVERSAL = 0x80, 0x00
CONSTRUCTED = 0x20


class Z3950Error(Exception):
    """The server could not be reached, refused, or answered something unexpected."""


# ---------------------------------------------------------------- BER: encoding

def _length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _tag(number: int, cls: int, constructed: bool) -> bytes:
    first = cls | (CONSTRUCTED if constructed else 0)
    if number < 31:
        return bytes([first | number])
    out = [number & 0x7F]                     # high tag numbers: base 128, high bit = "more"
    number >>= 7
    while number:
        out.append(0x80 | (number & 0x7F))
        number >>= 7
    return bytes([first | 0x1F]) + bytes(reversed(out))


def tlv(number: int, content: bytes, cls: int = CONTEXT, constructed: bool = False) -> bytes:
    return _tag(number, cls, constructed) + _length(len(content)) + content


def seq(number: int, *parts: bytes, cls: int = CONTEXT) -> bytes:
    """A constructed value (SEQUENCE or an explicit tag) holding the parts in order."""
    return tlv(number, b"".join(parts), cls, constructed=True)


def integer(number: int, value: int) -> bytes:
    return tlv(number, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True))


def boolean(number: int, value: bool) -> bytes:
    return tlv(number, b"\xff" if value else b"\x00")


def string(number: int, value: str) -> bytes:
    return tlv(number, value.encode("utf-8"))


def bits(number: int, *set_bits: int) -> bytes:
    """A BIT STRING with the given bits set (bit 0 is the most significant bit of the first byte)."""
    size = max(set_bits) + 1
    data = bytearray((size + 7) // 8)
    for b in set_bits:
        data[b // 8] |= 0x80 >> (b % 8)
    return tlv(number, bytes([len(data) * 8 - size]) + bytes(data))


def oid(number: int, dotted: str, cls: int = CONTEXT) -> bytes:
    arcs = [int(a) for a in dotted.split(".")]
    out = bytearray([40 * arcs[0] + arcs[1]])
    for arc in arcs[2:]:
        chunk = [arc & 0x7F]
        arc >>= 7
        while arc:
            chunk.append(0x80 | (arc & 0x7F))
            arc >>= 7
        out += bytes(reversed(chunk))
    return tlv(number, bytes(out), cls)


# ---------------------------------------------------------------- BER: decoding

@dataclass
class Node:
    cls: int
    number: int
    constructed: bool
    content: bytes
    children: list["Node"]

    def find(self, number: int, cls: int = CONTEXT) -> "Node | None":
        return next((c for c in self.children if c.number == number and c.cls == cls), None)

    def int(self) -> int:
        return int.from_bytes(self.content, "big", signed=True)

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


def _read_header(data: bytes, pos: int) -> tuple[int, int, bool, int | None, int]:
    """(class, tag number, constructed, length or None if indefinite, position after the header)."""
    first = data[pos]
    cls, constructed, number = first & 0xC0, bool(first & CONSTRUCTED), first & 0x1F
    pos += 1
    if number == 0x1F:
        number = 0
        while True:
            b = data[pos]
            pos += 1
            number = (number << 7) | (b & 0x7F)
            if not b & 0x80:
                break
    first_len = data[pos]
    pos += 1
    if first_len == 0x80:
        return cls, number, constructed, None, pos
    if first_len & 0x80:
        count = first_len & 0x7F
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    else:
        length = first_len
    return cls, number, constructed, length, pos


def decode(data: bytes, pos: int = 0) -> tuple[Node, int]:
    """One value starting at `pos`, and the position after it."""
    cls, number, constructed, length, pos = _read_header(data, pos)
    if length is None:                                    # indefinite: children until 00 00
        children, start = [], pos
        while data[pos:pos + 2] != b"\x00\x00":
            child, pos = decode(data, pos)
            children.append(child)
        return Node(cls, number, True, data[start:pos], children), pos + 2
    end = pos + length
    if end > len(data):
        raise Z3950Error("message cut short")
    content, children = data[pos:end], []
    if constructed:
        p = pos
        while p < end:
            child, p = decode(data, p)
            children.append(child)
    return Node(cls, number, constructed, content, children), end


def _octets(node: Node) -> bytes:
    """An OCTET STRING's bytes, whether sent in one piece or in constructed chunks."""
    return b"".join(_octets(c) for c in node.children) if node.constructed else node.content


# ---------------------------------------------------------------- PQF queries

@dataclass
class Term:
    attributes: list[tuple[int, int]]
    text: str


@dataclass
class Op:
    operator: str            # 'and', 'or', 'not'
    left: "Term | Op"
    right: "Term | Op"


def parse_pqf(pqf: str) -> Term | Op:
    """'@and @attr 1=4 "a title" @attr 1=1003 author' -> a query tree."""
    try:
        tokens = shlex.split(pqf, posix=True)
    except ValueError as exc:
        raise Z3950Error(f"bad query: {exc}") from None
    tokens.reverse()

    def next_part():
        if not tokens:
            raise Z3950Error(f"bad query: {pqf}")
        token = tokens.pop()
        if token in ("@and", "@or", "@not"):
            return Op(token[1:], next_part(), next_part())
        attributes = []
        while token == "@attr":
            spec = tokens.pop() if tokens else ""
            if spec.lower().startswith("bib-1"):           # an optional attribute-set name
                spec = tokens.pop() if tokens else ""
            match = re.fullmatch(r"(\d+)=(\d+)", spec)
            if not match:
                raise Z3950Error(f"bad attribute: {spec}")
            attributes.append((int(match.group(1)), int(match.group(2))))
            token = tokens.pop() if tokens else ""
        if token.startswith("@") or not token:
            raise Z3950Error(f"bad query: {pqf}")
        return Term(attributes, token)

    tree = next_part()
    if tokens:
        raise Z3950Error(f"bad query: {pqf}")
    return tree


def _rpn(node: Term | Op) -> bytes:
    if isinstance(node, Term):
        attrs = b"".join(seq(16, integer(120, t), integer(121, v), cls=UNIVERSAL) for t, v in node.attributes)
        apt = seq(102, seq(44, attrs), tlv(45, node.text.encode("utf-8")))     # AttributesPlusTerm
        return seq(0, apt)                                                     # RPNStructure.op [0]
    operator = {"and": 0, "or": 1, "not": 2}[node.operator]
    return seq(1, _rpn(node.left), _rpn(node.right), seq(46, tlv(operator, b"")))


# ---------------------------------------------------------------- the messages

def _init() -> bytes:
    return seq(20,
               bits(3, 0, 1, 2),                     # protocol versions 1, 2, 3
               bits(4, 0, 1),                        # options: search, present
               integer(5, 1 << 20),                  # preferred message size: 1 MB
               integer(6, 5 << 20),                  # exceptional record size: 5 MB
               string(110, "shelfmark"), string(111, "shelfmark"), string(112, "1"))


def _search(database: str, query: Term | Op) -> bytes:
    return seq(22,
               integer(13, 0), integer(14, 1), integer(15, 0),   # no records with the search itself
               boolean(16, True), string(17, "default"),
               seq(18, string(105, database)),
               seq(21, seq(1, oid(6, BIB1, cls=UNIVERSAL), _rpn(query))))   # type-1 (RPN) query


def _present(start: int, count: int, syntax_oid: str) -> bytes:
    return seq(24,
               string(31, "default"), integer(30, start), integer(29, count),
               seq(19, string(0, "F")),              # element set "F": full records
               oid(104, syntax_oid))


def _close() -> bytes:
    return seq(48, integer(211, 0))                  # reason: finished


class _Connection:
    def __init__(self, host: str, port: int, timeout: float):
        self.deadline = time.monotonic() + timeout
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise Z3950Error(f"could not connect to {host}:{port} ({exc.strerror or exc})") from None
        self.buffer = b""

    def _left(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Z3950Error("timed out")
        return left

    def _fill(self, need: int) -> None:
        while len(self.buffer) < need:
            self.sock.settimeout(self._left())
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise Z3950Error("timed out") from None
            except OSError as exc:
                raise Z3950Error(f"connection failed ({exc})") from None
            if not chunk:
                raise Z3950Error("the server closed the connection")
            self.buffer += chunk

    def ask(self, message: bytes) -> Node:
        self.sock.settimeout(self._left())
        try:
            self.sock.sendall(message)
        except OSError as exc:
            raise Z3950Error(f"connection failed ({exc})") from None
        # read one whole message: its header first, to learn its length
        self._fill(2)
        while True:
            try:
                _, _, _, length, start = _read_header(self.buffer, 0)
                break
            except IndexError:
                self._fill(len(self.buffer) + 1)
        if length is None:                           # indefinite length: read until it parses
            while True:
                try:
                    node, end = decode(self.buffer)
                    break
                except (IndexError, Z3950Error):
                    self._fill(len(self.buffer) + 1)
        else:
            self._fill(start + length)
            node, end = decode(self.buffer)
        self.buffer = self.buffer[end:]
        if node.number == 48:                        # the server sent Close
            raise Z3950Error("the server closed the session")
        return node

    def close(self) -> None:
        try:
            self.sock.settimeout(1)
            self.sock.sendall(_close())
        except OSError:
            pass
        self.sock.close()


def _diagnostic(node: Node) -> str:
    """A readable reason from a diagnostic record (condition number, and text if any)."""
    numbers = [n.int() for n in node.walk() if n.cls == UNIVERSAL and n.number == 2]
    texts = [n.content.decode("utf-8", "replace") for n in node.walk()          # VisibleString or
             if n.cls == UNIVERSAL and n.number in (26, 27) and n.content]       # GeneralString
    reason = f"diagnostic {numbers[0]}" if numbers else "diagnostic"
    return f"{reason}: {texts[0]}" if texts else reason


def _records(response: Node) -> list[bytes]:
    """The MARC records in a Present response (EXTERNAL values, octet-aligned)."""
    records = response.find(28)
    if records is None:
        diag = response.find(130) or response.find(205)
        if diag is not None:
            raise Z3950Error(_diagnostic(diag))
        return []
    out = []
    for name_plus_record in records.children:
        external = next((n for n in name_plus_record.walk() if n.cls == UNIVERSAL and n.number == 8), None)
        if external is None:                         # a surrogate diagnostic for this record: skip it
            continue
        data = external.find(1)                      # encoding: octet-aligned [1]
        if data is not None:
            out.append(_octets(data))
    return out


def split_target(target: str) -> tuple[str, int, str]:
    """'host:port/database' -> (host, port, database)."""
    match = re.fullmatch(r"(?:tcp:)?([^:/]+)(?::(\d+))?(?:/(.+))?", target.strip())
    if not match:
        raise Z3950Error(f"bad server address: {target}")
    return match.group(1), int(match.group(2) or 210), match.group(3) or "Default"


def search(target: str, pqf: str, limit: int, syntax: str = "usmarc", timeout: float = 20.0) -> list[bytes]:
    """Run one search on a Z39.50 server and return up to `limit` records as raw MARC bytes.

    `target` is 'host:port/database'. `syntax` is the record format asked for:
    'usmarc' (MARC 21) or 'unimarc'.
    """
    host, port, database = split_target(target)
    query = parse_pqf(pqf)
    syntax_oid = SYNTAXES.get(syntax.lower())
    if syntax_oid is None:
        raise Z3950Error(f"unknown record syntax: {syntax}")
    conn = _Connection(host, port, timeout)
    try:
        init = conn.ask(_init())
        if init.number != 21:
            raise Z3950Error("unexpected answer to Init")
        accepted = init.find(12)
        if accepted is None or not accepted.content or accepted.content == b"\x00":
            raise Z3950Error("the server refused the connection")
        found = conn.ask(_search(database, query))
        if found.number != 23:
            raise Z3950Error("unexpected answer to Search")
        status = found.find(22)
        if status is not None and status.content == b"\x00":
            diag = found.find(130) or found.find(205)
            raise Z3950Error(_diagnostic(diag) if diag is not None else "the search failed")
        hits = found.find(23).int() if found.find(23) is not None else 0
        wanted = min(hits, limit)
        records: list[bytes] = []
        while len(records) < wanted:
            answer = conn.ask(_present(len(records) + 1, wanted - len(records), syntax_oid))
            if answer.number != 25:
                raise Z3950Error("unexpected answer to Present")
            batch = _records(answer)
            if not batch:
                break
            records.extend(batch)
        return records
    finally:
        conn.close()
