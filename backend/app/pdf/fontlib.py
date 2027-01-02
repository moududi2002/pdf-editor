"""Font library: matching, shaping (HarfBuzz) and embedding of new fonts."""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pymupdf
import uharfbuzz as hb
from fontTools import subset
from fontTools.ttLib import TTCollection, TTFont

from .content import Name, Ref
from .fonts import PdfFont, family_of, style_from_name
from .objects import new_obj

logging.getLogger("fontTools").setLevel(logging.ERROR)
ASSETS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
# metric-compatible substitutes for common proprietary fonts
METRIC = {
    "arial": "arimo", "helvetica": "arimo", "helveticaneue": "arimo", "liberationsans": "arimo",
    "times": "tinos", "timesnewroman": "tinos", "timesroman": "tinos", "liberationserif": "tinos", "nimbusromno9l": "tinos",
    "couriernew": "cousine", "courier": "cousine", "liberationmono": "cousine",
    "calibri": "carlito", "cambria": "caladea",
    "vrinda": "notosansbengali", "shonarbangla": "notoserifbengali", "nirmalaui": "notosansbengali",
    "solaimanlipi": "notosansbengali", "kalpurush": "notoserifbengali", "siyamrupali": "notosansbengali", "nikosh": "notoserifbengali",
}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def is_bengali(s: str) -> bool:
    return any("\u0980" <= c <= "\u09ff" for c in s)


def is_complex(s: str) -> bool:
    """Scripts that need shaping; a word is the smallest safely editable unit."""
    return any("\u0590" <= c <= "\u08ff" or "\u0900" <= c <= "\u0dff" or "\u0e00" <= c <= "\u109f" or c in "\u200c\u200d" for c in s)


@dataclass(frozen=True)
class FaceInfo:
    path: str
    family: str
    psname: str
    bold: bool
    italic: bool
    source: str  # bundled | system | user


@lru_cache(maxsize=2048)
def probe(path: str, mtime: float, source: str) -> FaceInfo | None:
    try:
        f = TTFont(path, lazy=True)
        if "glyf" not in f or "fvar" in f:
            return None
        nm = f["name"]
        fam = nm.getDebugName(16) or nm.getDebugName(1) or Path(path).stem
        ps = nm.getDebugName(6) or Path(path).stem
        os2 = f["OS/2"] if "OS/2" in f else None
        if os2 is not None and os2.fsType & 0x0002 and not os2.fsType & 0x000C:
            return None  # the vendor forbids embedding
        weight = os2.usWeightClass if os2 is not None else 400
        sb, si = style_from_name(ps)
        if not (350 <= weight <= 450 or 600 <= weight <= 750):
            return None
        return FaceInfo(path, fam, ps, weight >= 600 or sb, si or bool(f["head"].macStyle & 2), source)
    except Exception:
        return None


@lru_cache(maxsize=1)
def system_paths() -> tuple[str, ...]:
    try:
        out = subprocess.run(["fc-list", ":fontformat=TrueType", "file"], capture_output=True, text=True, timeout=10).stdout
        return tuple(sorted({l.split(":")[0].strip() for l in out.splitlines() if l.split(":")[0].strip().lower().endswith(".ttf")}))
    except Exception:
        return ()


def library(user_dir: Path | None = None) -> list[FaceInfo]:
    found: list[FaceInfo] = []
    groups = [("user", sorted(map(str, user_dir.glob("*.ttf"))) if user_dir and user_dir.is_dir() else []),
              ("bundled", sorted(map(str, ASSETS.glob("*.ttf")))), ("system", system_paths())]
    for src, paths in groups:
        for p in paths:
            fi = probe(p, os.path.getmtime(p), src) if os.path.exists(p) else None
            if fi:
                found.append(fi)
    return found


@lru_cache(maxsize=64)
def _hb(path: str) -> tuple[hb.Font, int, frozenset[int]]:
    blob = hb.Blob.from_file_path(path)
    face = hb.Face(blob)
    return hb.Font(face), face.upem, frozenset(face.unicodes)


def covers(path: str, text: str) -> bool:
    uni = _hb(path)[2]
    return all(ord(c) in uni or c.isspace() or c in "\u200c\u200d" for c in text)


def variant(faces: list[FaceInfo], family: str, bold: bool, italic: bool, text: str = "") -> FaceInfo | None:
    fam = norm(family)
    c = [f for f in faces if norm(f.family) == fam and covers(f.path, text)]
    c.sort(key=lambda f: ((f.bold != bold) * 2 + (f.italic != italic), f.source != "user"))
    return c[0] if c else None


@dataclass
class Match:
    face: FaceInfo
    exact: bool
    reason: str


def match_font(faces: list[FaceInfo], font: PdfFont | None, text: str, bold: bool | None = None, italic: bool | None = None) -> Match:
    """Same family -> metric-compatible family -> closest advance widths."""
    bold = font.bold if bold is None and font else bool(bold)
    italic = font.italic if italic is None and font else bool(italic)
    if font:
        fam = norm(font.family)
        for f in faces:
            if norm(f.psname) == norm(font.name) and f.bold == bold and f.italic == italic and covers(f.path, text):
                return Match(f, True, "same font")
        v = variant(faces, fam, bold, italic, text)
        if v:
            return Match(v, True, "same family")
        v = variant(faces, METRIC.get(fam, ""), bold, italic, text)
        if v:
            return Match(v, False, "metric-compatible")
    if is_bengali(text):
        v = variant(faces, "Noto Serif Bengali" if font and font.serif else "Noto Sans Bengali", bold, italic, text)
        if v:
            return Match(v, False, "Bengali fallback")
    cand = [f for f in faces if covers(f.path, text)]
    if not cand:
        raise LookupError("No available font contains these characters. Upload a font that does.")
    ref = {}
    if font:
        for code in list(font.seen)[:200]:
            t = font.to_uni.get(code, "")
            if len(t) == 1 and not t.isspace() and font.width(code):
                ref[t] = font.width(code)

    def score(f: FaceInfo) -> float:
        hf, upem, uni = _hb(f.path)
        s = 0.25 * (f.bold != bold) + 0.25 * (f.italic != italic) + (0.02 if f.source == "system" else 0)
        low = f.family.lower()
        serif = any(k in low for k in ("serif", "tinos", "caladea", "times", "roman")) and "sans" not in low
        mono = any(k in low for k in ("mono", "cousine", "courier"))
        if font:
            s += 0.12 * (serif != font.serif) + 0.15 * (mono != font.mono)
        ds = [abs(hf.get_glyph_h_advance(hf.get_nominal_glyph(ord(t)) or 0) / upem - w) for t, w in ref.items() if ord(t) in uni]
        return s + (sum(ds) / len(ds) * 4 if ds else (0.3 if ref else 0.0))

    pool = [f for f in cand if f.bold == bold and f.italic == italic] or cand
    pool = [f for f in pool if f.source != "system"] + [f for f in pool if f.source == "system"][:150]
    if not font:
        pref = variant(faces, "Arimo", bold, italic, text)
        if pref:
            return Match(pref, False, "default")
    return Match(min(pool, key=score), False, "closest widths")


@dataclass
class Shaped:
    cid: int
    adv: float  # em units
    dx: float
    dy: float
    text: str


@dataclass
class Face:
    """A font being embedded. CIDs are allocated per (glyph, text) pair, so each
    shaped glyph carries an unambiguous ToUnicode entry even for conjuncts."""

    info: FaceInfo
    cids: dict[tuple[int, str], int] = field(default_factory=dict)
    xref: int = 0

    @property
    def resource(self) -> str:
        return f"PEF{self.xref}"

    def reserve(self, doc: pymupdf.Document) -> None:
        if not self.xref:
            self.xref = doc.get_new_xref()
            doc.update_object(self.xref, "<<>>")

    def shape(self, text: str) -> list[Shaped]:
        font, upem, _ = _hb(self.info.path)
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        buf.cluster_level = hb.BufferClusterLevel.MONOTONE_GRAPHEMES
        hb.shape(font, buf, {"liga": is_complex(text), "clig": is_complex(text)})
        infos, pos = buf.glyph_infos, buf.glyph_positions
        starts = sorted({i.cluster for i in infos}) + [len(text)]
        nxt = dict(zip(starts, starts[1:]))
        out, used = [], set()
        for g, p in zip(infos, pos):
            t = "" if g.cluster in used else text[g.cluster : nxt[g.cluster]]
            used.add(g.cluster)
            cid = self.cids.setdefault((g.codepoint, t), len(self.cids) + 1)
            out.append(Shaped(cid, p.x_advance / upem, p.x_offset / upem, p.y_offset / upem, t))
        return out

    def write(self, doc: pymupdf.Document) -> None:
        self.reserve(doc)
        gids = sorted({g for g, _ in self.cids})
        opt = subset.Options(retain_gids=True, notdef_outline=True, hinting=False, layout_features=[], name_IDs=[], glyph_names=False)
        opt.drop_tables += ["GSUB", "GPOS", "GDEF", "DSIG", "kern", "name", "post", "OS/2", "cmap", "STAT", "meta", "FFTM"]
        opt.passthrough_tables = False
        f = TTFont(self.info.path)
        head, hhea, os2, upem = f["head"], f["hhea"], f["OS/2"] if "OS/2" in f else None, f["head"].unitsPerEm
        k = 1000 / upem
        desc = {
            "Type": Name("FontDescriptor"), "FontName": None, "Flags": 4 | (64 if self.info.italic else 0) | (0x40000 if self.info.bold else 0),
            "FontBBox": [round(v * k) for v in (head.xMin, head.yMin, head.xMax, head.yMax)],
            "ItalicAngle": -12 if self.info.italic else 0, "Ascent": round(hhea.ascent * k), "Descent": round(hhea.descent * k),
            "CapHeight": round(getattr(os2, "sCapHeight", 0) * k) or 700, "StemV": 120 if self.info.bold else 80,
        }
        hmtx, order = f["hmtx"], f.getGlyphOrder()
        adv = {c: round(hmtx[order[g]][0] * k, 2) for (g, _), c in self.cids.items()}
        s = subset.Subsetter(opt)
        s.populate(gids=gids)
        s.subset(f)
        bio = io.BytesIO()
        f.save(bio)
        data = bio.getvalue()
        tag = "".join(chr(65 + b % 26) for b in hashlib.md5(repr(sorted(self.cids)).encode()).digest()[:6])
        name = Name(f"{tag}+{self.info.psname}")
        desc["FontName"] = name
        desc["FontFile2"] = Ref(new_obj(doc, {"Length1": len(data)}, data))
        gmap = bytearray(2 * (len(self.cids) + 1))
        for (g, _), c in self.cids.items():
            gmap[2 * c : 2 * c + 2] = g.to_bytes(2, "big")
        cid = new_obj(doc, {
            "Type": Name("Font"), "Subtype": Name("CIDFontType2"), "BaseFont": name,
            "CIDSystemInfo": {"Registry": b"Adobe", "Ordering": b"Identity", "Supplement": 0},
            "FontDescriptor": Ref(new_obj(doc, desc)), "DW": 0, "W": [1, [adv[c] for c in sorted(adv)]],
            "CIDToGIDMap": Ref(new_obj(doc, {}, bytes(gmap))),
        })
        rows = [f"<{c:04X}> <{t.encode('utf-16-be').hex().upper()}>" for (_, t), c in self.cids.items() if t]
        cm = ["/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /PE def /CMapType 2 def",
              "1 begincodespacerange <0000> <FFFF> endcodespacerange"]
        for i in range(0, len(rows), 100):
            cm += [f"{len(rows[i:i+100])} beginbfchar", *rows[i : i + 100], "endbfchar"]
        cm.append("endcmap CMapName currentdict /CMap defineresource pop end end")
        tu = new_obj(doc, {}, "\n".join(cm).encode())
        from .objects import to_pdf

        doc.update_object(self.xref, to_pdf({
            "Type": Name("Font"), "Subtype": Name("Type0"), "BaseFont": name, "Encoding": Name("Identity-H"),
            "DescendantFonts": [Ref(cid)], "ToUnicode": Ref(tu),
        }))


def import_user_font(data: bytes, dest: Path) -> FaceInfo:
    """Validate an uploaded font and store it as TrueType (CFF outlines are converted)."""
    if data[:4] == b"ttcf":
        f = TTCollection(io.BytesIO(data)).fonts[0]
    else:
        f = TTFont(io.BytesIO(data))
    if "glyf" not in f:
        _otf_to_ttf(f)
    f.flavor = None
    dest.mkdir(parents=True, exist_ok=True)
    p = dest / (hashlib.sha256(data).hexdigest()[:16] + ".ttf")
    f.save(p)
    info = probe(str(p), os.path.getmtime(p), "user")
    if not info:
        p.unlink(missing_ok=True)
        raise ValueError("Font is variable, has an unsupported weight, or its licence flags forbid embedding.")
    return info


def _otf_to_ttf(f: TTFont) -> None:
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    order, gs = f.getGlyphOrder(), f.getGlyphSet()
    glyphs = {}
    for n in order:
        pen = TTGlyphPen(gs)
        gs[n].draw(Cu2QuPen(pen, f["head"].unitsPerEm / 1000, reverse_direction=True))
        glyphs[n] = pen.glyph()
    f["loca"], f["glyf"] = newTable("loca"), newTable("glyf")
    f["glyf"].glyphOrder, f["glyf"].glyphs = order, glyphs
    f["hmtx"].metrics = {n: (w, getattr(glyphs[n], "xMin", 0)) for n, (w, _) in f["hmtx"].metrics.items()}
    m = f["maxp"]
    m.tableVersion = 0x00010000
    for a in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs", "maxStackElements", "maxSizeOfInstructions", "maxComponentElements"):
        setattr(m, a, 1 if a == "maxZones" else 0)
    f["post"].formatType, f["post"].extraNames, f["post"].mapping, f["post"].glyphOrder = 2.0, [], {}, order
    for t in ("CFF ", "CFF2", "VORG"):
        if t in f:
            del f[t]
    f.sfntVersion = "\x00\x01\x00\x00"
