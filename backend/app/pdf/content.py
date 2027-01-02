"""PDF object/content-stream tokenizer.

Operators keep their byte range in the source stream.  Editing is done by
splicing byte ranges, so every operator that is not touched stays
byte-for-byte identical to the original file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

WS = b"\x00\t\n\x0c\r "
DELIM = b"()<>[]{}/%"
_ws_re = re.compile(rb"(?:[\x00\t\n\x0c\r ]+|%[^\r\n]*)*")
_num_re = re.compile(rb"[+-]*(?:\d+\.?\d*|\.\d+)(?:-\d*)?(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|$|[A-Za-z'\"])")
_name_re = re.compile(rb"/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*")
_word_re = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_ref_re = re.compile(rb"(\d+)[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]+R(?![A-Za-z0-9])")
_esc = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\x0c"}


class Name(str):
    """A PDF name without the leading slash."""


class Word(str):
    """A bare keyword such as an operator, true or null."""


@dataclass(frozen=True)
class Ref:
    num: int


@dataclass
class Op:
    name: str
    args: list[Any]
    start: int
    end: int
    extra: dict = field(default_factory=dict)


class ParseError(ValueError):
    pass


def _name(raw: bytes) -> Name:
    raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), raw)
    return Name(raw.decode("utf-8", "surrogateescape"))


def _literal(buf: bytes, i: int) -> tuple[bytes, int]:
    depth, out, i, n = 1, bytearray(), i + 1, len(buf)
    while i < n:
        c = buf[i]
        if c == 0x5C:
            i += 1
            nxt = buf[i : i + 1]
            if nxt in _esc:
                out += _esc[nxt]
            elif nxt and nxt in b"01234567":
                m = re.compile(rb"[0-7]{1,3}").match(buf, i)
                out.append(int(m[0], 8) & 255)
                i = m.end()
                continue
            elif nxt == b"\r":
                if buf[i + 1 : i + 2] == b"\n":
                    i += 1
            elif nxt == b"\n":
                pass
            else:
                out += nxt
            i += 1
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if not depth:
                return bytes(out), i + 1
        out.append(c)
        i += 1
    return bytes(out), n


def parse_value(buf: bytes, i: int, refs: bool = False, depth: int = 0) -> tuple[Any, int]:
    if depth > 100:
        raise ParseError("nesting too deep")
    i = _ws_re.match(buf, i).end()
    if i >= len(buf):
        raise ParseError("eof")
    c = buf[i : i + 1]
    if c == b"/":
        m = _name_re.match(buf, i)
        return _name(m[0][1:]), m.end()
    if c == b"(":
        return _literal(buf, i)
    if buf[i : i + 2] == b"<<":
        out: dict = {}
        i += 2
        while True:
            i = _ws_re.match(buf, i).end()
            if buf[i : i + 2] == b">>":
                return out, i + 2
            k, i = parse_value(buf, i, refs, depth + 1)
            v, i = parse_value(buf, i, refs, depth + 1)
            out[str(k)] = v
    if c == b"<":
        j = buf.find(b">", i)
        j = len(buf) if j < 0 else j
        h = re.sub(rb"[^0-9A-Fa-f]", b"", buf[i + 1 : j])
        return bytes.fromhex((h + b"0" * (len(h) % 2)).decode()), j + 1
    if c == b"[":
        arr = []
        i += 1
        while True:
            i = _ws_re.match(buf, i).end()
            if i >= len(buf) or buf[i : i + 1] == b"]":
                return arr, i + 1
            v, i = parse_value(buf, i, refs, depth + 1)
            arr.append(v)
    if refs:
        m = _ref_re.match(buf, i)
        if m:
            return Ref(int(m[1])), m.end()
    m = _num_re.match(buf, i)
    if m:
        s = m[0]
        try:
            return (float(s) if b"." in s else int(s)), m.end()
        except ValueError:
            # malformed numbers such as "--5" or "1.2-3" that viewers tolerate
            s2 = re.sub(rb"^([+-])[+-]*", rb"\1", s)
            s2 = s2[:1] + s2[1:].split(b"-")[0]
            return float(s2 or b"0"), m.end()
    m = _word_re.match(buf, i)
    if m:
        w = m[0].decode("latin-1")
        if w == "true":
            return True, m.end()
        if w == "false":
            return False, m.end()
        if w == "null":
            return None, m.end()
        return Word(w), m.end()
    return Word(c.decode("latin-1")), i + 1


def parse_object(text: str | bytes) -> Any:
    buf = text if isinstance(text, bytes) else text.encode("utf-8", "surrogateescape")
    return parse_value(buf, 0, refs=True)[0]


def _inline_image(buf: bytes, i: int) -> tuple[dict, int]:
    d: dict = {}
    while True:
        v, i = parse_value(buf, i)
        if isinstance(v, Word) and v == "ID":
            break
        val, i = parse_value(buf, i)
        d[str(v)] = val
    i += 1
    pat = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r /]|$)")
    pos = i
    while True:
        m = pat.search(buf, pos)
        if not m:
            return d, len(buf)
        tail = buf[m.end() : m.end() + 24]
        if all(b < 128 and (b >= 32 or b in WS) for b in tail):
            return d, m.end()
        pos = m.start() + 1


def parse_content(buf: bytes) -> list[Op]:
    ops: list[Op] = []
    args: list[Any] = []
    i, n = 0, len(buf)
    start = -1
    while True:
        i = _ws_re.match(buf, i).end()
        if i >= n:
            break
        if start < 0:
            start = i
        try:
            v, j = parse_value(buf, i)
        except ParseError:
            break
        if isinstance(v, Word):
            if v == "BI":
                d, j = _inline_image(buf, j)
                ops.append(Op("BI", [d], start, j))
            else:
                ops.append(Op(str(v), args, start, j))
            args, start = [], -1
        else:
            args.append(v)
            if len(args) > 4096:
                raise ParseError("too many operands")
        i = j
    return ops


def num(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def pdf_str(b: bytes) -> str:
    return "<" + b.hex().upper() + ">"


def pdf_text(s: str) -> str:
    return "<" + (b"\xfe\xff" + s.encode("utf-16-be")).hex().upper() + ">"


def splice(buf: bytes, edits: list[tuple[int, int, bytes]]) -> bytes:
    """Apply non-overlapping (start, end, replacement) edits."""
    out, pos = [], 0
    for s, e, r in sorted(edits, key=lambda t: (t[0], t[1])):
        if s < pos:
            raise ValueError("overlapping edits")
        out += [buf[pos:s], r]
        pos = e
    out.append(buf[pos:])
    return b"".join(out)
