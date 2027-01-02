"""Registry of editing operations.

Each operation is `fn(ctx, **params) -> dict | None`. It reports the pages it
changed through ctx.touch(); everything else (saving, history, locking) is the
job of the document store.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pymupdf
from PIL import Image, ImageOps

from .content import Name, Ref
from .editor import Editor, parse_color
from .fontlib import is_complex
from .model import PageModel, apply, bbox_of
from .objects import EditError, deref, get_obj, inherited, new_obj, to_pdf

OPS: dict[str, tuple[Callable, str]] = {}


def op(name: str, label: str):
    def deco(fn):
        OPS[name] = (fn, label)
        return fn
    return deco


class Ctx:
    def __init__(self, doc: pymupdf.Document, root: Path):
        self.doc, self.root = doc, root
        self.changed: set[int] = set()
        self.structure = False
        self.warnings: list[str] = []
        self.flags: set[str] = set()

    def touch(self, xref: int) -> None:
        self.changed.add(xref)

    def xref(self, page: int) -> int:
        if not isinstance(page, int) or not 0 <= page < self.doc.page_count:
            raise EditError("Page does not exist")
        return self.doc.page_xref(page)

    def pages(self, spec: Any) -> list[int]:
        n = self.doc.page_count
        if spec in (None, "", "all"):
            return list(range(n))
        if isinstance(spec, int):
            spec = [spec]
        out = [int(p) for p in spec]
        if any(not 0 <= p < n for p in out):
            raise EditError("Page range is outside the document")
        return out

    def asset(self, aid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", aid or ""):
            raise EditError("Unknown file")
        p = self.root / "assets" / aid
        if not p.exists():
            raise EditError("Uploaded file is no longer available")
        return p

    def editor(self, page: int, shared: dict | None = None) -> Editor:
        sh = shared if shared is not None else {}
        return Editor(self.doc, self.xref(page), self.root / "fonts", sh.setdefault("fonts", {}), sh.setdefault("faces", {}))

    def done(self, ed: Editor, fonts: bool = True) -> bool:
        ch = ed.commit()
        if fonts:
            ed.finish_fonts()
        if ch:
            self.touch(ed.page)
        for w in ed.warnings:
            if w not in self.warnings:
                self.warnings.append(w)
        return ch


# ---- geometry --------------------------------------------------------------
def box(doc: pymupdf.Document, xref: int) -> pymupdf.Rect:
    """Visible page area in user space."""
    f = lambda k: [float(deref(doc, v)) for v in (deref(doc, inherited(doc, xref, k)) or [])]
    mb = f("MediaBox") or [0, 0, 612, 792]
    cb = f("CropBox") or mb
    norm = lambda b: [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]
    mb, cb = norm(mb), norm(cb)
    return pymupdf.Rect(max(mb[0], cb[0]), max(mb[1], cb[1]), min(mb[2], cb[2]), min(mb[3], cb[3]))


def to_fitz(doc: pymupdf.Document, page: pymupdf.Page, x: float, y: float) -> pymupdf.Point:
    b = box(doc, page.xref)
    return pymupdf.Point(x - b.x0, b.y1 - y)


def rect_fitz(doc, page, r) -> pymupdf.Rect:
    a, b = to_fitz(doc, page, r[0], r[1]), to_fitz(doc, page, r[2], r[3])
    q = pymupdf.Rect(a, b)
    q.normalize()
    if q.is_empty or q.width < 1 or q.height < 1:
        raise EditError("The selected area is too small")
    return q


def rotation(doc, xref) -> int:
    return int(deref(doc, inherited(doc, xref, "Rotate")) or 0) % 360


class Visual:
    """Maps coordinates of the page as displayed (origin bottom-left) to user space."""

    def __init__(self, doc, xref):
        b, self.rot = box(doc, xref), rotation(doc, xref)
        self.b = b
        self.w, self.h = (b.height, b.width) if self.rot in (90, 270) else (b.width, b.height)

    def map(self, x: float, y: float) -> tuple[float, float]:
        b = self.b
        return {0: (b.x0 + x, b.y0 + y), 90: (b.x1 - y, b.y0 + x), 180: (b.x1 - x, b.y1 - y), 270: (b.x0 + y, b.y1 - x)}[self.rot]

    @property
    def angle(self) -> float:
        return self.rot


# ---- text ------------------------------------------------------------------
@op("text.edit", "Text changed")
def text_edit(c: Ctx, page: int, line: str, text: str | None = None, style: dict | None = None, range: list | None = None, align: str | None = None):
    ed = c.editor(page)
    if text is not None and not text.strip():
        ed.delete_lines([line])
    else:
        ed.edit_line(line, text, style, range, align)
    c.done(ed)


@op("text.block", "Paragraph changed")
def text_block(c: Ctx, page: int, block: str, text: str | None = None, style: dict | None = None, range: list | None = None, width: float | None = None, align: str | None = None, leading: float | None = None):
    if width is not None and width < 10:
        raise EditError("The text box is too narrow")
    ed = c.editor(page)
    ed.edit_block(block, text, style, range, width, align, leading)
    c.done(ed)


@op("text.style", "Text style changed")
def text_style(c: Ctx, items: list[dict], style: dict, align: str | None = None):
    """items: [{page, line, range?}]"""
    shared: dict = {}
    eds: dict[int, Editor] = {}
    for it in items:
        ed = eds.get(it["page"]) or eds.setdefault(it["page"], c.editor(it["page"], shared))
        ed.edit_line(it["line"], None, style, it.get("range"), align)
    for ed in eds.values():
        c.done(ed, False)
    for ed in list(eds.values())[:1]:
        ed.finish_fonts()


@op("text.many", "Text changed")
def text_many(c: Ctx, edits: list[dict]):
    """Independent edits applied against one page state: [{page, line|block, text?, style?, range?, leading?}]"""
    shared: dict = {}
    eds: dict[int, Editor] = {}
    for e in edits:
        p = e["page"]
        ed = eds.get(p) or eds.setdefault(p, c.editor(p, shared))
        if e.get("block"):
            ed.edit_block(e["block"], e.get("text"), e.get("style"), e.get("range"), leading=e.get("leading"))
        else:
            ed.edit_line(e["line"], e.get("text"), e.get("style"), e.get("range"))
    for ed in eds.values():
        c.done(ed, False)
    for ed in list(eds.values())[:1]:
        ed.finish_fonts()


@op("text.move", "Text moved")
def text_move(c: Ctx, page: int, lines: list[str], dx: float, dy: float):
    ed = c.editor(page)
    ed.move_lines(lines, float(dx), float(dy))
    c.done(ed)


@op("text.delete", "Text deleted")
def text_delete(c: Ctx, page: int, lines: list[str]):
    ed = c.editor(page)
    ed.delete_lines(lines)
    c.done(ed)


@op("text.insert", "Text inserted")
def text_insert(c: Ctx, page: int, x: float, y: float, text: str, size: float = 12, color: str = "#000000", font: str | None = None, bold: bool = False, italic: bool = False, underline: bool = False, width: float | None = None, align: str = "left", leading: float | None = None, opacity: float = 1, angle: float = 0, spacing: float = 0):
    if not text.strip():
        raise EditError("Nothing to insert")
    ed = c.editor(page)
    ed.draw_text(x, y, text, size, color, font, bold, italic, width, align, leading, opacity, angle, underline, spacing=spacing)
    c.done(ed)


@op("text.replace", "Find and replace")
def text_replace(c: Ctx, find: str, replace: str, pages: Any = None, case: bool = False, whole: bool = False, regex: bool = False):
    if not find:
        raise EditError("Enter the text to find")
    shared: dict = {}
    n, last = 0, None
    for p in c.pages(pages):
        ed = c.editor(p, shared)
        k = ed.replace_all(find, replace, case, whole, regex)
        if k:
            n += k
            c.done(ed, False)
            last = ed
    if last:
        last.finish_fonts()
    return {"replaced": n}


# ---- images and shapes -----------------------------------------------------
def make_image(doc: pymupdf.Document, data: bytes) -> tuple[int, int, int]:
    try:
        im = Image.open(io.BytesIO(data))
        fmt, mode = im.format, im.mode
        if im.width * im.height > 80_000_000:
            raise EditError("The image is too large")
        orient = im.getexif().get(0x0112, 1)
        im.load()
    except EditError:
        raise
    except Exception as e:
        raise EditError("This image file cannot be read") from e
    base = {"Type": Name("XObject"), "Subtype": Name("Image"), "Width": im.width, "Height": im.height, "BitsPerComponent": 8}
    if fmt == "JPEG" and mode in ("RGB", "L") and orient in (0, 1):  # keep the original compression
        x = new_obj(doc, {})
        doc.update_stream(x, data, new=True, compress=False)
        doc.update_object(x, to_pdf({**base, "ColorSpace": Name("DeviceRGB" if mode == "RGB" else "DeviceGray"), "Filter": Name("DCTDecode"), "Length": len(data)}))
        return x, im.width, im.height
    im = ImageOps.exif_transpose(im)
    base["Width"], base["Height"] = im.width, im.height
    alpha = None
    if "A" in im.getbands() or "transparency" in im.info:
        im = im.convert("RGBA")
        alpha = im.getchannel("A")
        if alpha.getextrema() == (255, 255):
            alpha = None
    gray = mode in ("L", "1", "I;16", "I")
    d = {**base, "ColorSpace": Name("DeviceGray" if gray and alpha is None else "DeviceRGB")}
    if alpha is not None:
        d["SMask"] = Ref(new_obj(doc, {**base, "ColorSpace": Name("DeviceGray")}, alpha.tobytes()))
    x = new_obj(doc, d, im.convert("L" if gray and alpha is None else "RGB").tobytes())
    return x, im.width, im.height


@op("image.add", "Image added")
def image_add(c: Ctx, page: int, asset: str, x: float, y: float, width: float | None = None, height: float | None = None):
    """(x, y) is the lower-left corner as the reader sees it."""
    xr, w, h = make_image(c.doc, c.asset(asset).read_bytes())
    b = box(c.doc, c.xref(page))
    if not width and not height:
        k = min(1.0, b.width * 0.5 / w, b.height * 0.5 / h)
        width, height = w * k, h * k
    width = width or height * w / h  # type: ignore[operator]
    height = height or width * h / w
    ed = c.editor(page)
    a = math.radians(rotation(c.doc, ed.page))
    ca, sa = round(math.cos(a), 6), round(math.sin(a), 6)
    ed.add_image(xr, [width * ca, width * sa, -height * sa, height * ca, x, y])
    c.done(ed)


@op("image.set", "Image changed")
def image_set(c: Ctx, page: int, image: str, matrix: list | None = None, crop: list | None = None, opacity: float | None = None):
    ed = c.editor(page)
    ed.set_image(image, matrix, crop, opacity)
    c.done(ed)


@op("image.replace", "Image replaced")
def image_replace(c: Ctx, page: int, image: str, asset: str, fit: str = "contain"):
    ed = c.editor(page)
    im = ed.image(image)
    xr, w, h = make_image(c.doc, c.asset(asset).read_bytes())
    m = list(im.mat)
    if fit == "contain":
        bw, bh = math.hypot(m[0], m[1]), math.hypot(m[2], m[3])
        k = min(bw / w, bh / h)
        sx, sy = k * w / bw, k * h / bh
        cx, cy = apply(im.mat, (1 - sx) / 2, (1 - sy) / 2)
        m = [m[0] * sx, m[1] * sx, m[2] * sy, m[3] * sy, cx, cy]
    ed.set_image(image, m, [0, 0, 1, 1] if fit == "contain" else None, None, xr)
    c.done(ed)


@op("image.delete", "Image deleted")
def image_delete(c: Ctx, page: int, image: str):
    ed = c.editor(page)
    ed.delete_image(image)
    c.done(ed)


@op("shape.delete", "Shape deleted")
def shape_delete(c: Ctx, page: int, shapes: list[str]):
    ed = c.editor(page)
    for s in shapes:
        ed.delete_path(s)
    c.done(ed)


@op("shape.move", "Shape moved")
def shape_move(c: Ctx, page: int, shape: str, dx: float, dy: float):
    ed = c.editor(page)
    ed.move_path(shape, float(dx), float(dy))
    c.done(ed)


# ---- pages -----------------------------------------------------------------
@op("page.insert", "Blank page inserted")
def page_insert(c: Ctx, at: int, width: float | None = None, height: float | None = None, count: int = 1):
    n = c.doc.page_count
    if not 0 <= at <= n or not 1 <= count <= 100:
        raise EditError("Invalid position")
    ref = Visual(c.doc, c.doc.page_xref(min(at, n - 1)))
    for k in range(count):
        c.doc.new_page(pno=at + k if at + k < c.doc.page_count else -1, width=width or ref.w, height=height or ref.h)
    c.structure = True


@op("page.delete", "Page deleted")
def page_delete(c: Ctx, pages: list[int]):
    ps = c.pages(pages)
    if len(set(ps)) >= c.doc.page_count:
        raise EditError("A PDF must keep at least one page")
    c.doc.delete_pages(sorted(set(ps)))
    c.structure = True


@op("page.duplicate", "Page duplicated")
def page_duplicate(c: Ctx, page: int):
    c.xref(page)
    c.doc.fullcopy_page(page, page + 1 if page + 1 < c.doc.page_count else -1)
    c.structure = True


@op("page.move", "Pages reordered")
def page_move(c: Ctx, order: list[int]):
    if sorted(order) != list(range(c.doc.page_count)):
        raise EditError("Invalid page order")
    toc = c.doc.get_toc(simple=True)
    c.doc.select(order)
    if toc:
        inv = {o: i for i, o in enumerate(order)}
        c.doc.set_toc([[lv, t, inv.get(p - 1, p - 1) + 1 if p > 0 else p] for lv, t, p in toc])
    c.structure = True


@op("page.rotate", "Page rotated")
def page_rotate(c: Ctx, pages: list[int], angle: int):
    if angle % 90:
        raise EditError("Rotation must be a multiple of 90°")
    for p in c.pages(pages):
        pg = c.doc[p]
        pg.set_rotation((pg.rotation + angle) % 360)
        c.touch(pg.xref)
    c.structure = True


@op("page.crop", "Page cropped")
def page_crop(c: Ctx, pages: list[int], rect: list[float] | None = None):
    for p in c.pages(pages):
        x = c.xref(p)
        if rect is None:
            c.doc.xref_set_key(x, "CropBox", to_pdf([float(deref(c.doc, v)) for v in deref(c.doc, inherited(c.doc, x, "MediaBox"))]))
        else:
            b = box(c.doc, x)
            r = [max(rect[0], b.x0), max(rect[1], b.y0), min(rect[2], b.x1), min(rect[3], b.y1)]
            if r[2] - r[0] < 18 or r[3] - r[1] < 18:
                raise EditError("The crop area is too small")
            c.doc.xref_set_key(x, "CropBox", to_pdf(r))
        c.touch(x)
    c.structure = True


def _open_pdf(c: Ctx, asset: str, password: str | None) -> pymupdf.Document:
    try:
        d = pymupdf.open(stream=c.asset(asset).read_bytes(), filetype="pdf")
    except EditError:
        raise
    except Exception as e:
        raise EditError("The selected file is not a readable PDF") from e
    if d.needs_pass and not d.authenticate(password or ""):
        raise EditError("This PDF needs its password")
    return d


@op("page.merge", "PDF merged")
def page_merge(c: Ctx, asset: str, at: int | None = None, pages: list[int] | None = None, password: str | None = None):
    src = _open_pdf(c, asset, password)
    at = c.doc.page_count if at is None else at
    if not 0 <= at <= c.doc.page_count:
        raise EditError("Invalid position")
    if pages:
        if any(not 0 <= p < src.page_count for p in pages):
            raise EditError("Page range is outside the inserted document")
        src.select(pages)
    c.doc.insert_pdf(src, start_at=at if at < c.doc.page_count else -1)
    c.structure = True
    return {"inserted": src.page_count}


@op("page.replace", "Page replaced")
def page_replace(c: Ctx, page: int, asset: str, source_page: int = 0, password: str | None = None):
    c.xref(page)
    src = _open_pdf(c, asset, password)
    if not 0 <= source_page < src.page_count:
        raise EditError("Page range is outside the inserted document")
    c.doc.insert_pdf(src, from_page=source_page, to_page=source_page, start_at=page)
    c.doc.delete_page(page + 1)
    c.structure = True


# ---- annotations -----------------------------------------------------------
STAMPS = ["Approved", "AsIs", "Confidential", "Departmental", "Experimental", "Expired", "Final", "ForComment", "ForPublicRelease", "NotApproved", "NotForPublicRelease", "Sold", "TopSecret", "Draft"]


def _annot(c: Ctx, page: int, xref: int) -> tuple[pymupdf.Page, pymupdf.Annot]:
    c.xref(page)
    pg = c.doc[page]
    a = next((a for a in pg.annots() if a.xref == xref), None)
    if not a:
        raise EditError("Comment not found; the page changed")
    return pg, a


def _text_form(c: Ctx, page: int, w: float, h: float, text: str, size: float, color: str, pad: float = 3, fill: str | None = None, border: str | None = None) -> int:
    """Appearance stream with shaped text, for annotations and fields that hold Bangla."""
    ed = c.editor(page)
    ed.draw_text(pad, h - pad - size, text, size, color, width=max(size, w - 2 * pad))
    ed.finish_fonts()
    body = ed.append.pop()
    fonts = {name: Ref(f.xref) for (_, cat, name), f in ed.need_res.items() if cat == "Font"}
    pre = ""
    if fill:
        pre += " ".join(f"{v:.3f}" for v in parse_color(fill)) + f" rg 0 0 {w:.2f} {h:.2f} re f "
    if border:
        pre += " ".join(f"{v:.3f}" for v in parse_color(border)) + f" RG 1 w .5 .5 {w-1:.2f} {h-1:.2f} re S "
    return new_obj(c.doc, {"Type": Name("XObject"), "Subtype": Name("Form"), "BBox": [0, 0, w, h], "Resources": {"Font": fonts}}, pre.encode() + body)


def _freetext_ap(c: Ctx, page: int, xref: int, text: str, size: float, color: str, fill: str | None) -> None:
    r = [float(v) for v in get_obj(c.doc, xref)["Rect"]]
    f = _text_form(c, page, r[2] - r[0], r[3] - r[1], text, size, color, fill=fill)
    c.doc.xref_set_key(xref, "AP", f"<</N {f} 0 R>>")
    c.doc.xref_set_key(xref, "PEStyle", to_pdf({"Size": size, "Color": color.encode(), "Fill": (fill or "").encode()}))


@op("annot.add", "Comment added")
def annot_add(c: Ctx, page: int, kind: str, author: str = "", text: str = "", color: str = "#ffd100", opacity: float = 1, width: float = 1.5, rect: list | None = None, quads: list | None = None,
              points: list | None = None, strokes: list | None = None, fill: str | None = None, size: float = 12, stamp: int = 0):
    c.xref(page)
    pg, doc = c.doc[page], c.doc
    P = lambda p: to_fitz(doc, pg, float(p[0]), float(p[1]))
    rgb = parse_color(color)
    if kind in ("highlight", "underline", "strikeout", "squiggly"):
        if not quads:
            raise EditError("Select text first")
        qs = [pymupdf.Quad(P(q[0]), P(q[1]), P(q[3]), P(q[2])) for q in quads]
        a = {"highlight": pg.add_highlight_annot, "underline": pg.add_underline_annot, "strikeout": pg.add_strikeout_annot, "squiggly": pg.add_squiggly_annot}[kind](quads=qs)
        a.set_colors(stroke=rgb)
    elif kind == "note":
        a = pg.add_text_annot(P(points[0]), text, icon="Comment")
        a.set_colors(stroke=rgb)
    elif kind == "ink":
        st = [[tuple(P(p)) for p in s] for s in strokes or [] if len(s) > 1]
        if not st:
            raise EditError("Nothing was drawn")
        a = pg.add_ink_annot(st)
        a.set_colors(stroke=rgb)
        a.set_border(width=width)
    elif kind in ("line", "arrow"):
        a = pg.add_line_annot(P(points[0]), P(points[1]))
        a.set_colors(stroke=rgb, fill=rgb if kind == "arrow" else None)
        a.set_border(width=width)
        if kind == "arrow":
            a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
    elif kind in ("rect", "circle"):
        a = (pg.add_rect_annot if kind == "rect" else pg.add_circle_annot)(rect_fitz(doc, pg, rect))
        a.set_colors(stroke=rgb, fill=parse_color(fill) if fill else None)
        a.set_border(width=width)
    elif kind == "textbox":
        if not text.strip():
            raise EditError("Enter some text")
        a = pg.add_freetext_annot(rect_fitz(doc, pg, rect), text, fontsize=size, text_color=rgb, fill_color=parse_color(fill) if fill else None, rotate=(360 - pg.rotation) % 360 if pg.rotation else 0)
    elif kind == "stamp":
        if not 0 <= stamp < len(STAMPS):
            raise EditError("Unknown stamp")
        a = pg.add_stamp_annot(rect_fitz(doc, pg, rect), stamp=stamp)
    else:
        raise EditError("Unknown annotation type")
    a.set_info(title=author or "Guest", content=text, creationDate=pymupdf.get_pdf_now(), modDate=pymupdf.get_pdf_now())
    if opacity < 1:
        a.set_opacity(opacity)
    if kind != "textbox":
        a.update()
    elif not pg.rotation:
        _freetext_ap(c, page, a.xref, text, size, color, fill)
    c.touch(pg.xref)
    return {"annot": a.xref}


@op("annot.update", "Comment changed")
def annot_update(c: Ctx, page: int, annot: int, text: str | None = None, color: str | None = None, opacity: float | None = None, width: float | None = None, dx: float = 0, dy: float = 0, rect: list | None = None):
    pg, a = _annot(c, page, annot)
    kind = a.type[1]
    d = get_obj(c.doc, annot)
    if dx or dy:
        sh = lambda v: [float(deref(c.doc, n)) + (dx if i % 2 == 0 else dy) for i, n in enumerate(v)]
        for k in ("Rect", "L", "Vertices", "QuadPoints"):
            v = deref(c.doc, d.get(k))
            if isinstance(v, list):
                c.doc.xref_set_key(annot, k, to_pdf(sh(v)))
        if isinstance(deref(c.doc, d.get("InkList")), list):
            c.doc.xref_set_key(annot, "InkList", to_pdf([sh(deref(c.doc, s)) for s in deref(c.doc, d["InkList"])]))
        pg = c.doc.reload_page(pg)
        a = next(x for x in pg.annots() if x.xref == annot)
    if rect and kind in ("Square", "Circle", "FreeText", "Stamp"):
        a.set_rect(rect_fitz(c.doc, pg, rect))
    if text is not None:
        a.set_info(content=text)
    a.set_info(modDate=pymupdf.get_pdf_now())
    ps = deref(c.doc, d.get("PEStyle")) if kind == "FreeText" else None
    if kind == "FreeText":
        if ps or is_complex(text or ""):
            ps = ps or {"Size": 12, "Color": b"#000000", "Fill": b""}
            _freetext_ap(c, page, annot, a.info["content"], float(ps["Size"]), color or ps["Color"].decode(), ps["Fill"].decode() or None)
        else:
            a.update(text_color=parse_color(color) if color else None)
    else:
        if color and kind != "Stamp":
            a.set_colors(stroke=parse_color(color))
        if width:
            a.set_border(width=width)
        if opacity is not None:
            a.set_opacity(opacity)
        a.update()
    c.touch(pg.xref)


@op("annot.delete", "Comment deleted")
def annot_delete(c: Ctx, page: int, annot: int):
    pg, a = _annot(c, page, annot)
    pg.delete_annot(a)
    c.touch(pg.xref)


# ---- forms -----------------------------------------------------------------
WTYPES = {"text": pymupdf.PDF_WIDGET_TYPE_TEXT, "checkbox": pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "combo": pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "list": pymupdf.PDF_WIDGET_TYPE_LISTBOX}


def _widget(c: Ctx, page: int, xref: int):
    c.xref(page)
    pg = c.doc[page]
    w = next((w for w in pg.widgets() or [] if w.xref == xref), None)
    if not w:
        raise EditError("Form field not found; the page changed")
    return pg, w


def _field_ap(c: Ctx, page: int, xref: int, text: str, size: float) -> None:
    if is_complex(text):  # the built-in form fonts have no Bangla glyphs
        r = [float(v) for v in get_obj(c.doc, xref)["Rect"]]
        h = r[3] - r[1]
        sz = size or min(12.0, max(6.0, h * 0.6))
        f = _text_form(c, page, r[2] - r[0], h, text, sz, "#000000", pad=max(2.0, min((h - sz * 1.25) / 2, 4)))
        c.doc.xref_set_key(xref, "AP", f"<</N {f} 0 R>>")


@op("form.add", "Form field added")
def form_add(c: Ctx, page: int, kind: str, name: str, rect: list, value: str = "", options: list[str] | None = None, multiline: bool = False, required: bool = False, size: float = 0):
    c.xref(page)
    pg = c.doc[page]
    if kind not in WTYPES:
        raise EditError("Unknown field type")
    if not name.strip():
        raise EditError("The field needs a name")
    if any(w.field_name == name for p in c.doc for w in p.widgets() or []):
        raise EditError(f"A field named “{name}” already exists")
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = WTYPES[kind], name, rect_fitz(c.doc, pg, rect)
    w.border_color, w.border_width, w.text_fontsize = (0.35, 0.4, 0.5), 1, size
    w.field_flags = (pymupdf.PDF_TX_FIELD_IS_MULTILINE if multiline and kind == "text" else 0) | (pymupdf.PDF_FIELD_IS_REQUIRED if required else 0)
    if kind in ("combo", "list"):
        if not options:
            raise EditError("Add at least one option")
        w.choice_values = options
        w.field_value = value or options[0]
    elif kind == "checkbox":
        w.field_value = value in ("true", "Yes", "on", True)
    else:
        w.field_value = value
    pg.add_widget(w)
    if kind != "checkbox":
        _field_ap(c, page, w.xref, str(w.field_value or ""), size)
    c.touch(pg.xref)


@op("form.fill", "Form filled")
def form_fill(c: Ctx, page: int, field: int, value: Any):
    pg, w = _widget(c, page, field)
    if w.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
        w.field_value = bool(value)
    else:
        w.field_value = str(value)
    w.update()
    if isinstance(value, str):
        _field_ap(c, page, field, value, w.text_fontsize)
    c.touch(pg.xref)


@op("form.update", "Form field changed")
def form_update(c: Ctx, page: int, field: int, name: str | None = None, rect: list | None = None, options: list[str] | None = None, required: bool | None = None):
    pg, w = _widget(c, page, field)
    if name:
        w.field_name = name
    if rect:
        w.rect = rect_fitz(c.doc, pg, rect)
    if options:
        w.choice_values = options
    if required is not None:
        w.field_flags = (w.field_flags or 0) & ~2 | (2 if required else 0)
    w.update()
    c.touch(pg.xref)


@op("form.delete", "Form field deleted")
def form_delete(c: Ctx, page: int, field: int):
    pg, w = _widget(c, page, field)
    pg.delete_widget(w)
    c.touch(pg.xref)


@op("form.flatten", "Form flattened")
def form_flatten(c: Ctx):
    c.doc.bake(annots=False, widgets=True)
    for i in range(c.doc.page_count):
        c.touch(c.doc.page_xref(i))


# ---- redaction -------------------------------------------------------------
@op("redact.apply", "Content redacted")
def redact(c: Ctx, areas: list[dict] | None = None, terms: list[str] | None = None, pages: Any = None, color: str = "#000000"):
    """Removes the content itself (text, pixels, vector art, annotations)."""
    todo: dict[int, list[list[float]]] = {}
    for a in areas or []:
        todo.setdefault(int(a["page"]), []).append([float(v) for v in a["rect"]])
    for p in c.pages(pages) if terms else []:
        m = PageModel(c.doc, c.xref(p))
        for t in terms or []:
            for r in find_rects(m, t):
                todo.setdefault(p, []).append(r)
    if not todo:
        raise EditError("Nothing matches; no content was redacted")
    n = 0
    for p, rects in todo.items():
        c.xref(p)
        pg = c.doc[p]
        frs = [rect_fitz(c.doc, pg, r) for r in rects]
        ur = [pymupdf.Rect(min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3])) for r in rects]

        def hit(xref: int) -> bool:  # compare in user space: independent of page rotation
            v = deref(c.doc, get_obj(c.doc, xref).get("Rect"))
            q = pymupdf.Rect(*[float(deref(c.doc, n)) for n in v])
            q.normalize()
            return any((q & u).is_valid and (q & u).get_area() > 0 for u in ur)

        for a in [a for a in pg.annots() or [] if hit(a.xref)]:
            pg.delete_annot(a)
        for w in [w for w in pg.widgets() or [] if hit(w.xref)]:
            pg.delete_widget(w)
        for l in pg.get_links():
            if l.get("xref") and hit(l["xref"]):
                pg.delete_link(l)
        for f in frs:
            pg.add_redact_annot(f, fill=parse_color(color), cross_out=False)
            n += 1
        pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED, text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        c.touch(pg.xref)
    c.flags.add("redacted")
    return {"redacted": n}


def find_rects(m: PageModel, term: str, case: bool = False) -> list[list[float]]:
    import unicodedata

    term = unicodedata.normalize("NFC", term)
    if not term.strip():
        return []
    rx = re.compile(re.escape(term).replace(r"\ ", r"\s+"), 0 if case else re.I)
    out = []
    for l in m.lines:
        for h in rx.finditer(l.text):
            pos, us = 0, []
            for u in l.units:
                if pos < h.end() and pos + len(u.text) > h.start():
                    us.append(u)
                pos += len(u.text)
            l0, l1 = min(u.L for u in us), max(u.L + u.w for u in us)
            out.append(bbox_of([l.point(l0, l.P + l.asc * 0.9), l.point(l1, l.P + l.asc * 0.9), l.point(l1, l.P + l.desc), l.point(l0, l.P + l.desc)]))
    return out


# ---- watermark, header/footer, numbering ------------------------------------
@op("watermark.add", "Watermark added")
def watermark_add(c: Ctx, text: str, pages: Any = None, size: float = 0, color: str = "#808080", opacity: float = 0.25, angle: float = 45, under: bool = False, bold: bool = True):
    if not text.strip():
        raise EditError("Enter the watermark text")
    shared: dict = {}
    ed = None
    for p in c.pages(pages):
        ed = c.editor(p, shared)
        v = Visual(c.doc, ed.page)
        face_w = ed.draw_text(0, 0, text, 100, color, bold=bold)["width"]
        ed.append.pop()
        a = math.radians(angle)
        room = min(v.w / max(abs(math.cos(a)), 0.01), v.h / max(abs(math.sin(a)), 0.01)) * 0.75
        sz = size or min(140.0, room / face_w * 100)
        w = face_w * sz / 100
        cx, cy = v.w / 2 - w / 2 * math.cos(a) + sz * 0.35 * math.sin(a), v.h / 2 - w / 2 * math.sin(a) - sz * 0.35 * math.cos(a)
        x, y = v.map(cx, cy)
        ed.draw_text(x, y, text, sz, color, bold=bold, opacity=opacity, angle=angle + v.angle, tag="WM", under=under)
        c.done(ed, False)
    if ed:
        ed.finish_fonts()


@op("stamp.remove", "Page marks removed")
def stamp_remove(c: Ctx, kind: str, pages: Any = None):
    """Removes watermarks/headers that are marked as such in the file (by this editor or e.g. Acrobat)."""
    kinds = {"watermark": {"WM", "Watermark"}, "headerfooter": {"HF", "Header", "Footer"}, "bates": {"BATES", "BatesN"}}.get(kind)
    if not kinds:
        raise EditError("Unknown mark")
    n = 0
    for p in c.pages(pages):
        ed = c.editor(p)
        n += ed.remove_artifacts(kinds)
        c.done(ed)
    if not n:
        raise EditError("No marked item of this kind was found. Marks that were drawn as ordinary content can be selected and deleted on the page.")
    return {"removed": n}


@op("headerfooter.add", "Header and footer added")
def header_footer(c: Ctx, slots: dict[str, str], pages: Any = None, size: float = 9, color: str = "#444444", margin: float = 28, start: int = 1, font: str | None = None, kind: str = "HF"):
    """slots keys: tl tc tr bl bc br. Tokens: {page} {pages} {date} {file}."""
    ps = c.pages(pages)
    if not any(v.strip() for v in slots.values()):
        raise EditError("Enter header or footer text")
    shared: dict = {}
    ed = None
    for i, p in enumerate(ps):
        ed = c.editor(p, shared)
        v = Visual(c.doc, ed.page)
        for slot, tpl in slots.items():
            if slot not in ("tl", "tc", "tr", "bl", "bc", "br") or not tpl.strip():
                continue
            txt = tpl.replace("{page}", str(start + i)).replace("{pages}", str(start + len(ps) - 1)).replace("{date}", dt.date.today().isoformat())
            w = ed.draw_text(0, 0, txt, size, color, font)["width"]
            ed.append.pop()
            x = {"l": margin, "c": (v.w - w) / 2, "r": v.w - margin - w}[slot[1]]
            y = v.h - margin - size * 0.8 if slot[0] == "t" else margin
            ux, uy = v.map(x, y)
            ed.draw_text(ux, uy, txt, size, color, font, angle=v.angle, tag=kind)
        c.done(ed, False)
    if ed:
        ed.finish_fonts()


@op("bates.add", "Bates numbers added")
def bates(c: Ctx, prefix: str = "", suffix: str = "", start: int = 1, digits: int = 6, slot: str = "br", pages: Any = None, size: float = 9, color: str = "#000000"):
    if not 3 <= digits <= 15 or start < 0 or slot not in ("tl", "tc", "tr", "bl", "bc", "br"):
        raise EditError("Invalid Bates settings")
    shared: dict = {}
    ed = None
    for i, p in enumerate(c.pages(pages)):
        ed = c.editor(p, shared)
        v = Visual(c.doc, ed.page)
        txt = f"{prefix}{start + i:0{digits}d}{suffix}"
        w = ed.draw_text(0, 0, txt, size, color)["width"]
        ed.append.pop()
        x = {"l": 28, "c": (v.w - w) / 2, "r": v.w - 28 - w}[slot[1]]
        ux, uy = v.map(x, v.h - 16 - size * 0.8 if slot[0] == "t" else 14)
        ed.draw_text(ux, uy, txt, size, color, angle=v.angle, tag="BATES")
        c.done(ed, False)
    if ed:
        ed.finish_fonts()


# ---- document level ---------------------------------------------------------
@op("meta.set", "Document properties changed")
def meta_set(c: Ctx, **fields: str):
    md = dict(c.doc.metadata or {})
    md = {k: md.get(k) or "" for k in ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate")}
    md.update({k: str(v) for k, v in fields.items() if k in ("title", "author", "subject", "keywords", "creator")})
    md["modDate"] = pymupdf.get_pdf_now()
    c.doc.set_metadata(md)
    if c.doc.get_xml_metadata():
        c.doc.del_xml_metadata()  # would otherwise contradict the new values


@op("toc.set", "Bookmarks changed")
def toc_set(c: Ctx, items: list[dict]):
    toc, prev = [], 0
    for it in items:
        lv = max(1, min(int(it.get("level", 1)), prev + 1))
        prev = lv
        pg = int(it.get("page", 0))
        if not 0 <= pg < c.doc.page_count or not str(it.get("title", "")).strip():
            raise EditError("Every bookmark needs a title and a valid page")
        toc.append([lv, str(it["title"]), pg + 1])
    c.doc.set_toc(toc)


@op("attach.add", "Attachment added")
def attach_add(c: Ctx, asset: str, name: str, description: str = ""):
    name = Path(name).name[:200] or "file"
    if name in c.doc.embfile_names():
        raise EditError("An attachment with this name already exists")
    c.doc.embfile_add(name, c.asset(asset).read_bytes(), filename=name, ufilename=name, desc=description)


@op("attach.delete", "Attachment deleted")
def attach_delete(c: Ctx, name: str):
    if name not in c.doc.embfile_names():
        raise EditError("Attachment not found")
    c.doc.embfile_del(name)


@op("layer.set", "Layer visibility changed")
def layer_set(c: Ctx, layer: int, on: bool):
    ocgs = c.doc.get_ocgs() or {}
    if layer not in ocgs:
        raise EditError("Layer not found")
    state = {k: v["on"] for k, v in ocgs.items()} | {layer: on}
    c.doc.set_layer(-1, on=[k for k, v in state.items() if v], off=[k for k, v in state.items() if not v])
    for i in range(c.doc.page_count):
        c.touch(c.doc.page_xref(i))


@op("doc.sanitize", "Scripts removed")
def sanitize(c: Ctx):
    """Removes JavaScript and automatic actions."""
    n = 0
    for x in range(1, c.doc.xref_length()):
        try:
            d = get_obj(c.doc, x)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        for k in ("AA", "JS", "JavaScript", "OpenAction"):
            if k in d and (k != "OpenAction" or isinstance(deref(c.doc, d[k]), dict)):
                c.doc.xref_set_key(x, k, "null")
                n += 1
        a = deref(c.doc, d.get("A"))
        if isinstance(a, dict) and a.get("S") in ("JavaScript", "Launch"):
            c.doc.xref_set_key(x, "A", "null")
            n += 1
    c.flags.add("rewrite")
    return {"removed": n}


@op("batch", "Several changes")
def batch(c: Ctx, ops: list[dict], label: str = ""):
    """Runs operations in order as one undoable step. Object ids refer to the page state at that point."""
    res = []
    for o in ops:
        fn, _ = OPS.get(o.get("op", ""), (None, ""))
        if not fn or o["op"] == "batch":
            raise EditError("Unknown operation in batch")
        res.append(fn(c, **{k: v for k, v in o.items() if k != "op"}))
    return {"results": res}


from . import ocr as _ocr  # noqa: E402,F401  (registers OCR operations)
