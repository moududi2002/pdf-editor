"""OCR for scanned pages and the fallback editor for text that is not text
(scans, or letters drawn as vector outlines)."""
from __future__ import annotations

import io
import shutil
import subprocess
from functools import lru_cache
from typing import Any

import cv2
import numpy as np
import pymupdf
import pytesseract
from PIL import Image

from .model import PageModel
from .objects import EditError
from .ops import Ctx, Visual, box, make_image, op, rect_fitz, rotation


@lru_cache(maxsize=1)
def languages() -> list[str]:
    if not shutil.which("tesseract"):
        return []
    try:
        return [l for l in pytesseract.get_languages() if l != "osd"]
    except Exception:
        return []


def pick_lang(lang: str) -> str:
    have = languages()
    if not have:
        raise EditError("OCR is not installed on this server (Tesseract is missing)")
    want = [l for l in (lang or "ben+eng").split("+") if l in have]
    if not want:
        raise EditError(f"OCR language “{lang}” is not installed. Available: {', '.join(have)}")
    return "+".join(want)


def raster(page: pymupdf.Page, dpi: int, clip: pymupdf.Rect | None = None) -> np.ndarray:
    pm = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, annots=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w, 3).copy()


def recognise(img: np.ndarray, lang: str, psm: int = 3) -> list[dict]:
    """Returns words grouped in lines, in pixel coordinates."""
    d = pytesseract.image_to_data(Image.fromarray(img), lang=lang, config=f"--psm {psm}", output_type=pytesseract.Output.DICT, timeout=120)
    lines: dict[tuple, list[dict]] = {}
    for i, t in enumerate(d["text"]):
        if not t.strip() or float(d["conf"][i]) < 25:
            continue
        k = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        lines.setdefault(k, []).append({"text": t.strip(), "x": d["left"][i], "y": d["top"][i], "w": d["width"][i], "h": d["height"][i], "conf": float(d["conf"][i])})
    return [{"words": w, "y0": min(x["y"] for x in w), "y1": max(x["y"] + x["h"] for x in w)} for w in lines.values()]


def has_text(m: PageModel) -> bool:
    return sum(len(l.text.strip()) for l in m.lines if any(u.host and u.host.gs.tr != 3 for u in l.units)) > 20


@op("ocr.run", "OCR text layer added")
def ocr_run(c: Ctx, pages: Any = None, lang: str = "ben+eng", force: bool = False, dpi: int = 300):
    lang = pick_lang(lang)
    done, words, confs, skipped = 0, 0, [], 0
    shared: dict = {}
    last = None
    for p in c.pages(pages):
        ed = c.editor(p, shared)
        if has_text(ed.model) and not force:
            skipped += 1
            continue
        ed.remove_artifacts({"OCR"})
        pg = c.doc[p]
        v = Visual(c.doc, ed.page)
        k = 72 / dpi
        for ln in recognise(raster(pg, dpi), lang):
            h = (ln["y1"] - ln["y0"]) * k
            for w in ln["words"]:
                size = max(3.0, h * 0.95)
                x, y = v.map(w["x"] * k, v.h - ln["y1"] * k + h * 0.2)
                ed.draw_text(x, y, w["text"], size, hidden=True, fit=w["w"] * k, angle=v.angle, tag="OCR")
                words += 1
                confs.append(w["conf"])
        c.done(ed, False)
        last = ed
        done += 1
    if last:
        last.finish_fonts()
    if not done:
        raise EditError("These pages already contain real text, so OCR was not needed.")
    return {"pages": done, "skipped": skipped, "words": words, "confidence": round(sum(confs) / len(confs), 1) if confs else 0}


def estimate_style(img: np.ndarray, dpi: int) -> dict:
    """Ink colour, paper colour, approximate size and weight of a cropped text area."""
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    t, mask = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if (mask > 0).mean() > 0.5:
        mask = 255 - mask
    ink = mask > 0
    if ink.sum() < 10 or g.max() - g.min() < 30:
        return {"empty": True, "mask": np.zeros_like(mask)}
    core = cv2.erode(mask, np.ones((2, 2), np.uint8)) > 0
    px = img[core if core.sum() > 20 else ink]
    color = np.median(px, axis=0).astype(int)
    rows = np.where(ink.any(axis=1))[0]
    height = rows[-1] - rows[0] + 1
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
    stroke = 2 * float(np.percentile(dist[ink], 90))
    return {"empty": False, "mask": mask, "color": "#" + "".join(f"{v:02x}" for v in color), "height": float(height) * 72 / dpi, "top": int(rows[0]), "bottom": int(rows[-1]), "bold": bool(stroke / height > 0.17)}


def region_info(c: Ctx, page: int, rect: list, lang: str) -> dict:
    c.xref(page)
    pg = c.doc[page]
    r = rect_fitz(c.doc, pg, rect)
    dpi = 300
    img = raster(pg, dpi, r * pg.rotation_matrix)
    st = estimate_style(img, dpi)
    st.pop("mask")
    if st["empty"]:
        return {"text": "", "style": None}
    pad = cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_REPLICATE)
    lines = recognise(pad, pick_lang(lang), 6)
    text = "\n".join(" ".join(w["text"] for w in l["words"]) for l in lines)
    return {"text": text, "style": {"color": st["color"], "size": round(st["height"] / max(1, len(lines)) * (1.0 if len(lines) > 1 else 1.05), 1), "bold": st["bold"]}}


@op("region.replace", "Scanned text replaced")
def region_replace(c: Ctx, page: int, rect: list, text: str = "", size: float | None = None, color: str | None = None, font: str | None = None, bold: bool | None = None, lang: str = "ben+eng"):
    """Fallback editing. Vector outlines inside the area are removed; scanned
    pixels are covered by a reconstructed background patch (the scan itself is kept)."""
    ed = c.editor(page)
    pg = c.doc[page]
    fr = rect_fitz(c.doc, pg, rect)
    dpi = 300
    img = raster(pg, dpi, fr * pg.rotation_matrix)
    st = estimate_style(img, dpi)
    hit = lambda b: b[0] >= rect[0] - 1 and b[1] >= rect[1] - 1 and b[2] <= rect[2] + 1 and b[3] <= rect[3] + 1
    hidden = [l.id for l in ed.model.lines if all(u.host.gs.tr == 3 for u in l.units if u.host) and _overlap(l.quad, rect) > 0.5]
    solid = [l.id for l in ed.model.lines if l.id not in hidden and _overlap(l.quad, rect) > 0.5]
    vec = [p for p in ed.model.paths if hit(p.bbox)]
    ed.delete_lines(hidden + solid)
    for p in vec:
        ed.delete_path(p.id)
    over_image = any(_overlap(i.quad, rect, of_rect=True) > 0.01 for i in ed.model.images)
    if over_image and not st["empty"]:
        mask = cv2.dilate(st["mask"], np.ones((7, 7), np.uint8))
        clean = cv2.inpaint(img, mask, 5, cv2.INPAINT_TELEA)
        rot = rotation(c.doc, ed.page)
        if rot:
            clean = np.ascontiguousarray(np.rot90(clean, rot // 90))
        buf = io.BytesIO()
        Image.fromarray(clean).save(buf, "PNG")
        xr, _, _ = make_image(c.doc, buf.getvalue())
        ed.add_image(xr, [rect[2] - rect[0], 0, 0, rect[3] - rect[1], rect[0], rect[1]])
    if text.strip():
        n = text.count("\n") + 1
        sz = size or max(4.0, (st.get("height") or (rect[3] - rect[1]) * 0.7) / n * 1.05)
        v = Visual(c.doc, ed.page)
        base = rect[1] + (rect[3] - rect[1] - sz * 1.25 * (n - 1)) / 2 - sz * 0.35 + sz * 1.25 * (n - 1) if not v.rot else rect[1]
        ed.draw_text(rect[0], base, text, sz, color or st.get("color") or "#000000", font, bool(st.get("bold")) if bold is None else bold, angle=v.angle)
    c.done(ed)
    c.warnings.append("The background under scanned text was reconstructed; check the result." if over_image and not st["empty"] else "The outlined shapes in this area were replaced with real text." if vec else "The area was replaced.")


def _overlap(quad: list, r: list, of_rect: bool = False) -> float:
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    w = min(max(xs), r[2]) - max(min(xs), r[0])
    h = min(max(ys), r[3]) - max(min(ys), r[1])
    a = (r[2] - r[0]) * (r[3] - r[1]) if of_rect else (max(xs) - min(xs)) * (max(ys) - min(ys))
    return w * h / a if w > 0 and h > 0 and a else 0.0
