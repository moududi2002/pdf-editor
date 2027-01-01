"""Native editing of page content.

Principles
* only operators that paint changed glyphs are rewritten;
* inside a rewritten operator every glyph gets an explicit position and the
  text cursor is restored, so following operators are unaffected;
* unchanged glyphs keep their original character codes and font resource.
"""
from __future__ import annotations

import difflib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .content import Name, Ref, num, pdf_str, pdf_text, splice
from .fontlib import Face, FaceInfo, covers, is_complex, library, match_font, norm, variant
from .fonts import PdfFont
from .model import ID, Block, Glyph, ImageObj, Line, Mat, PageModel, PathObj, Stream, TextOp, Unit, apply, block_text, inv, mul
from .objects import EditError, add_resource, get_obj, new_obj, set_page_content, to_pdf

SKEW = 0.21


def parse_color(c: str) -> tuple[float, float, float]:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", c or "")
    if not m:
        raise EditError("Colour must look like #rrggbb")
    return tuple(int(m[1][i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


@dataclass
class PU:
    """A positioned unit of output text."""

    text: str
    g: list[list]  # [raw, dl, dp, native]
    w0: list[float]  # em advances, parallel to g
    L: float
    P: float
    w: float
    host: TextOp | None
    over: dict = field(default_factory=dict)
    src: Unit | None = None
    idx: int = -1
    underline: bool = False
    brk: bool = False


class Editor:
    def __init__(self, doc: pymupdf.Document, page_xref: int, font_dir: Path | None = None, fonts: dict | None = None, faces: dict | None = None):
        self.doc, self.page = doc, page_xref
        self.model = PageModel(doc, page_xref, fonts)
        self.lib = library(font_dir)
        self.faces: dict[str, Face] = faces if faces is not None else {}
        self.warnings: list[str] = []
        self.removed: set[int] = set()
        self.hosts: dict[int, TextOp] = {}
        self.out: list[tuple[PU, tuple[float, float]]] = []
        self.dropped_ul: set[tuple] = set()
        self.prepend = b""
        self.append: list[bytes] = []
        self.need_res: dict[tuple[str, str, str], int | Face] = {}
        self.page_rect = pymupdf.Rect(doc.page_cropbox(doc_page_index(doc, page_xref)))

    # ---- helpers ---------------------------------------------------------
    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    def face(self, info: FaceInfo) -> Face:
        f = self.faces.setdefault(info.path, Face(info))
        f.reserve(self.doc)
        return f

    @staticmethod
    def scale(t: TextOp) -> float:
        m = t.trm
        return math.hypot(m[0], m[1])

    def _kept(self, u: Unit, i: int, line: Line) -> PU:
        return PU(u.text, [[g.raw, g.L - u.L, g.P - line.P, g.native] for g in u.glyphs], [0.0] * len(u.glyphs), u.L, line.P, u.w, u.host, {}, u, i, u.underline)

    def _faced(self, text: str, host: TextOp, face: Face, over: dict, underline: bool) -> PU:
        size = over.get("size", host.gs.size)
        k = size * host.gs.tz * self.scale(host)
        esz = size * math.hypot(*host.trm[2:4])
        g, w0, pen = [], [], 0.0
        for s in face.shape(text):
            g.append([s.cid.to_bytes(2, "big"), pen + s.dx * k, s.dy * esz, s.text])
            w0.append(s.adv)
            pen += s.adv * k
        tc = over.get("tc", host.gs.tc) * host.gs.tz * self.scale(host) if not is_complex(text) else 0
        return PU(text, g, w0, 0, 0, pen + tc * len(g), host, {**over, "face": face}, underline=underline)

    def _native(self, ch: str, host: TextOp, over: dict, underline: bool) -> PU | None:
        f: PdfFont = over.get("font") or host.gs.font
        raw = f.encode(ch)
        if raw is None:
            return None
        w = f.width(int.from_bytes(raw, "big"))
        size, gs = over.get("size", host.gs.size), host.gs
        adv = (w * size + over.get("tc", gs.tc) + (gs.tw if raw == b" " else 0)) * gs.tz * self.scale(host)
        return PU(ch, [[raw, 0, 0, ch]], [w], 0, 0, adv, host, dict(over), underline=underline)

    def _new_word(self, word: str, host: TextOp, underline: bool) -> list[PU]:
        """New text in the donor's own embedded font if possible, otherwise in a matched font."""
        font = host.gs.font
        if is_complex(word):
            for l in self.model.lines:
                for u in l.units:
                    if u.text == word and u.host and u.host.gs.font is font and u.host.stream is host.stream and u.host.gs.size:
                        r = self.model.esize(host) / self.model.esize(u.host)
                        return [PU(word, [[g.raw, (g.L - u.L) * r, (g.P - l.P) * r, g.native] for g in u.glyphs], [0.0] * len(u.glyphs), 0, 0, u.w * r, host, {}, None, -1, underline)]
        else:
            pus = [self._native(c, host, {}, underline) for c in word]
            if all(pus):
                return pus  # type: ignore[return-value]
        try:
            m = match_font(self.lib, font, word, bold=font.bold or host.gs.tr == 2)
        except LookupError as e:
            raise EditError(str(e)) from e
        if not m.exact:
            why = "needs text shaping that the embedded subset cannot provide" if is_complex(word) else "has no glyphs for these characters"
            self.warn(f"Original font “{font.name}” {why}; used “{m.face.family}” ({m.reason}). Upload the original font file for an exact match.")
        face = self.face(m.face)
        return [self._faced(p, host, face, {}, underline) for p in ([word] if is_complex(word) else word)]

    def _space(self, host: TextOp, underline: bool) -> PU:
        pu = self._native(" ", host, {}, underline)
        if pu and pu.w > 0:
            return pu
        gaps = [u.w for l in self.model.lines for u in l.units if u.text == " " and not u.glyphs and abs(l.size - self.model.esize(host)) < 1]
        return PU(" ", [], [], 0, 0, sum(gaps) / len(gaps) if gaps else 0.27 * self.model.esize(host), host, {}, underline=underline)

    def build(self, units: list[tuple[Unit, Line]], new: str) -> list[PU]:
        """Diff old and new text and produce the unit sequence of the result."""
        new = unicodedata.normalize("NFC", new).replace("\r", "").replace("\t", " ")
        old = "".join(u.text for u, _ in units)
        owner = [i for i, (u, _) in enumerate(units) for _ in u.text]
        starts = []
        p = 0
        for u, _ in units:
            starts.append(p)
            p += len(u.text)
        hosted = [i for i, (u, _) in enumerate(units) if u.host]
        if not hosted:
            raise EditError("This text has no editable source")
        near = lambda i: units[min(hosted, key=lambda h: (abs(h - i), h > i))][0]
        # word-level alignment first, so that equal words are never torn apart
        tok = lambda s: re.findall(r"\s|[^\s]+", s)
        a, b = tok(old), tok(new)
        apos, bpos = [0], [0]
        for t in a:
            apos.append(apos[-1] + len(t))
        for t in b:
            bpos.append(bpos[-1] + len(t))
        mp: list[int | None] = [None] * len(new)
        donor: list[int] = [0] * len(new)
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            o0, o1, n0, n1 = apos[i1], apos[i2], bpos[j1], bpos[j2]
            if op == "equal":
                for k in range(n1 - n0):
                    mp[n0 + k] = o0 + k
            else:
                for op2, p1, p2, q1, q2 in difflib.SequenceMatcher(None, old[o0:o1], new[n0:n1], autojunk=False).get_opcodes():
                    for k in range(q1, q2):
                        if op2 == "equal":
                            mp[n0 + k] = o0 + p1 + k - q1
                        else:
                            d = o0 + p1 if op2 == "replace" else max(0, o0 + p1 - 1)
                            donor[n0 + k] = owner[min(d, len(owner) - 1)] if owner else 0
        out: list[PU] = []
        for m in re.finditer(r"\n|[^\S\n]|[^\s]+", new):
            s, e = m.span()
            if m[0] == "\n":
                out.append(PU("\n", [], [], 0, 0, 0, None, brk=True))
                continue
            # sub-split a word into complex-script runs and the rest
            for sub in re.finditer(r"[\u0590-\u08ff\u0900-\u0dff\u0e00-\u109f\u200c\u200d]+|[^\u0590-\u08ff\u0900-\u0dff\u0e00-\u109f\u200c\u200d]+", m[0]):
                i, end = s + sub.start(), s + sub.end()
                plan: list = []
                while i < end:
                    j = mp[i]
                    if j is not None:
                        ui = owner[j]
                        u, ln = units[ui]
                        n = len(u.text)
                        if starts[ui] == j and i + n <= end and all(mp[i + k] == j + k for k in range(n)):
                            plan.append(("keep", ui))
                            i += n
                            continue
                    plan.append(("new", new[i], owner[j] if j is not None else donor[i]))
                    i += 1
                news = [x for x in plan if x[0] == "new"]
                if not news:
                    out += [self._kept(units[x[1]][0], x[1], units[x[1]][1]) for x in plan]
                    continue
                d = near(news[0][2])
                if sub[0].isspace():
                    out.append(self._space(d.host, d.underline))
                    continue
                if not is_complex(sub[0]):
                    made = [self._native(x[1], near(x[2]).host, {}, near(x[2]).underline) if x[0] == "new" else self._kept(units[x[1]][0], x[1], units[x[1]][1]) for x in plan]
                    if all(made):
                        out += made  # type: ignore[arg-type]
                        continue
                out += self._new_word(sub[0], d.host, d.underline)
        return out

    # ---- styling ---------------------------------------------------------
    def restyle(self, pu: PU, st: dict) -> PU:
        if not pu.host:
            return pu
        host, gs = pu.host, pu.host.gs
        font: PdfFont = pu.over.get("font") or gs.font
        over = dict(pu.over)
        s = self.scale(host)
        if st.get("size"):
            size = float(st["size"])
            if not 0.5 <= size <= 2000:
                raise EditError("Font size must be between 0.5 and 2000")
            new = gs.size * size / (self.model.esize(host) or 1)
            r = new / (over.get("size", gs.size) or 1)
            over["size"] = new
            for g in pu.g:
                g[1] *= r
                g[2] *= r
            pu.w *= r
        if st.get("color"):
            over["color"] = parse_color(st["color"])
        if st.get("opacity") is not None:
            over["alpha"] = max(0.0, min(1.0, float(st["opacity"])))
        if st.get("spacing") is not None and not is_complex(pu.text):
            tc = float(st["spacing"]) / (s * gs.tz or 1)
            pu.w += (tc - over.get("tc", gs.tc)) * gs.tz * s * len(pu.g)
            over["tc"] = tc
        if st.get("underline") is not None:
            pu.underline = bool(st["underline"])
        pu.over = over
        if any(st.get(k) is not None for k in ("font", "bold", "italic")) and pu.text.strip():
            m = host.trm
            skew = (m[0] * m[2] + m[1] * m[3]) / (math.hypot(m[0], m[1]) * math.hypot(m[2], m[3]) or 1)
            was_b, was_i = font.bold or gs.tr == 2, font.italic or skew > 0.1
            b = bool(st["bold"]) if st.get("bold") is not None else was_b
            i = bool(st["italic"]) if st.get("italic") is not None else was_i
            fam = st.get("font")
            if fam and norm(fam) == norm(font.family):
                fam = None
            if fam or b != was_b or i != was_i:
                pu = self._reface(pu, font, fam, b, i, was_b, was_i, skew)
        return pu

    def _reface(self, pu: PU, font: PdfFont, fam: str | None, b: bool, i: bool, was_b: bool, was_i: bool, skew: float) -> PU:
        host, over = pu.host, dict(pu.over)
        gs = host.gs
        over.pop("face", None)
        undo = {"tr": 0} if gs.tr == 2 else {}
        if skew > 0.1:
            undo["skew"] = -skew
        if not fam:
            if font.bold == b and font.italic == i and undo:  # remove our synthetic style
                pu.over.update(undo)
                return pu
            # 1. a sibling font that the document already embeds
            fonts = (get_res(self.doc, host.stream).get("Font") or {}) if not is_complex(pu.text) else {}
            for res, ref in fonts.items():
                if isinstance(ref, Ref):
                    cand = self.model.fonts.get(ref.num) or self.model.fonts.setdefault(ref.num, PdfFont(self.doc, ref.num))
                    if cand.bold == b and cand.italic == i and norm(cand.family) == norm(font.family) and all(cand.encode(c) for c in pu.text):
                        pus = [self._native(c, host, {**over, **undo, "font": cand, "res": res}, pu.underline) for c in pu.text]
                        if len(pus) == 1 and pus[0]:
                            pus[0].src, pus[0].idx = None, pu.idx
                            return pus[0]
            # 2. the real family from the font library
            v = variant(self.lib, font.family, b, i, pu.text)
            if v and v.bold == b and v.italic == i:
                return self._faced(pu.text, host, self.face(v), {**over, **undo}, pu.underline)
            # 3. synthesise from the original glyphs: shape and widths stay the original
            if (b or not font.bold) and (i or not font.italic) and "face" not in pu.over:
                if b and not font.bold:
                    over["synb"] = True
                elif gs.tr == 2:
                    over["tr"] = 0
                if i and not font.italic and skew <= 0.1:
                    over["skew"] = SKEW
                elif not i and skew > 0.1:
                    over["skew"] = -skew
                pu.over = over
                self.warn(f"“{font.name}” has no {'bold' if b else ''}{' ' if b and i else ''}{'italic' if i else ''} file available; the style was synthesised from the original glyphs.")
                return pu
        try:
            if fam:
                v = variant(self.lib, fam, b, i, pu.text)
                if not v:
                    m = match_font(self.lib, None, pu.text, b, i)
                    self.warn(f"“{fam}” cannot display “{pu.text}”; used “{m.face.family}”.")
                    v = m.face
            else:
                m = match_font(self.lib, font, pu.text, b, i)
                if not m.exact:
                    self.warn(f"No {'bold' if b else 'regular'} version of “{font.name}” is available; used “{m.face.family}” ({m.reason}).")
                v = m.face
        except LookupError as e:
            raise EditError(str(e)) from e
        return self._faced(pu.text, host, self.face(v), {**over, **undo}, pu.underline)

    def _apply_style(self, seq: list[PU], style: dict | None, rng: list | None) -> list[PU]:
        if not style:
            return seq
        pos, out = 0, []
        for pu in seq:
            n = len(pu.text)
            hit = rng is None or (pos < rng[1] and pos + n > rng[0])
            out.append(self.restyle(pu, style) if hit and pu.host else pu)
            pos += n
        return out

    # ---- layout ----------------------------------------------------------
    @staticmethod
    def _flow(seq: list[PU], start: float) -> None:
        prev = None
        for pu in seq:
            if prev is None:
                pu.L = start
            elif pu.src and prev.src and pu.idx == prev.idx + 1:
                pu.L = prev.L + (pu.src.L - prev.src.L) + (prev.w - prev.src.w)
            else:
                pu.L = prev.L + prev.w
            prev = pu

    def _take(self, lines: list[Line]) -> None:
        for l in lines:
            for u in l.units:
                for g in u.glyphs:
                    for x in [g, *g.shadows]:
                        if id(x) in self.removed:
                            raise EditError("The same text was targeted twice")
                        self.removed.add(id(x))
                        self.hosts[id(x.host)] = x.host
            for ul in self.model.underlines:
                dx, dy = l.dir
                mid = ((ul.p0[0] + ul.p1[0]) * dx + (ul.p0[1] + ul.p1[1]) * dy) / 2
                pp = -ul.p0[0] * dy + ul.p0[1] * dx
                if l.L0 - 1 <= mid <= l.L1 + 1 and -0.35 * l.size < pp - l.P < 0.02 * l.size:
                    self.dropped_ul.add((ul.stream.key, *ul.span))

    def _emit(self, seq: list[PU], d: tuple[float, float]) -> None:
        for pu in seq:
            if pu.brk:
                continue
            self.out.append((pu, d))
            if pu.src:
                for g in pu.src.glyphs:
                    for sh in g.shadows:
                        self.out.append((PU(sh.text, [[sh.raw, 0, 0, sh.native]], [0], sh.L - pu.src.L + pu.L, sh.P + pu.P - g.P, sh.w, sh.host, {k: v for k, v in pu.over.items() if k in ("size", "color", "alpha")}), d))

    def edit_line(self, lid: str, text: str | None = None, style: dict | None = None, rng: list | None = None, align: str | None = None) -> None:
        line = self._line(lid)
        units = [(u, line) for u in line.units]
        seq = self.build(units, line.text if text is None else text.replace("\n", " "))
        seq = self._apply_style(seq, style, rng)
        self._take([line])
        if not seq:
            return
        while len(seq) > 1 and not seq[-1].text.strip() and seq[-1].src is None:
            seq.pop()
        self._flow(seq, line.L0 if seq[0].idx <= 0 else line.L0)
        end = max(p.L + p.w for p in seq)
        blk = self.model.block(line.block)
        mode = align or blk.align
        shift = {"center": (line.L1 - end) / 2, "right": line.L1 - end}.get(mode, 0.0)
        if align and len(blk.lines) == 1:  # explicit alignment of a lone line: align inside the page's text column
            l0, l1 = self.column()
            w = end - line.L0
            shift = {"left": l0, "center": (l0 + l1 - w) / 2, "right": l1 - w}.get(align, line.L0) - line.L0
        if mode == "justify" and not align and line is not blk.lines[-1]:
            sp = [p for p in seq if p.text == " "]
            extra = line.L1 - end
            if sp and abs(extra) < 0.35 * line.size * len(sp):
                acc = 0.0
                for p in seq:
                    p.L += acc
                    acc += extra / len(sp) if p.text == " " else 0
        for p in seq:
            p.L += shift
            p.P = line.P
        b_end = max(x.L1 for x in blk.lines)
        if max(p.L + p.w for p in seq) > max(b_end, line.L1) + 0.5 and not line.angle and max(p.L + p.w for p in seq) > self.page_rect.x1 - 2:
            self.warn("The edited line now runs past the page edge. Edit it as a paragraph to re-wrap it.")
        self._emit(seq, line.dir)

    def column(self) -> tuple[float, float]:
        ls = [l for l in self.model.lines if not l.angle]
        return (min(l.L0 for l in ls), max(l.L1 for l in ls)) if ls else (self.page_rect.x0 + 72, self.page_rect.x1 - 72)

    def edit_block(self, bid: str, text: str | None = None, style: dict | None = None, rng: list | None = None, width: float | None = None, align: str | None = None, leading: float | None = None) -> None:
        try:
            blk = self.model.block(bid)
        except KeyError:
            raise EditError("Paragraph not found; the page changed") from None
        units: list[tuple[Unit, Line]] = []
        firsts = []
        for l in blk.lines:
            if units and not units[-1][0].text.endswith(" "):
                units.append((Unit(" ", [], 0, 0.27 * l.size, None), l))
            firsts.append(len(units))
            units += [(u, l) for u in l.units]
        seq = self.build(units, block_text(blk) if text is None else text)
        seq = self._apply_style(seq, style, rng)
        self._take(blk.lines)
        if not seq:
            return
        base = [l.L0 for l in blk.lines]
        x0 = min(base[1:]) if len(base) > 1 else base[0]
        x1 = max(l.L1 for l in blk.lines)
        W = width or (x1 - x0)
        mode = align or blk.align
        indent = base[0] - x0 if mode in ("left", "justify") and not align else 0.0
        free = width is None and align is None and leading is None and not (style and (style.get("size") or style.get("font") or style.get("bold") is not None or style.get("spacing") is not None))
        lead = leading or blk.leading
        rows: list[tuple[list[PU], int]] = []  # (units, original line index if verbatim)
        pos, n = 0, len(seq)
        while pos < n:
            li = next((k for k, f in enumerate(firsts) if seq[pos].idx == f and seq[pos].src), -1)
            if free and li >= 0:
                ln = blk.lines[li].units
                chunk = seq[pos : pos + len(ln)]
                after = seq[pos + len(ln)] if pos + len(ln) < n else None
                if [c.idx for c in chunk] == list(range(firsts[li], firsts[li] + len(ln))) and all(c.src for c in chunk) and (after is None or after.text.isspace() or ln[-1].text == " "):
                    rows.append((chunk, li))
                    pos += len(ln)
                    if pos < n and seq[pos].text == " ":
                        pos += 1
                    continue
            avail = W - (indent if not rows else 0) + 0.5
            best = end = pos
            x = 0.0
            prev = None
            while end < n and not seq[end].brk:
                pu = seq[end]
                step = (pu.src.L - prev.src.L + prev.w - prev.src.w) if prev and pu.src and prev.src and pu.idx == prev.idx + 1 and pu.src.glyphs and prev.src.glyphs else (prev.w if prev else 0)
                x += step
                if pu.text != " " and x + pu.w > avail and best > pos:
                    break
                prev = pu
                end += 1
                if pu.text == " " or end == n or seq[end].brk or seq[end].text == " " or pu.text == "-":
                    best = end
            hard = end >= n or seq[end].brk
            stop = end if hard else best
            rows.append((seq[pos:stop], -1 if not hard else -2))
            pos = stop
            while pos < n and seq[pos].text == " ":
                pos += 1
            if pos < n and seq[pos].brk:
                pos += 1
        for r, (row, li) in enumerate(rows):
            while row and row[-1].text == " ":
                row.pop()
            while row and row[0].text == " ":
                row.pop(0)
            P = blk.lines[r].P if r < len(blk.lines) and not leading else blk.lines[0].P - lead * r if leading else blk.lines[-1].P - lead * (r - len(blk.lines) + 1)
            if not row:
                continue
            if li >= 0:
                for p in row:
                    p.L = p.src.L  # type: ignore[union-attr]
            else:
                ind = indent if r == 0 else 0.0
                self._flow(row, x0 + ind)
                if blk.align == "justify":  # stretched spaces must not leak into re-wrapped lines
                    for p in row:
                        if p.text == " ":
                            f = p.host.gs.font if p.host else blk.lines[0].units[0].host.gs.font
                            sp_raw = f.encode(" ")
                            natural = f.width(int.from_bytes(sp_raw, "big")) if sp_raw else 0.25
                            p.src, p.w = None, natural * blk.lines[0].size
                # former line ends carry no usable gap, so place those by width
                self._reflow_joins(row, x0 + ind)
                w = max(p.L + p.w for p in row) - row[0].L
                if mode == "justify" and li == -1:
                    sp = [p for p in row if p.text == " "]
                    extra, acc = W - ind - w, 0.0
                    if sp and extra > 0:
                        for p in row:
                            p.L += acc
                            acc += extra / len(sp) if p.text == " " else 0
                elif mode in ("center", "right"):
                    sh = (W - w) / (2 if mode == "center" else 1)
                    for p in row:
                        p.L += sh
            for p in row:
                p.P = P
            self._emit(row, blk.lines[0].dir)
        if len(rows) > len(blk.lines):
            self.warn(f"The paragraph grew by {len(rows) - len(blk.lines)} line(s); check that it does not overlap the content below.")

    @staticmethod
    def _reflow_joins(row: list[PU], start: float) -> None:
        x, prev = start, None
        for p in row:
            if prev is not None:
                linked = p.src and prev.src and p.idx == prev.idx + 1 and p.src.host and prev.src.host
                x = prev.L + (p.src.L - prev.src.L + prev.w - prev.src.w if linked else prev.w)
            p.L = x
            prev = p

    def _line(self, lid: str) -> Line:
        try:
            return self.model.line(lid)
        except KeyError:
            raise EditError("Text not found; the page changed") from None

    def move_lines(self, ids: list[str], dx: float, dy: float) -> None:
        for lid in ids:
            l = self._line(lid)
            seq = [self._kept(u, i, l) for i, u in enumerate(l.units)]
            self._take([l])
            a, b = dx * l.dir[0] + dy * l.dir[1], -dx * l.dir[1] + dy * l.dir[0]
            for p in seq:
                p.L, p.P = p.L + a, l.P + b
            self._emit(seq, l.dir)

    def delete_lines(self, ids: list[str]) -> None:
        self._take([self._line(i) for i in ids])

    def replace_all(self, find: str, repl: str, case: bool = False, whole: bool = False, regex: bool = False) -> int:
        pat = find if regex else re.escape(unicodedata.normalize("NFC", find)).replace(r"\ ", r"\s+")
        if whole:
            pat = rf"(?<!\w){pat}(?!\w)"
        try:
            rx = re.compile(pat, 0 if case else re.I)
        except re.error as e:
            raise EditError(f"Invalid pattern: {e}") from e
        sub = (lambda m: m.expand(repl)) if regex else (lambda m: repl)
        count = 0
        for blk in self.model.blocks:
            bt = block_text(blk)
            hits = [m for m in rx.finditer(bt) if m[0]]
            if not hits:
                continue
            count += len(hits)
            inline = sum(len([m for m in rx.finditer(l.text) if m[0]]) for l in blk.lines)
            grows = max(0, len(repl) - len(find)) * blk.lines[0].size * 0.5
            if inline == len(hits) and (len(blk.lines) == 1 or grows < 0.5 * blk.lines[0].size):
                for l in blk.lines:
                    if any(m[0] for m in rx.finditer(l.text)):
                        self.edit_line(l.id, rx.sub(sub, l.text))
            else:
                self.edit_block(blk.id, rx.sub(sub, bt))
        return count

    # ---- new text --------------------------------------------------------
    def draw_text(self, x: float, y: float, text: str, size: float = 12, color: str = "#000000", font: str | None = None, bold: bool = False, italic: bool = False,
                  width: float | None = None, align: str = "left", leading: float | None = None, opacity: float = 1, angle: float = 0, underline: bool = False,
                  tag: str = "", under: bool = False, hidden: bool = False, fit: float | None = None, spacing: float = 0) -> dict:
        """Adds text as ordinary page content. (x, y) is the first baseline's start."""
        rgb = parse_color(color)
        rows: list[list[tuple[str, Face | None, list, float]]] = []
        for para in unicodedata.normalize("NFC", text).replace("\r", "").split("\n"):
            row: list = []
            cur = 0.0
            for tok in re.findall(r"\s|[^\s]+", para) or [""]:
                pieces = []
                for sub in re.findall(r"[\u0590-\u08ff\u0900-\u0dff\u0e00-\u109f\u200c\u200d]+|[^\u0590-\u08ff\u0900-\u0dff\u0e00-\u109f\u200c\u200d]+", tok):
                    info = variant(self.lib, font, bold, italic, sub) if font else None
                    if not info:
                        try:
                            info = match_font(self.lib, None, sub, bold, italic).face
                        except LookupError as e:
                            raise EditError(str(e)) from e
                        if font and sub.strip():
                            self.warn(f"“{font}” cannot display “{sub}”; used “{info.family}”.")
                    f = self.face(info)
                    sh = f.shape(sub)
                    pieces.append((sub, f, sh, sum(s.adv for s in sh) * size + spacing * len(sh)))
                w = sum(p[3] for p in pieces)
                if width and cur + w > width + 0.01 and row and tok.strip():
                    rows.append(row)
                    row, cur = [], 0.0
                row += pieces
                cur += w
            rows.append(row)
        lead = leading or size * 1.25
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)
        out = [f"{num(rgb[0])} {num(rgb[1])} {num(rgb[2])} rg"]
        if opacity < 1:
            out.append(f"/{self._alpha('p', opacity)} gs")
        out.append("BT")
        if hidden:
            out.append("3 Tr")
        if spacing:
            out.append(f"{num(spacing)} Tc")
        uls, maxw = [], 0.0
        for r, row in enumerate(rows):
            while row and not row[-1][0].strip():
                row.pop()
            w = sum(p[3] for p in row)
            tz = 1.0
            if fit and w:
                tz = max(0.05, fit / w)
                out.append(f"{num(tz * 100)} Tz")
            maxw = max(maxw, w * tz)
            ox = {"center": ((width or 0) - w) / 2, "right": (width or 0) - w}.get(align, 0.0)
            oy = -lead * r
            px, py = x + ox * ca - oy * sa, y + ox * sa + oy * ca
            out.append(f"{num(ca)} {num(sa)} {num(-sa)} {num(ca)} {num(px)} {num(py)} Tm")
            for txt, f, sh, _ in row:
                self.need_res[("p", "Font", f.resource)] = f
                out.append(f"/{f.resource} {num(size)} Tf")
                wrap = "".join(s.text for s in sh) != txt or any(not s.text for s in sh)
                if wrap:
                    out.append(f"/Span<</ActualText {pdf_text(txt)}>>BDC")
                pen = tgt = 0.0
                arr: list[str] = []
                rise = 0.0
                for s in sh:
                    if abs(s.dy - rise) > 1e-4:
                        if arr:
                            out.append("[" + "".join(arr) + "]TJ")
                            arr = []
                        out.append(f"{num(s.dy * size)} Ts")
                        rise = s.dy
                    d = tgt + s.dx - pen
                    if abs(d) > 1e-4:
                        arr.append(num(-d * 1000))
                        pen += d
                    arr.append(f"<{s.cid:04X}>")
                    pen += s.adv
                    tgt += s.adv
                if abs(tgt - pen) > 1e-4:
                    arr.append(num(-(tgt - pen) * 1000))
                out.append("[" + "".join(arr) + "]TJ")
                if rise:
                    out.append("0 Ts")
                if wrap:
                    out.append("EMC")
            if underline and w:
                uls.append((px, py, w))
        out.append("ET")
        body = "\n".join(out)
        for px, py, w in uls:
            body += "\n" + self._ul_path((px, py), (ca, sa), 0, w, size, rgb, ID)
        if tag == "OCR":
            body = f"/Span<</PE/OCR>>BDC\nq\n{body}\nQ\nEMC"
        elif tag:
            body = f"/Artifact<</Type/Pagination/PE/{tag}>>BDC\nq\n{body}\nQ\nEMC"
        else:
            body = f"q\n{body}\nQ"
        if under:
            self.prepend += body.encode() + b"\n"
        else:
            self.append.append(body.encode())
        return {"width": maxw, "height": lead * len(rows), "lines": len(rows)}

    def _ul_path(self, origin: tuple, d: tuple, l0: float, l1: float, size: float, rgb: tuple, ctm: Mat) -> str:
        t, off = 0.05 * size, -0.13 * size
        im = inv(ctm)
        pts = []
        for l, p in ((l0, off), (l1, off), (l1, off - t), (l0, off - t)):
            pts.append(apply(im, origin[0] + l * d[0] - p * d[1], origin[1] + l * d[1] + p * d[0]))
        s = " ".join(f"{num(x)} {num(y)} {'m' if k == 0 else 'l'}" for k, (x, y) in enumerate(pts))
        return f"/Artifact<</Type/Layout/PE/UL>>BDC q {num(rgb[0])} {num(rgb[1])} {num(rgb[2])} rg {s} h f Q EMC"

    def _alpha(self, key: str, a: float) -> str:
        name = f"PEA{round(a * 1000)}"
        if (key, "ExtGState", name) not in self.need_res:
            self.need_res[(key, "ExtGState", name)] = new_obj(self.doc, {"Type": Name("ExtGState"), "ca": round(a, 3), "CA": round(a, 3)})
        return name

    # ---- images and paths ------------------------------------------------
    def image(self, iid: str) -> ImageObj:
        for i in self.model.images:
            if i.id == iid:
                return i
        raise EditError("Image not found; the page changed")

    def set_image(self, iid: str, matrix: list | None = None, crop: list | None = None, opacity: float | None = None, xref: int | None = None) -> None:
        im = self.image(iid)
        if im.inline:
            self._promote_inline(im)
        mat: Mat = tuple(map(float, matrix)) if matrix else im.mat  # type: ignore[assignment]
        if len(mat) != 6 or abs(mat[0] * mat[3] - mat[1] * mat[2]) < 1e-6:
            raise EditError("Invalid image size")
        crop = [max(0.0, min(1.0, float(v))) for v in crop] if crop else im.crop
        if crop[2] - crop[0] < 0.005 or crop[3] - crop[1] < 0.005:
            raise EditError("Crop area is too small")
        alpha = im.alpha if opacity is None else max(0.0, min(1.0, float(opacity)))
        st, name = im.stream, im.name
        if xref:
            name = f"PEI{xref}"
            self.need_res[(st.key, "XObject", name)] = xref
        q = [apply(mat, *p) for p in ((crop[0], crop[1]), (crop[2], crop[1]), (crop[2], crop[3]), (crop[0], crop[3]))]
        bb = [min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)]
        outer, at = im.outer, None
        if not inside(bb, im.clip):
            outer, at = self._escape(st, im.qlevel, bb, im.outer)
        m = mul(mat, inv(outer))
        body = f"/PEImg<</Crop[{' '.join(num(c) for c in crop)}]/Alpha {num(alpha)}>>BDC q "
        if alpha < 1 or im.alpha < 1:
            body += f"/{self._alpha(st.key, alpha)} gs "
        body += " ".join(num6(v) for v in m) + " cm "
        if crop != [0, 0, 1, 1]:
            body += f"{num6(crop[0])} {num6(crop[1])} {num6(crop[2] - crop[0])} {num6(crop[3] - crop[1])} re W n "
        body += f"/{name} Do Q EMC"
        if at is None:
            st.edits[im.span] = body.encode()
        else:
            st.edits[im.span] = b""
            st.after[at] = st.after.get(at, b"") + b"\n" + body.encode()

    def _promote_inline(self, im: ImageObj) -> None:
        """Inline images cannot be shared or replaced, so turn one into an XObject first."""
        op = im.stream.ops[im.span[0]]
        long = {"BPC": "BitsPerComponent", "CS": "ColorSpace", "D": "Decode", "DP": "DecodeParms", "F": "Filter", "H": "Height", "IM": "ImageMask", "I": "Interpolate", "W": "Width"}
        vals = {"G": "DeviceGray", "RGB": "DeviceRGB", "CMYK": "DeviceCMYK", "I": "Indexed", "AHx": "ASCIIHexDecode", "A85": "ASCII85Decode", "LZW": "LZWDecode", "Fl": "FlateDecode", "RL": "RunLengthDecode", "CCF": "CCITTFaxDecode", "DCT": "DCTDecode"}
        ex = lambda v: Name(vals.get(v, v)) if isinstance(v, Name) else [ex(x) for x in v] if isinstance(v, list) else v
        d = {long.get(k, k): ex(v) for k, v in op.args[0].items()}
        if isinstance(d.get("ColorSpace"), Name):
            cs = (im.stream.res.get("ColorSpace") or {})
            if isinstance(cs, dict) and d["ColorSpace"] in cs:
                d["ColorSpace"] = cs[d["ColorSpace"]]
        raw = im.stream.data[op.start : op.end]
        body = raw[re.search(rb"\bID[\x00\t\n\r ]", raw).end() : -3]  # type: ignore[union-attr]
        d.update({"Type": Name("XObject"), "Subtype": Name("Image")})
        x = new_obj(self.doc, d)
        self.doc.update_stream(x, body, new=True, compress=False)
        obj = {**d, "Length": len(body)}
        self.doc.update_object(x, to_pdf(obj))
        im.xref, im.name, im.inline = x, f"PEI{x}", False
        self.need_res[(im.stream.key, "XObject", im.name)] = x

    def delete_image(self, iid: str) -> None:
        im = self.image(iid)
        im.stream.edits[im.span] = b""

    def add_image(self, xref: int, matrix: list) -> None:
        name = f"PEI{xref}"
        self.need_res[("p", "XObject", name)] = xref
        self.append.append(f"/PEImg<</Crop[0 0 1 1]/Alpha 1>>BDC q {' '.join(num6(float(v)) for v in matrix)} cm /{name} Do Q EMC".encode())

    def path(self, pid: str) -> PathObj:
        for p in self.model.paths:
            if p.id == pid:
                return p
        raise EditError("Shape not found; the page changed")

    def delete_path(self, pid: str) -> None:
        p = self.path(pid)
        p.stream.edits[p.span] = b""

    def move_path(self, pid: str, dx: float, dy: float) -> None:
        p = self.path(pid)
        m = mul(mul(p.ctm, (1, 0, 0, 1, dx, dy)), inv(p.ctm))
        if not inside([p.bbox[0] + dx, p.bbox[1] + dy, p.bbox[2] + dx, p.bbox[3] + dy], p.clip):
            self.warn("Part of the shape lies under a clipping area of the original page and may be hidden.")
        src = p.stream.data[p.stream.ops[p.span[0]].start : p.stream.ops[p.span[1]].end]
        p.stream.edits[p.span] = b"q " + " ".join(num6(v) for v in m).encode() + b" cm " + src + b" Q"

    def remove_artifacts(self, kinds: set[str]) -> int:
        n = 0
        for st, a, b, props in self.model.artifacts:
            k = str(props.get("PE") or props.get("Subtype") or "")
            if k in kinds:
                st.edits[(a, b)] = b""
                n += 1
        return n

    def _escape(self, st: Stream, levels: tuple, bb: list, outer: Mat) -> tuple[Mat, int | None]:
        """Find where the object can be drawn without its original clip."""
        for qi, ctm, clip in reversed(levels):
            if inside(bb, clip) and qi in st.qmatch:
                return ctm, st.qmatch[qi]
        self.warn("Part of the object lies under a clipping area of the original page and may be hidden.")
        return outer, None

    # ---- emission --------------------------------------------------------
    def _geom(self, t: TextOp, d: tuple[float, float]) -> tuple[float, float, float, float, float]:
        m = t.trm
        x, y = m[4], m[5]
        return (x * d[0] + y * d[1], -x * d[1] + y * d[0], m[0] * d[0] + m[1] * d[1], m[2] * d[0] + m[3] * d[1], -m[2] * d[1] + m[3] * d[0])

    def _rewrite(self, t: TextOp, items: list[tuple[PU, tuple[float, float]]], need_pen: bool) -> bytes:
        gs, key = t.gs, t.stream.key
        out: list[str] = []
        native = {"font": (gs.fontres, gs.size), "tc": gs.tc, "fill": None, "alpha": None, "syn": None, "rise": gs.ts, "skew": 0.0}
        cur = dict(native)
        pen = 0.0
        arr: list[str] = []
        buf = bytearray()

        def flush_str() -> None:
            if buf:
                arr.append(pdf_str(bytes(buf)))
                buf.clear()

        def flush() -> None:
            flush_str()
            if arr:
                out.append("[" + "".join(arr) + "]TJ")
                arr.clear()

        def set_state(want: dict) -> None:
            nonlocal pen
            for k, v in want.items():
                if cur[k] == v:
                    continue
                flush()
                if k == "font":
                    out.append(f"/{v[0]} {num(v[1])} Tf" if v[0] != gs.fontres else f"{to_pdf(Name(v[0]))} {num(v[1])} Tf")
                elif k == "tc":
                    out.append(f"{num(v)} Tc")
                elif k == "rise":
                    out.append(f"{num(v)} Ts")
                elif k == "fill":
                    out.append(gs.fill.decode("latin-1") if v is None else " ".join(num(c) for c in v) + " rg")
                elif k == "alpha":
                    out.append(f"/{self._alpha(key, gs.ca if v is None else v)} gs")
                elif k == "syn":
                    if v is None:
                        out.append(f"{gs.tr} Tr {num(gs.lw)} w {gs.stroke.decode('latin-1')}")
                    elif v[0] == "off":
                        out.append("0 Tr")
                    else:
                        out.append(f"2 Tr {num(v[1])} w " + " ".join(num(c) for c in v[2]) + " RG")
                elif k == "skew":
                    if v:
                        m = mul((1, 0, v, 1, pen, 0), t.tm)
                        out.append(" ".join(num6(c) for c in m) + " Tm")
                    else:
                        out.append(" ".join(num6(c) for c in t.tlm) + " Tm")
                        back = mul(t.tm, inv(t.tlm))[4]
                        if abs(pen + back) > 1e-6:
                            denom = cur["font"][1] * gs.tz / 1000
                            arr.append(num(-(pen + back) / denom))
                cur[k] = v

        items = sorted(items, key=lambda it: (-round(it[0].P, 1), it[0].L))
        for pu, d in items:
            if not pu.g:
                continue
            L0, P0, s, sk, sv = self._geom(t, d)
            over = pu.over
            size = over.get("size", gs.size)
            face: Face | None = over.get("face")
            res = face.resource if face else over.get("res", gs.fontres)
            if face:
                self.need_res[(key, "Font", res)] = face
            col = over.get("color")
            syn = None
            if over.get("synb"):
                syn = ("on", round(0.032 * abs(size) * math.hypot(*t.tm[2:4]), 4), col or gs.rgb)
            elif over.get("tr") == 0:
                syn = ("off",)
            elif gs.tr == 2 and col:
                syn = ("on", gs.lw, col)
            base = {"font": (res, size), "tc": over.get("tc", gs.tc), "fill": col, "alpha": over.get("alpha"), "syn": syn, "skew": over.get("skew", 0.0)}
            actual = bool(pu.text) and "".join(g[3] for g in pu.g) != pu.text
            if actual:
                flush()
                out.append(f"/Span<</ActualText {pdf_text(pu.text)}>>BDC")
            for gi, (raw, dl, dp, _) in enumerate(pu.g):
                rise = (pu.P + dp - P0) / sv
                off = (pu.L + dl - L0 - rise * sk) / s
                if abs(rise - gs.ts) < 2e-3:
                    rise = gs.ts
                # leaving/entering a skewed segment needs the pen, so settle that first
                if cur["skew"] != base["skew"]:
                    if base["skew"]:
                        flush()
                        pen = off
                    set_state({"skew": base["skew"]})
                set_state({**base, "rise": round(rise, 4)})
                denom = size * gs.tz / 1000
                adj = (off - pen) / denom if denom else 0
                if abs(adj) > 0.05:
                    flush_str()
                    arr.append(num(-adj))
                    pen = off
                buf += raw
                w = face_width(face, raw, pu, gi) if face else (over.get("font") or gs.font).width(int.from_bytes(raw, "big"))
                pen += (w * size + cur["tc"] + (gs.tw if raw == b" " else 0)) * gs.tz
            if actual:
                flush()
                out.append("EMC")
        flush()
        set_state(native)
        if need_pen and abs(pen - t.total) > 1e-4 and gs.size * gs.tz:
            arr.append(num(-(t.total - pen) * 1000 / (gs.size * gs.tz)))
        flush()
        return t.prefix + "\n".join(out).encode("latin-1")

    def _detached(self, t: TextOp, pu: PU, d: tuple[float, float], ctm: Mat) -> bytes:
        """Full-state copy of a unit, for use outside its original clip."""
        gs, key, over = t.gs, t.stream.key, pu.over
        size, face = over.get("size", gs.size), over.get("face")
        res = face.resource if face else over.get("res", gs.fontres)
        if face:
            self.need_res[(key, "Font", res)] = face
        L0, P0, s, sk, sv = self._geom(t, d)
        col = over.get("color")
        o = ["q BT", f"{to_pdf(Name(res))} {num(size)} Tf {num(gs.tz * 100)} Tz {0 if over.get('tr') == 0 else 2 if over.get('synb') else gs.tr} Tr 0 Tc 0 Tw",
             " ".join(num(c) for c in col) + " rg" if col else gs.fill.decode("latin-1")]
        if over.get("synb") or gs.tr == 2:
            o.append(" ".join(num(c) for c in (col or gs.rgb)) + f" RG {num(0.032 * abs(size) * math.hypot(*t.tm[2:4]))} w")
        a = over.get("alpha", gs.ca)
        if a < 1:
            o.append(f"/{self._alpha(key, a)} gs")
        actual = "".join(g[3] for g in pu.g) != pu.text
        if actual:
            o.append(f"/Span<</ActualText {pdf_text(pu.text)}>>BDC")
        for raw, dl, dp, _ in pu.g:
            rise = (pu.P + dp - P0) / sv
            off = (pu.L + dl - L0 - rise * sk) / s
            m = mul(mul(mul((1, 0, over.get("skew", 0), 1, off, rise), t.tm), gs.ctm), inv(ctm))
            o.append(" ".join(num6(c) for c in m) + f" Tm {pdf_str(raw)} Tj")
        if actual:
            o.append("EMC")
        o.append("ET Q")
        return "\n".join(o).encode("latin-1")

    def _flush_text(self) -> None:
        if not self.hosts and not self.out:
            return
        # an edit inside an /ActualText span invalidates it: rewrite the whole span
        drop_actual: set[tuple[str, int]] = {(t.stream.key, t.actual) for t in self.hosts.values() if t.actual >= 0}
        extra: dict[int, list] = {}
        by_host: dict[int, list] = {}
        for pu, d in self.out:
            if pu.host:
                by_host.setdefault(id(pu.host), []).append((pu, d))
        for t in self.model.textops:
            if t.actual >= 0 and (t.stream.key, t.actual) in drop_actual:
                self.hosts.setdefault(id(t), t)
        pos = {id(g): (u, l) for l in self.model.lines for u in l.units for g in u.glyphs}
        for hid, t in self.hosts.items():
            done: set[int] = set()
            for g in t.glyphs:
                if id(g) in self.removed or id(g) in done:
                    continue
                hit = pos.get(id(g))
                m = t.trm
                a = math.atan2(m[1], m[0])
                d = (math.cos(a), math.sin(a))
                x, y = apply(m, g.off, t.gs.ts)
                if hit and len(hit[0].glyphs) > 1 and all(q.host is t for q in hit[0].glyphs):
                    u, l = hit
                    done |= {id(q) for q in u.glyphs}
                    extra.setdefault(hid, []).append((PU(u.text, [[q.raw, q.L - u.L, q.P - l.P, q.native] for q in sorted(u.glyphs, key=lambda q: q.k)], [], u.L, l.P, u.w, t), l.dir))
                else:
                    extra.setdefault(hid, []).append((PU(g.text, [[g.raw, 0, 0, g.native]], [], x * d[0] + y * d[1], -x * d[1] + y * d[0], g.w, t), d))
        uls: dict[tuple, list] = {}
        for hid, t in self.hosts.items():
            items, st = by_host.get(hid, []), t.stream
            stay = []
            for pu, d in items:
                moved = pu.src is None or abs(pu.L - pu.src.L) > 0.5 or any(abs(pu.P + g[2] - o.P) > 0.5 for g, o in zip(pu.g, pu.src.glyphs)) or pu.over.get("size")
                if pu.g and moved and t.gs.clip and pu.text.strip():
                    sz = self.model.esize(t)
                    pts = [(l * d[0] - p * d[1], l * d[1] + p * d[0]) for l in (pu.L, pu.L + pu.w) for p in (pu.P - 0.2 * sz, pu.P + 0.7 * sz)]
                    bb = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
                    if not inside(bb, t.gs.clip, 0.6):
                        ctm, at = self._escape(st, t.qlevel, bb, t.gs.ctm)
                        if at is not None:
                            st.after[at] = st.after.get(at, b"") + b"\n" + self._detached(t, pu, d, ctm)
                            continue
                stay.append((pu, d))
            nxt = next((o.name for o in st.ops[t.op + 1 :] if o.name in ("Tj", "TJ", "'", '"', "Td", "TD", "Tm", "T*", "ET")), "ET")
            st.edits[(t.op, t.op)] = self._rewrite(t, stay + extra.get(hid, []), nxt in ("Tj", "TJ"))
            for pu, d in items:
                if pu.underline:
                    uls.setdefault((st.key, round(pu.P, 2), d), []).append((pu, t))
        for k, a in drop_actual:
            self.model.streams[k].edits[(a, a)] = b"/Span BMC"
        for k, a, b in self.dropped_ul:
            self.model.streams[k].edits[(a, b)] = b""
        for (k, P, d), lst in uls.items():
            lst.sort(key=lambda x: x[0].L)
            runs: list[list] = []
            for pu, t in lst:
                col = pu.over.get("color") or t.gs.rgb
                if runs and pu.L - runs[-1][1] < 1.5 * self.model.esize(t) and runs[-1][2] == col:
                    runs[-1][1] = max(runs[-1][1], pu.L + pu.w)
                else:
                    runs.append([pu.L, pu.L + pu.w, col, t, pu.over.get("size", t.gs.size) * math.hypot(*t.trm[2:4])])
            for l0, l1, col, t, sz in runs:
                st = t.stream
                et = next((i for i in range(t.op, len(st.ops)) if st.ops[i].name == "ET"), None)
                if et is None:
                    continue
                org = (-P * d[1], P * d[0])
                st.after[et] = st.after.get(et, b"") + b"\n" + self._ul_path(org, d, l0, l1, sz, col, t.gs.ctm).encode()

    def commit(self) -> bool:
        """Write all pending edits. Returns False when nothing changed."""
        self._flush_text()
        root = self.model.root
        rename: dict[str, str] = {}
        changed = bool(self.append or self.prepend)
        for st in reversed(list(self.model.streams.values())):
            touched = st.edits or st.after or (st is root and (self.append or self.prepend))
            if not touched:
                continue
            changed = True
            ed = []
            spans = sorted(st.edits.items(), key=lambda kv: (kv[0][0], -kv[0][1]))
            last = -1
            for (a, b), rep in spans:
                if a <= last:
                    continue  # nested inside an already replaced span
                ed.append((st.ops[a].start, st.ops[b].end, rep))
                last = b
            covered = [(s, e) for s, e, _ in ed]
            for i, ins in st.after.items():
                p = st.ops[i].end
                for s, e in covered:
                    if s < p < e:
                        p = e
                ed.append((p, p, b"\n" + ins + b"\n"))
            data = splice(st.data, ed)
            if st is root:
                if self.append or self.prepend:
                    un = st.__dict__.get("unbalanced", 0)
                    if un or any(abs(a - b) > 1e-9 for a, b in zip(st.final_ctm, ID)) or self.append:
                        data = b"q\n" + data + b"\nQ" + b" Q" * un
                    data = self.prepend + data + b"\n" + b"\n".join(self.append)
                set_page_content(self.doc, self.page, data)
            else:
                # copy-on-write: the form may be used by other pages too
                d = get_obj(self.doc, st.holder)
                for k in ("Length", "Filter", "DecodeParms"):
                    d.pop(k, None)
                x = new_obj(self.doc, d, data)
                st.holder = x
                nm = f"PEX{x}"
                assert st.parent is not None
                st.parent.edits[(st.do_op, st.do_op)] = f"/{nm} Do".encode()
                self.need_res[(st.parent.key, "XObject", nm)] = x
        for (key, cat, name), ref in self.need_res.items():
            holder = self.model.streams[key].holder
            add_resource(self.doc, holder, cat, name, ref.xref if isinstance(ref, Face) else ref)
        return changed

    def finish_fonts(self) -> None:
        for f in self.faces.values():
            if f.cids:
                f.write(self.doc)
            elif f.xref:
                self.doc.update_object(f.xref, "null")


def face_width(face: Face, raw: bytes, pu: PU, gi: int) -> float:
    return pu.w0[gi]


def num6(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def inside(bb: list, clip: list | None, tol: float = 1.0) -> bool:
    return clip is None or (bb[0] >= clip[0] - tol and bb[1] >= clip[1] - tol and bb[2] <= clip[2] + tol and bb[3] <= clip[3] + tol)


def get_res(doc: pymupdf.Document, st: Stream) -> dict:
    from .objects import deref

    return {k: deref(doc, v) for k, v in st.res.items()}


def doc_page_index(doc: pymupdf.Document, xref: int) -> int:
    for i in range(doc.page_count):
        if doc.page_xref(i) == xref:
            return i
    raise EditError("Page not found")
