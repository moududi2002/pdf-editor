"""Page interpreter: turns content streams into editable objects.

Every glyph, image and path remembers the operator that produced it, so an
edit can be expressed as a replacement of exactly those operators.
All coordinates are PDF user space (origin bottom-left, y up).
"""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import pymupdf

from .content import Name, Op, Ref, parse_content
from .fontlib import is_complex
from .fonts import PdfFont
from .objects import deref, get_obj, inherited, page_content

Mat = tuple[float, float, float, float, float, float]
ID: Mat = (1, 0, 0, 1, 0, 0)


def mul(m: Mat, n: Mat) -> Mat:
    return (m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3], m[2] * n[0] + m[3] * n[2], m[2] * n[1] + m[3] * n[3],
            m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5])


def inv(m: Mat) -> Mat:
    d = m[0] * m[3] - m[1] * m[2]
    if abs(d) < 1e-12:
        raise ValueError("singular matrix")
    a, b, c, e = m[3] / d, -m[1] / d, -m[2] / d, m[0] / d
    return (a, b, c, e, -(m[4] * a + m[5] * c), -(m[4] * b + m[5] * e))


def apply(m: Mat, x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def bbox_of(pts) -> list[float]:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


@dataclass
class GS:
    ctm: Mat = ID
    font: PdfFont | None = None
    fontres: str = ""
    size: float = 0
    tc: float = 0
    tw: float = 0
    tz: float = 1
    tl: float = 0
    ts: float = 0
    tr: int = 0
    lw: float = 1
    fill: bytes = b"0 g"
    stroke: bytes = b"0 G"
    fill_cs: bytes = b""
    stroke_cs: bytes = b""
    cs_kind: Any = None
    rgb: tuple = (0, 0, 0)
    srgb: tuple = (0, 0, 0)
    ca: float = 1
    clip: list | None = None


@dataclass
class TextOp:
    stream: "Stream"
    op: int
    gs: GS
    tm: Mat
    tlm: Mat
    prefix: bytes = b""
    total: float = 0
    glyphs: list["Glyph"] = field(default_factory=list)
    actual: int = -1  # index of enclosing ActualText BDC
    qlevel: tuple = ()

    @property
    def trm(self) -> Mat:
        return mul(self.tm, self.gs.ctm)


@dataclass
class Glyph:
    host: TextOp
    k: int
    raw: bytes
    text: str
    off: float
    adv: float
    native: str
    L: float = 0
    P: float = 0
    w: float = 0
    row: float = 0
    shadows: list = field(default_factory=list)


@dataclass
class Unit:
    text: str
    glyphs: list[Glyph]
    L: float
    w: float
    host: TextOp | None
    underline: bool = False


@dataclass
class Line:
    id: str
    units: list[Unit]
    angle: float
    dir: tuple[float, float]
    P: float  # perpendicular coordinate of the baseline
    size: float
    asc: float
    desc: float
    block: str = ""

    @property
    def text(self) -> str:
        return "".join(u.text for u in self.units)

    @property
    def L0(self) -> float:
        return self.units[0].L

    @property
    def L1(self) -> float:
        return max(u.L + u.w for u in self.units)

    def point(self, l: float, p: float) -> tuple[float, float]:
        dx, dy = self.dir
        return (l * dx - p * dy, l * dy + p * dx)

    @property
    def quad(self) -> list:
        return [self.point(a, self.P + b) for a, b in ((self.L0, self.asc), (self.L1, self.asc), (self.L1, self.desc), (self.L0, self.desc))]


@dataclass
class Block:
    id: str
    lines: list[Line]
    align: str
    leading: float


@dataclass
class ImageObj:
    id: str
    stream: "Stream"
    span: tuple[int, int]
    outer: Mat
    mat: Mat
    name: str
    xref: int
    w: int
    h: int
    alpha: float = 1
    crop: list = field(default_factory=lambda: [0, 0, 1, 1])
    clip: list | None = None
    qlevel: tuple = ()
    inline: bool = False

    @property
    def quad(self) -> list:
        x0, y0, x1, y1 = self.crop
        return [apply(self.mat, *p) for p in ((x0, y1), (x1, y1), (x1, y0), (x0, y0))]


@dataclass
class PathObj:
    id: str
    stream: "Stream"
    span: tuple[int, int]
    ctm: Mat
    bbox: list
    fill: tuple | None
    stroke: tuple | None
    clip: list | None = None
    segs: int = 0


@dataclass
class Underline:
    stream: "Stream"
    span: tuple[int, int]
    p0: tuple
    p1: tuple


@dataclass
class Stream:
    key: str
    holder: int
    data: bytes
    ops: list[Op]
    res: dict
    parent: "Stream | None" = None
    do_op: int = -1
    base: Mat = ID
    qmatch: dict = field(default_factory=dict)
    edits: dict = field(default_factory=dict)  # op idx span -> bytes
    after: dict = field(default_factory=dict)  # op idx -> bytes inserted after
    final_ctm: Mat = ID


PREBASE = "\u09bf\u09c7\u09c8"


def logical_bengali(s: str) -> str:
    """Pre-base vowel signs are painted before their consonant; restore logical order."""
    if s[:1] in PREBASE or any(c in PREBASE for c in s):
        s = re.sub(r"(?<![\u0995-\u09b9\u09dc-\u09df\u09bc])([\u09bf\u09c7\u09c8])((?:[\u0995-\u09b9\u09dc-\u09df]\u09bc?)(?:\u09cd[\u0995-\u09b9\u09dc-\u09df]\u09bc?)*)", r"\2\1", s)
    return unicodedata.normalize("NFC", s)


class PageModel:
    def __init__(self, doc: pymupdf.Document, page_xref: int, fonts: dict[int, PdfFont] | None = None):
        self.doc, self.page_xref = doc, page_xref
        self.fonts = fonts if fonts is not None else {}
        self.textops: list[TextOp] = []
        self.images: list[ImageObj] = []
        self.paths: list[PathObj] = []
        self.underlines: list[Underline] = []
        self.artifacts: list[tuple[Stream, int, int, dict]] = []
        self.streams: dict[str, Stream] = {}
        res = deref(doc, inherited(doc, page_xref, "Resources")) or {}
        data = page_content(doc, page_xref)
        root = Stream("p", page_xref, data, parse_content(data), res)
        self.root = root
        self.streams["p"] = root
        self._run(root, GS(), 0)
        self.lines: list[Line] = []
        self.blocks: list[Block] = []
        self._build_lines()
        self._build_blocks()

    # ---- interpreter -----------------------------------------------------
    def _font(self, st: Stream, name: str) -> PdfFont | None:
        fd = deref(self.doc, st.res.get("Font")) or {}
        ref = fd.get(name)
        if isinstance(ref, Ref):
            if ref.num not in self.fonts:
                self.fonts[ref.num] = PdfFont(self.doc, ref.num)
            return self.fonts[ref.num]
        if isinstance(ref, dict):
            return self.fonts.setdefault(hash(repr(ref)), PdfFont(self.doc, 0, ref))
        return None

    def _color(self, kind: Any, a: list) -> tuple:
        v = [float(x) for x in a if isinstance(x, (int, float))]
        n = len(v)
        if isinstance(kind, tuple) and kind[0] == "sep" and n:
            return tuple(1 - (1 - b) * v[0] for b in kind[1])
        if n == 1:
            return (v[0],) * 3
        if n == 3:
            return tuple(v)
        if n == 4:
            return tuple((1 - min(1, c)) * (1 - min(1, v[3])) for c in v[:3])
        return (0, 0, 0)

    def _cs(self, st: Stream, name: str) -> Any:
        cs = deref(self.doc, (deref(self.doc, st.res.get("ColorSpace")) or {}).get(name))
        if isinstance(cs, list) and cs and cs[0] in ("Separation", "DeviceN"):
            base = (0, 0, 0)
            fn = deref(self.doc, cs[3]) if len(cs) > 3 else None
            if isinstance(fn, dict) and isinstance(deref(self.doc, fn.get("C1")), list):
                base = self._color(None, deref(self.doc, fn["C1"]))
            return ("sep", base)
        return None

    def _run(self, st: Stream, gs: GS, depth: int) -> None:
        doc, ops, data = self.doc, st.ops, st.data
        st.base = gs.ctm
        stack: list[tuple[int, GS]] = []
        tm = tlm = ID
        marks: list[dict] = []
        pstart, pts, segs, cur, pending_clip = -1, [], 0, (0, 0), False

        def raw(i: int) -> bytes:
            return data[ops[i].start : ops[i].end]

        def level() -> tuple:
            return tuple((i, g.ctm, g.clip) for i, g in stack)

        def show(i: int, parts: list, prefix: bytes = b"") -> None:
            nonlocal tm
            if gs.font is None:
                return
            t = TextOp(st, i, copy.copy(gs), tm, tlm, prefix, actual=next((m["i"] for m in reversed(marks) if m.get("actual") is not None), -1), qlevel=level())
            pen, k, f = 0.0, 0, gs.font
            for p in parts:
                if isinstance(p, (int, float)):
                    pen -= p / 1000 * gs.size * gs.tz
                elif isinstance(p, bytes):
                    for rawc, text, w in f.decode(p):
                        adv = (w * gs.size + gs.tc + (gs.tw if rawc == b" " else 0)) * gs.tz
                        g = Glyph(t, k, rawc, text, pen, adv, text)
                        t.glyphs.append(g)
                        pen += adv
                        k += 1
            t.total = pen
            if t.glyphs:
                self.textops.append(t)
                for m in marks:
                    if "glyphs" in m:
                        m["glyphs"] += t.glyphs
            tm = mul((1, 0, 0, 1, pen, 0), tm)

        for i, op in enumerate(ops):
            n, a = op.name, op.args
            try:
                if n == "q":
                    stack.append((i, copy.copy(gs)))
                elif n == "Q":
                    if stack:
                        j, gs = stack.pop()
                        st.qmatch[j] = i
                elif n == "cm":
                    gs.ctm = mul(tuple(map(float, a[-6:])), gs.ctm)
                elif n == "BT":
                    tm = tlm = ID
                elif n == "Tf":
                    gs.fontres, gs.size = str(a[0]), float(a[1])
                    gs.font = self._font(st, gs.fontres)
                elif n in ("Td", "TD"):
                    if n == "TD":
                        gs.tl = -float(a[1])
                    tm = tlm = mul((1, 0, 0, 1, float(a[0]), float(a[1])), tlm)
                elif n == "Tm":
                    tm = tlm = tuple(map(float, a[-6:]))
                elif n == "T*":
                    tm = tlm = mul((1, 0, 0, 1, 0, -gs.tl), tlm)
                elif n == "Tj":
                    show(i, a[-1:])
                elif n == "TJ":
                    show(i, a[-1])
                elif n in ("'", '"'):
                    pre = b"T* "
                    if n == '"':
                        gs.tw, gs.tc = float(a[0]), float(a[1])
                        pre = f"{a[0]} Tw {a[1]} Tc T* ".encode()
                    tm = tlm = mul((1, 0, 0, 1, 0, -gs.tl), tlm)
                    show(i, a[-1:], pre)
                elif n == "Tc":
                    gs.tc = float(a[0])
                elif n == "Tw":
                    gs.tw = float(a[0])
                elif n == "Tz":
                    gs.tz = float(a[0]) / 100
                elif n == "TL":
                    gs.tl = float(a[0])
                elif n == "Ts":
                    gs.ts = float(a[0])
                elif n == "Tr":
                    gs.tr = int(a[0])
                elif n == "w":
                    gs.lw = float(a[0])
                elif n in ("g", "rg", "k"):
                    gs.fill, gs.rgb, gs.cs_kind = raw(i), self._color(None, a), None
                elif n in ("G", "RG", "K"):
                    gs.stroke, gs.srgb = raw(i), self._color(None, a)
                elif n == "cs":
                    gs.fill_cs = gs.fill = raw(i)
                    gs.cs_kind, gs.rgb = self._cs(st, str(a[0])), (0, 0, 0)
                elif n == "CS":
                    gs.stroke_cs = gs.stroke = raw(i)
                elif n in ("sc", "scn"):
                    gs.fill, gs.rgb = gs.fill_cs + b" " + raw(i), self._color(gs.cs_kind, a)
                elif n in ("SC", "SCN"):
                    gs.stroke, gs.srgb = gs.stroke_cs + b" " + raw(i), self._color(None, a)
                elif n == "gs":
                    d = deref(doc, (deref(doc, st.res.get("ExtGState")) or {}).get(a[0])) or {}
                    if "ca" in d:
                        gs.ca = float(deref(doc, d["ca"]))
                    if "LW" in d:
                        gs.lw = float(deref(doc, d["LW"]))
                    if isinstance(deref(doc, d.get("Font")), list):
                        ref, sz = deref(doc, d["Font"])
                        gs.font, gs.size = PdfFont(doc, ref.num), float(sz)
                        gs.font.editable = False
                elif n in ("m", "l", "c", "v", "y", "re", "h"):
                    if pstart < 0:
                        pstart, pts, segs = i, [], 0
                    segs += 1
                    v = [float(x) for x in a]
                    if n == "re":
                        x, y, w, h = v[-4:]
                        pts += [apply(gs.ctm, *p) for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
                    else:
                        pts += [apply(gs.ctm, v[k], v[k + 1]) for k in range(0, len(v) - 1, 2)]
                elif n in ("W", "W*"):
                    pending_clip = True
                elif n in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"):
                    if pts:
                        bb = bbox_of(pts)
                        if n != "n" and not pending_clip:
                            fillp = n[0] in "fFbB"
                            strokep = n[0] in "SsbB"
                            self.paths.append(PathObj(f"v{len(self.paths)}", st, (pstart, i), gs.ctm, bb, gs.rgb if fillp else None, gs.srgb if strokep else None, gs.clip, segs))
                            for m in marks:
                                if m.get("pe") == "UL":
                                    m["pts"] = list(pts)
                        if pending_clip:
                            c = gs.clip
                            gs.clip = bb if c is None else [max(c[0], bb[0]), max(c[1], bb[1]), min(c[2], bb[2]), min(c[3], bb[3])]
                    pstart, pts, pending_clip = -1, [], False
                elif n in ("BDC", "BMC"):
                    props = a[1] if len(a) > 1 else {}
                    if isinstance(props, str):
                        props = deref(doc, (deref(doc, st.res.get("Properties")) or {}).get(props)) or {}
                    m = {"i": i, "tag": str(a[0]) if a else "", "props": props if isinstance(props, dict) else {}, "ctm": gs.ctm, "level": level(), "clip": gs.clip}
                    at = m["props"].get("ActualText")
                    if isinstance(at, bytes):
                        m["actual"] = at.decode("utf-16", "ignore") if at[:2] in (b"\xfe\xff", b"\xff\xfe") else at.decode("latin-1")
                        m["glyphs"] = []
                    m["pe"] = m["props"].get("PE")
                    marks.append(m)
                elif n == "EMC":
                    if marks:
                        m = marks.pop()
                        if m.get("actual") is not None and m["glyphs"]:
                            gl = m["glyphs"]
                            if "".join(g.native for g in gl) != m["actual"]:
                                for g in gl:
                                    g.text = ""
                                gl[0].text = m["actual"]
                        if m.get("pe") == "UL" and m.get("pts"):
                            p = m["pts"]
                            self.underlines.append(Underline(st, (m["i"], i), p[0], p[1]))
                            self.paths = [q for q in self.paths if not (q.stream is st and m["i"] < q.span[0] < i)]
                        if m["tag"] == "PEImg" and m.get("img"):
                            im = m["img"]
                            im.span, im.outer, im.qlevel, im.clip = (m["i"], i), m["ctm"], m["level"], m["clip"]
                            im.crop = [float(x) for x in m["props"].get("Crop", [0, 0, 1, 1])]
                            im.alpha = float(m["props"].get("Alpha", 1))
                        if m["tag"] == "Artifact" or m.get("pe"):
                            self.artifacts.append((st, m["i"], i, m["props"]))
                elif n == "Do":
                    nm = str(a[0])
                    ref = (deref(doc, st.res.get("XObject")) or {}).get(nm)
                    if not isinstance(ref, Ref):
                        continue
                    d = get_obj(doc, ref.num) or {}
                    sub = d.get("Subtype")
                    if sub == "Image":
                        im = ImageObj(f"i{len(self.images)}", st, (i, i), gs.ctm, gs.ctm, nm, ref.num, int(deref(doc, d.get("Width")) or 0), int(deref(doc, d.get("Height")) or 0), gs.ca, clip=gs.clip, qlevel=level())
                        self.images.append(im)
                        for m in marks:
                            if m["tag"] == "PEImg":
                                m["img"] = im
                    elif sub == "Form" and depth < 8 and f"x{ref.num}" not in self.streams:
                        fdata = doc.xref_stream(ref.num) or b""
                        fres = deref(doc, d.get("Resources"))
                        child = Stream(f"x{ref.num}", ref.num, fdata, parse_content(fdata), fres if isinstance(fres, dict) else st.res, st, i)
                        self.streams[child.key] = child
                        g2 = copy.copy(gs)
                        fm = deref(doc, d.get("Matrix"))
                        if isinstance(fm, list) and len(fm) == 6:
                            g2.ctm = mul(tuple(float(deref(doc, x)) for x in fm), gs.ctm)
                        bb = deref(doc, d.get("BBox"))
                        if isinstance(bb, list) and len(bb) == 4:
                            b = [float(deref(doc, x)) for x in bb]
                            g2.clip = bbox_of([apply(g2.ctm, x, y) for x in (b[0], b[2]) for y in (b[1], b[3])])
                        self._run(child, g2, depth + 1)
                elif n == "BI":
                    d = a[0]
                    self.images.append(ImageObj(f"i{len(self.images)}", st, (i, i), gs.ctm, gs.ctm, "", 0, int(d.get("W", d.get("Width", 0))), int(d.get("H", d.get("Height", 0))), gs.ca, clip=gs.clip, qlevel=level(), inline=True))
            except (IndexError, TypeError, ValueError):
                continue  # malformed operator: viewers skip it, and so do we
        st.final_ctm = gs.ctm if not stack else stack[0][1].ctm
        st.__dict__["unbalanced"] = len(stack)

    # ---- grouping --------------------------------------------------------
    def _build_lines(self) -> None:
        buckets: dict[tuple, list[Glyph]] = {}
        row_ref: list[float] = []
        for t in self.textops:
            m = t.trm
            s = math.hypot(m[0], m[1])
            if s < 1e-9:
                continue
            ang = math.atan2(m[1], m[0])
            ang = round(ang / (math.pi / 360)) * (math.pi / 360)
            dx, dy = math.cos(ang), math.sin(ang)
            for g in t.glyphs:
                x, y = apply(m, g.off, t.gs.ts)
                g.L, g.P, g.w = x * dx + y * dy, -x * dy + y * dx, g.adv * s
                # marks inside a shaped cluster sit off the baseline but belong to its row
                g.row = g.P if g.text or not row_ref else row_ref[0]
                row_ref[:] = [g.row]
            buckets.setdefault((t.stream.key, round(ang, 4)), []).extend(t.glyphs)
        raw_lines = []
        for (key, ang), gl in buckets.items():
            gl.sort(key=lambda g: -g.row)
            row: list[Glyph] = []
            for g in gl:
                esz = self.esize(g.host)
                if row and abs(row[0].row - g.row) > 0.08 * max(esz, 1):
                    raw_lines.append((ang, row))
                    row = []
                row.append(g)
            if row:
                raw_lines.append((ang, row))
        n = 0
        for ang, row in raw_lines:
            for seg in self._segments(row):
                units = self._units(seg)
                if not any(u.text.strip() for u in units):
                    continue
                while units and not units[-1].text.strip():
                    units.pop()
                while units and not units[0].text.strip():
                    units.pop(0)
                hosts = [u.host for u in units if u.host]
                big = max(hosts, key=self.esize)
                f = big.gs.font
                asc = float(deref(self.doc, f.desc.get("Ascent")) or 0) / 1000
                dsc = float(deref(self.doc, f.desc.get("Descent")) or 0) / 1000
                asc, dsc = asc if 0.5 < asc < 1.3 else 0.9, dsc if -0.6 < dsc < -0.05 else -0.22
                sz = self.esize(big)
                ln = Line(f"t{n}", units, ang, (math.cos(ang), math.sin(ang)), seg[0].row, sz, asc * sz, dsc * sz)
                for ul in self.underlines:
                    if ul.stream is not big.stream:
                        continue
                    dx, dy = ln.dir
                    l0, l1 = sorted((ul.p0[0] * dx + ul.p0[1] * dy, ul.p1[0] * dx + ul.p1[1] * dy))
                    pp = -ul.p0[0] * dy + ul.p0[1] * dx
                    if -0.35 * sz < pp - ln.P < 0.02 * sz:
                        for u in units:
                            if l0 - 0.01 <= u.L + u.w / 2 <= l1 + 0.01:
                                u.underline = True
                self.lines.append(ln)
                n += 1

    @staticmethod
    def esize(t: TextOp) -> float:
        m = t.trm
        return abs(t.gs.size) * math.hypot(m[2], m[3])

    def _segments(self, row: list[Glyph]) -> list[list[Glyph]]:
        row.sort(key=lambda g: (round(g.L, 2), g.host.op, g.k))
        out: list[list[Glyph]] = []
        cur: list[Glyph] = []
        end = 0.0
        for g in row:
            sz = self.esize(g.host)
            if cur:
                prev = cur[-1]
                if g.text and g.text == prev.text and g.host is not prev.host and abs(g.L - prev.L) < 0.12 * sz:
                    prev.shadows.append(g)
                    continue
                blank = not g.text.strip() and g.text
                if g.L - end > 1.3 * sz or (g.text == "\t"):
                    out.append(cur)
                    cur = []
                elif blank and g.w > 4 * sz:
                    out.append(cur)
                    cur = []
            cur.append(g)
            end = max(end, g.L + g.w) if len(cur) > 1 else g.L + g.w
        if cur:
            out.append(cur)
        return out

    def _units(self, seg: list[Glyph]) -> list[Unit]:
        units: list[Unit] = []
        end = None
        word: list[Glyph] = []

        def flush() -> None:
            if word:
                gl = sorted(word, key=lambda g: (g.host.op, g.k))
                txt = logical_bengali("".join(g.text for g in gl))
                l0 = min(g.L for g in gl)
                units.append(Unit(txt, gl, l0, max(g.L + g.w for g in gl) - l0, gl[0].host))
                word.clear()

        for g in seg:
            sz = self.esize(g.host)
            if end is not None and g.L - end > 0.16 * sz and g.text != " " and not (units and not word and units[-1].text == " "):
                flush()
                if not (units and units[-1].text.endswith(" ")):
                    units.append(Unit(" ", [], end, g.L - end, None))
            if is_complex(g.text) or (word and not g.text):
                word.append(g)
            else:
                flush()
                t = unicodedata.normalize("NFC", g.text) or ("\ufffd" if not word else "")
                units.append(Unit(t, [g], g.L, g.w, g.host))
            end = max(end, g.L + g.w) if end is not None else g.L + g.w
        flush()
        return units

    def _build_blocks(self) -> None:
        groups: list[list[Line]] = []
        order = sorted(self.lines, key=lambda l: (l.units[0].host.stream.key if l.units[0].host else "", round(l.angle, 3), -l.P, l.L0))
        for ln in order:
            best = None
            for g in reversed(groups[-40:]):
                last = g[-1]
                if last.angle != ln.angle or self._skey(last) != self._skey(ln):
                    continue
                gap = last.P - ln.P
                sz = max(last.size, ln.size)
                if not (0.8 * sz < gap < 2.05 * sz) or abs(last.size - ln.size) > 0.12 * sz:
                    continue
                if len(g) > 1 and abs(gap - (g[-2].P - last.P)) > 0.15 * sz:
                    continue
                if min(last.L1, ln.L1) - max(last.L0, ln.L0) < 0.3 * min(last.L1 - last.L0, ln.L1 - ln.L0):
                    continue
                if self._style(last) != self._style(ln):
                    continue
                l, r, c = abs(last.L0 - ln.L0), abs(last.L1 - ln.L1), abs(last.L0 + last.L1 - ln.L0 - ln.L1) / 2
                if min(l, r, c) < 0.35 * sz or (len(g) == 1 and 0 < last.L0 - ln.L0 < 4 * sz):
                    best = g
                    break
            if best is not None:
                best.append(ln)
            else:
                groups.append([ln])
        for n, g in enumerate(groups):
            align = "left"
            if len(g) > 1:
                sz = g[0].size
                sp = lambda v: max(v) - min(v)
                body = g[1:] if len(g) > 2 else g
                l, r, c = sp([x.L0 for x in body]), sp([x.L1 for x in g[:-1]]) if len(g) > 2 else 1e9, sp([(x.L0 + x.L1) / 2 for x in g])
                if l < 0.3 * sz:
                    align = "justify" if len(g) > 2 and r < 0.15 * sz else "left"
                elif c < 0.3 * sz:
                    align = "center"
                elif sp([x.L1 for x in g]) < 0.3 * sz:
                    align = "right"
            else:
                align = self._single_align(g[0])
            b = Block(f"b{n}", g, align, (g[0].P - g[-1].P) / (len(g) - 1) if len(g) > 1 else g[0].size * 1.2)
            for x in g:
                x.block = b.id
            self.blocks.append(b)

    def _single_align(self, ln: Line) -> str:
        if ln.angle:
            return "left"
        mb = deref(self.doc, inherited(self.doc, self.page_xref, "CropBox")) or deref(self.doc, inherited(self.doc, self.page_xref, "MediaBox")) or [0, 0, 612, 792]
        x0, x1 = float(deref(self.doc, mb[0])), float(deref(self.doc, mb[2]))
        left = min(l.L0 for l in self.lines)
        centred = abs((ln.L0 + ln.L1) / 2 - (x0 + x1) / 2) < 1.5
        return "center" if centred and ln.L0 - left > 2 * ln.size else "left"

    @staticmethod
    def _skey(l: Line) -> str:
        h = next((u.host for u in l.units if u.host), None)
        return h.stream.key if h else ""

    @staticmethod
    def _style(l: Line) -> tuple:
        h = next((u.host for u in l.units if u.host), None)
        return (h.gs.font.bold,) if h else ()

    # ---- lookup ----------------------------------------------------------
    def line(self, lid: str) -> Line:
        for l in self.lines:
            if l.id == lid:
                return l
        raise KeyError(lid)

    def block(self, bid: str) -> Block:
        for b in self.blocks:
            if b.id == bid:
                return b
        raise KeyError(bid)

    def to_json(self) -> dict:
        def hexc(c):
            return "#" + "".join(f"{max(0, min(255, round(x * 255))):02x}" for x in c)

        lines = []
        for l in self.lines:
            runs, pos = [], 0
            for u in l.units:
                if u.host and not (runs and u.text.isspace()):
                    gs = u.host.gs
                    f = gs.font
                    # synthetic styles written by this editor are read back from the text state
                    m = u.host.trm
                    skew = abs(m[0] * m[2] + m[1] * m[3]) / (math.hypot(m[0], m[1]) * math.hypot(m[2], m[3]) or 1)
                    st = {"font": f.name, "family": f.family, "bold": f.bold or gs.tr == 2, "italic": f.italic or skew > 0.1,
                          "size": round(self.esize(u.host), 2), "color": hexc(gs.rgb), "opacity": round(gs.ca, 3),
                          "spacing": round(gs.tc * math.hypot(m[0], m[1]), 3), "underline": u.underline,
                          "embedded": f.embedded, "subset": f.subset, "serif": f.serif, "mono": f.mono, "editable": f.editable}
                    if runs and all(runs[-1][k] == v for k, v in st.items()):
                        runs[-1]["end"] = pos + len(u.text)
                    else:
                        runs.append({"start": pos, "end": pos + len(u.text), **st})
                elif runs:
                    runs[-1]["end"] = pos + len(u.text)
                pos += len(u.text)
            lines.append({"id": l.id, "text": l.text, "quad": [[round(c, 2) for c in p] for p in l.quad], "angle": round(math.degrees(l.angle), 2),
                          "size": round(l.size, 2), "block": l.block, "runs": runs, "stops": [round(u.L - l.L0, 2) for u in l.units for _ in u.text],
                          "hidden": all(u.host.gs.tr == 3 for u in l.units if u.host)})
        blocks = []
        for b in self.blocks:
            x = b.lines[0]
            l0, l1 = min(i.L0 for i in b.lines), max(i.L1 for i in b.lines)
            q = [x.point(l0, x.P + x.asc), x.point(l1, x.P + x.asc), x.point(l1, b.lines[-1].P + b.lines[-1].desc), x.point(l0, b.lines[-1].P + b.lines[-1].desc)]
            blocks.append({"id": b.id, "lines": [i.id for i in b.lines], "align": b.align, "leading": round(b.leading, 2), "width": round(l1 - l0, 2),
                           "quad": [[round(c, 2) for c in p] for p in q], "text": block_text(b)})
        return {
            "lines": lines, "blocks": blocks,
            "images": [{"id": i.id, "quad": [[round(c, 2) for c in p] for p in i.quad], "matrix": [round(v, 5) for v in i.mat], "crop": i.crop,
                        "opacity": i.alpha, "xref": i.xref, "width": i.w, "height": i.h, "inline": i.inline} for i in self.images],
            "paths": [{"id": p.id, "bbox": [round(c, 2) for c in p.bbox], "fill": hexc(p.fill) if p.fill else None, "stroke": hexc(p.stroke) if p.stroke else None, "segs": p.segs}
                      for p in self.paths[:4000]],
        }


def block_text(b: Block) -> str:
    out = ""
    for l in b.lines:
        out += ("" if not out or out.endswith(" ") else " ") + l.text
    return out
