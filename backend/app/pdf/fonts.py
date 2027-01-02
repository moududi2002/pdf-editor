"""Decoding of fonts that already exist in a PDF.

PdfFont answers two questions: what does a show-string say (and how wide is
it), and which bytes would show a given character *with the same embedded
font*.  The second answer is None when the embedded subset lacks the glyph.
"""
from __future__ import annotations

import io
import re
import tempfile
from functools import cached_property

import pymupdf
from fontTools import agl
from fontTools.encodings.StandardEncoding import StandardEncoding
from fontTools.ttLib import TTFont

from .content import Name, Ref
from .objects import deref, get_obj

BASE14 = {
    "courier": "cour", "courier-bold": "cobo", "courier-oblique": "coit", "courier-boldoblique": "cobi",
    "helvetica": "helv", "helvetica-bold": "hebo", "helvetica-oblique": "heit", "helvetica-boldoblique": "hebi",
    "times-roman": "tiro", "times-bold": "tibo", "times-italic": "tiit", "times-bolditalic": "tibi",
    "symbol": "symb", "zapfdingbats": "zadb",
}
ALIAS14 = {
    "arial": "helvetica", "arialmt": "helvetica", "arial-bold": "helvetica-bold", "arial-boldmt": "helvetica-bold",
    "arial-italicmt": "helvetica-oblique", "arial-bolditalicmt": "helvetica-boldoblique",
    "timesnewroman": "times-roman", "timesnewromanpsmt": "times-roman", "timesnewroman-bold": "times-bold",
    "timesnewromanps-boldmt": "times-bold", "timesnewromanps-italicmt": "times-italic",
    "timesnewromanps-bolditalicmt": "times-bolditalic", "couriernew": "courier", "couriernewpsmt": "courier",
}


def _table(codec: str) -> dict[int, str]:
    out = {}
    for c in range(32, 256):
        try:
            out[c] = bytes([c]).decode(codec)
        except UnicodeDecodeError:
            pass
    return out


WIN = _table("cp1252")
WIN.update({0xA0: " ", 0xAD: "-"})
MAC = _table("mac_roman")
STD = {c: agl.toUnicode(n) for c, n in enumerate(StandardEncoding) if n != ".notdef"}


def split_name(base: str) -> tuple[str, bool]:
    m = re.match(r"^[A-Z]{6}\+(.+)$", base)
    return (m[1], True) if m else (base, False)


def style_from_name(name: str) -> tuple[bool, bool]:
    low = name.lower()
    bold = bool(re.search(r"bold|black|heavy|semibold|demi|-bd|,b|cmbx|medi$", low)) and "semilight" not in low
    italic = bool(re.search(r"italic|oblique|slanted|-it\b|cmti|cmsl|ital$", low))
    return bold, italic


def family_of(name: str) -> str:
    n = re.sub(r"(PSMT|PS|MT)(?=[-,]|$)", "", name)
    n = re.split(r"[-,]", n)[0]
    n = re.sub(r"(\s*(Semi|Demi|Extra)?(Bold|Italic|Oblique|Regular|Black|Light|Medium))+$", "", n) or n
    return n.strip()


def parse_tounicode(data: bytes) -> tuple[dict[int, str], int]:
    """Returns (code -> text, code length in bytes)."""
    txt = data.decode("latin-1")
    out: dict[int, str] = {}
    size = 0

    def u(h: str) -> str:
        h = re.sub(r"\s", "", h)
        h += "0" * (-len(h) % 4) if len(h) > 2 else ""
        b = bytes.fromhex(h if len(h) % 2 == 0 else h + "0")
        return b.decode("utf-16-be", "ignore") if len(b) > 1 else b.decode("latin-1")

    for blk in re.findall(r"beginbfchar(.*?)endbfchar", txt, re.S):
        for a, b in re.findall(r"<([^>]*)>\s*<([^>]*)>", blk):
            a = re.sub(r"\s", "", a)
            if a:
                size = max(size, len(a) // 2)
                out[int(a, 16)] = u(b)
    for blk in re.findall(r"beginbfrange(.*?)endbfrange", txt, re.S):
        for a, b, c, arr in re.findall(r"<([^>]*)>\s*<([^>]*)>\s*(?:<([^>]*)>|\[(.*?)\])", blk, re.S):
            a, b = re.sub(r"\s", "", a), re.sub(r"\s", "", b)
            if not a or not b:
                continue
            size = max(size, len(a) // 2)
            lo, hi = int(a, 16), min(int(b, 16), int(a, 16) + 65535)
            if arr:
                for k, h in enumerate(re.findall(r"<([^>]*)>", arr)):
                    if lo + k <= hi:
                        out[lo + k] = u(h)
            else:
                base = u(c)
                for k in range(hi - lo + 1):
                    if base:
                        out[lo + k] = base[:-1] + chr(min(ord(base[-1]) + k, 0x10FFFF))
    return out, size


class PdfFont:
    def __init__(self, doc: pymupdf.Document, xref: int, obj: dict | None = None):
        self.doc, self.xref = doc, xref
        d = obj if obj is not None else (get_obj(doc, xref) or {})
        self.dict = d
        self.subtype = str(deref(doc, d.get("Subtype")) or "Type1")
        self.composite = self.subtype == "Type0"
        self.raw_name = str(deref(doc, d.get("BaseFont")) or ("Type3" if self.subtype == "Type3" else "Unknown"))
        self.name, self.subset = split_name(self.raw_name)
        self.to_uni: dict[int, str] = {}
        self.editable = True
        self.code_len = 2 if self.composite else 1
        self.matrix_scale = 0.001
        desc_owner = d
        tu = d.get("ToUnicode")
        if isinstance(tu, Ref):
            self.to_uni, _ = parse_tounicode(doc.xref_stream(tu.num) or b"")
        if self.composite:
            df = deref(doc, d.get("DescendantFonts")) or [{}]
            desc_owner = deref(doc, df[0]) or {}
            self._init_composite(d, desc_owner)
        self.desc = deref(doc, desc_owner.get("FontDescriptor")) or {}
        flags = int(deref(doc, self.desc.get("Flags")) or 0)
        nb, ni = style_from_name(self.name)
        self.bold = nb or bool(flags & 0x40000)
        self.italic = ni or bool(flags & 64) or bool(float(deref(doc, self.desc.get("ItalicAngle")) or 0))
        low = self.name.lower()
        self.mono = bool(flags & 1) or "courier" in low or "mono" in low or "consol" in low
        self.serif = bool(flags & 2) or any(k in low for k in ("times", "serif", "roman", "georgia", "garamond", "cmr", "cambria", "palatino")) and "sans" not in low
        self.family = family_of(self.name)
        self.fontfile = next(((k, self.desc[k]) for k in ("FontFile", "FontFile2", "FontFile3") if isinstance(self.desc.get(k), Ref)), None)
        self.embedded = self.fontfile is not None or self.subtype == "Type3"
        if not self.composite:
            self._init_simple(d)
        # a shared space glyph is often mapped to U+00A0; users type a plain space
        self.to_uni = {c: " " if t == "\u00a0" else t for c, t in self.to_uni.items()}
        self._inv: dict[str, int] | None = None
        self.seen: set[int] = set()

    # ---- setup -----------------------------------------------------------
    def _init_composite(self, d: dict, cid: dict) -> None:
        enc = d.get("Encoding")
        self.cmap: dict[int, int] | None = None
        if isinstance(enc, Name):
            if enc.endswith("-V") or not enc.startswith("Identity"):
                self.editable = False
            if "UCS2" in enc or "UTF16" in enc:
                self.to_uni = self.to_uni or {c: chr(c) for c in range(32, 0xD800)}
        elif isinstance(enc, Ref):
            txt = (self.doc.xref_stream(enc.num) or b"").decode("latin-1")
            self.cmap = {}
            spaces = re.findall(r"begincodespacerange\s*<([0-9A-Fa-f]+)>", txt)
            if spaces:
                self.code_len = len(spaces[0]) // 2
            for blk in re.findall(r"begincidrange(.*?)endcidrange", txt, re.S):
                for a, b, c in re.findall(r"<([^>]+)>\s*<([^>]+)>\s*(\d+)", blk):
                    for k in range(min(int(b, 16) - int(a, 16) + 1, 65536)):
                        self.cmap[int(a, 16) + k] = int(c) + k
            for blk in re.findall(r"begincidchar(.*?)endcidchar", txt, re.S):
                for a, c in re.findall(r"<([^>]+)>\s*(\d+)", blk):
                    self.cmap[int(a, 16)] = int(c)
        self.dw = float(deref(self.doc, cid.get("DW")) if cid.get("DW") is not None else 1000)
        self.w: dict[int, float] = {}
        arr = deref(self.doc, cid.get("W")) or []
        i = 0
        while i < len(arr):
            a, nxt = deref(self.doc, arr[i]), deref(self.doc, arr[i + 1]) if i + 1 < len(arr) else None
            if isinstance(nxt, list):
                for k, v in enumerate(nxt):
                    self.w[int(a) + k] = float(deref(self.doc, v) or 0)
                i += 2
            elif i + 2 < len(arr):
                v = float(deref(self.doc, arr[i + 2]) or 0)
                for k in range(int(a), min(int(nxt), int(a) + 65535) + 1):
                    self.w[k] = v
                i += 3
            else:
                break
        self.cid_dict = cid

    def _init_simple(self, d: dict) -> None:
        enc = deref(self.doc, d.get("Encoding"))
        base = enc if isinstance(enc, str) else (deref(self.doc, enc.get("BaseEncoding")) if isinstance(enc, dict) else None)
        key = self.name.lower().replace(" ", "")
        self.base14 = BASE14.get(key) or BASE14.get(ALIAS14.get(key, ""))
        table: dict[int, str] = {}
        names: dict[int, str] = {}
        if base == "WinAnsiEncoding":
            table = dict(WIN)
        elif base == "MacRomanEncoding":
            table = dict(MAC)
        elif self.embedded and self.subtype != "Type3":
            names = self._builtin_names()
            table = {c: agl.toUnicode(n) for c, n in names.items()} or dict(WIN if self.subtype == "TrueType" else STD)
        elif base == "StandardEncoding" or self.base14 not in ("symb", "zadb"):
            table = dict(STD)
        if isinstance(enc, dict):
            code = 0
            for v in deref(self.doc, enc.get("Differences")) or []:
                if isinstance(v, (int, float)):
                    code = int(v)
                else:
                    names[code] = str(v)
                    uni = agl.toUnicode(str(v))
                    if not uni:
                        m = re.fullmatch(r"(?:uni|u)([0-9A-Fa-f]{4,6})", str(v))
                        uni = chr(int(m[1], 16)) if m else ""
                    table[code] = uni
                    code += 1
        self.glyph_names = names
        for c, t in table.items():
            if t and c not in self.to_uni:
                self.to_uni[c] = t
        self.first = int(deref(self.doc, d.get("FirstChar")) or 0)
        ws = deref(self.doc, d.get("Widths"))
        self.widths = [float(deref(self.doc, x) or 0) for x in ws] if isinstance(ws, list) else None
        self.missing_w = float(deref(self.doc, self.desc.get("MissingWidth")) or 0)
        if self.subtype == "Type3":
            fm = deref(self.doc, d.get("FontMatrix")) or [0.001]
            self.matrix_scale = abs(float(fm[0])) or 0.001
            self.charprocs = deref(self.doc, d.get("CharProcs")) or {}
        self._std_font = pymupdf.Font(self.base14) if self.base14 and not self.widths else None

    # ---- embedded program ------------------------------------------------
    @cached_property
    def program(self):
        """(kind, fontTools object) of the embedded font file, or None."""
        if not self.fontfile:
            return None
        key, ref = self.fontfile
        data = self.doc.xref_stream(ref.num) or b""
        try:
            if key == "FontFile2" or data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
                return "sfnt", TTFont(io.BytesIO(data), lazy=True)
            if key == "FontFile3":
                from fontTools.cffLib import CFFFontSet

                cff = CFFFontSet()
                cff.decompile(io.BytesIO(data), None)
                return "cff", cff[0]
            from fontTools.t1Lib import T1Font

            with tempfile.NamedTemporaryFile(suffix=".pfa") as f:
                f.write(data)
                f.flush()
                t1 = T1Font(f.name)
                t1.parse()
            return "t1", t1
        except Exception:
            return None

    def _builtin_names(self) -> dict[int, str]:
        p = self.program
        try:
            if p and p[0] == "cff":
                enc = p[1].Encoding
                enc = StandardEncoding if enc == "StandardEncoding" else enc
                return {c: n for c, n in enumerate(enc) if n and n != ".notdef"} if isinstance(enc, (list, tuple)) else {}
            if p and p[0] == "t1":
                enc = p[1].font["Encoding"]
                return {c: n for c, n in enumerate(enc) if n and n != ".notdef"}
        except Exception:
            pass
        return {}

    def _has_glyph(self, code: int) -> bool:
        """Does the embedded program really draw something for this code?"""
        if code in self.seen:
            return True
        if not self.embedded:
            return True
        if self.subtype == "Type3":
            return self.glyph_names.get(code) in self.charprocs
        p = self.program
        if not p:
            return False
        kind, f = p
        text = self.to_uni.get(code, "")
        name = self.glyph_names.get(code) or (agl.UV2AGL.get(ord(text)) if len(text) == 1 else None)
        try:
            if kind in ("cff", "t1"):
                glyphs = f.CharStrings if kind == "cff" else f.font["CharStrings"]
                return name in glyphs.keys()
            gname = None
            for t in f["cmap"].tables if "cmap" in f else []:
                if (t.platformID, t.platEncID) == (3, 1) and len(text) == 1:
                    gname = gname or t.cmap.get(ord(text))
                elif (t.platformID, t.platEncID) == (3, 0):
                    gname = gname or t.cmap.get(0xF000 + code) or t.cmap.get(code)
                elif t.platformID == 1:
                    gname = gname or t.cmap.get(code)
            if not gname or gname == ".notdef":
                return False
            if "glyf" in f:
                return text.isspace() or f["glyf"][gname].numberOfContours != 0
            return True
        except Exception:
            return False

    def _has_cid(self, code: int) -> bool:
        if code in self.seen:
            return True
        p = self.program
        if not p:
            return False
        cid = self.cmap.get(code, 0) if self.cmap is not None else code
        try:
            if p[0] == "cff":
                return f"cid{cid:05d}" in p[1].CharStrings.keys()
            f = p[1]
            if "glyf" not in f:
                return False
            m = self.cid_dict.get("CIDToGIDMap")
            if isinstance(m, Ref):
                raw = self.doc.xref_stream(m.num) or b""
                cid = int.from_bytes(raw[2 * cid : 2 * cid + 2], "big")
            order = f.getGlyphOrder()
            return 0 < cid < len(order) and (f["glyf"][order[cid]].numberOfContours != 0 or self.to_uni.get(code, "").isspace())
        except Exception:
            return False

    # ---- public ----------------------------------------------------------
    def width(self, code: int) -> float:
        if self.composite:
            cid = self.cmap.get(code, 0) if self.cmap is not None else code
            return self.w.get(cid, self.dw) / 1000
        if self.widths is not None:
            i = code - self.first
            if 0 <= i < len(self.widths):
                return self.widths[i] * self.matrix_scale
            return self.missing_w * self.matrix_scale
        t = self.to_uni.get(code, "")
        if self._std_font and t:
            return self._std_font.glyph_advance(ord(t[0]))
        return (self.missing_w or 500) / 1000

    def decode(self, s: bytes) -> list[tuple[bytes, str, float]]:
        n = self.code_len
        out = []
        for i in range(0, len(s) - n + 1, n):
            raw = s[i : i + n]
            code = int.from_bytes(raw, "big")
            self.seen.add(code)
            out.append((raw, self.to_uni.get(code, ""), self.width(code)))
        return out

    def encode(self, ch: str) -> bytes | None:
        if not self.editable:
            return None
        if self._inv is None:
            inv: dict[str, int] = {}
            for c, t in self.to_uni.items():
                if t and (t not in inv or (c in self.seen and inv[t] not in self.seen)):
                    inv[t] = c
            self._inv = inv
        code = self._inv.get(ch)
        if code is None and ch == "\u00a0":
            code = self._inv.get(" ")
        if code is None:
            return None
        if self.composite and not self._has_cid(code):
            return None
        if not self.composite and (not self._has_glyph(code) or (self.widths is not None and not self.width(code))):
            return None
        return code.to_bytes(self.code_len, "big")
