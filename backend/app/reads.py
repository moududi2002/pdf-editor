"""Read-only queries, export and validation. All functions run in workers."""
from __future__ import annotations

import base64
import io
import json
import re
import shutil
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf
import pypdfium2 as pdfium

from .pdf.fontlib import is_complex, library
from .pdf.fonts import PdfFont, split_name
from .pdf.model import PageModel, bbox_of, block_text
from .pdf.objects import EditError
from .pdf.ops import OPS, STAMPS, Ctx, box, find_rects
from .store import load

pymupdf.TOOLS.mupdf_display_errors(False)


def _open(root: str) -> tuple[Path, dict, pymupdf.Document]:
    r = Path(root)
    return r, load(r), pymupdf.open(r / "working.pdf")


def page_model(root: str, page: int) -> dict:
    r, st, doc = _open(root)
    if not 0 <= page < doc.page_count:
        raise EditError("Page does not exist")
    x = doc.page_xref(page)
    f = r / "cache" / f"{x}-{st['versions'].get(str(x), 1)}.json"
    if f.exists():
        return json.loads(f.read_text())
    out = PageModel(doc, x).to_json()
    out["annots"], out["fields"] = _annots(doc, page), _fields(doc, page)
    f.write_text(json.dumps(out))
    return out


def _user_rect(doc, pg, r: pymupdf.Rect) -> list[float]:
    b = box(doc, pg.xref)
    return [round(v, 2) for v in (b.x0 + r.x0, b.y1 - r.y1, b.x0 + r.x1, b.y1 - r.y0)]


def _annots(doc: pymupdf.Document, page: int) -> list[dict]:
    from .pdf.objects import deref, get_obj

    pg, out = doc[page], []
    for a in pg.annots() or []:
        i, col = a.info, a.colors.get("stroke") or a.colors.get("fill") or []
        rect = [float(deref(doc, v)) for v in deref(doc, get_obj(doc, a.xref).get("Rect"))]
        out.append({"id": a.xref, "kind": a.type[1], "rect": [round(v, 2) for v in bbox_of([(rect[0], rect[1]), (rect[2], rect[3])])], "text": i.get("content", ""), "author": i.get("title", ""),
                    "modified": i.get("modDate", ""), "opacity": a.opacity if a.opacity >= 0 else 1, "color": "#" + "".join(f"{round(c * 255):02x}" for c in col) if len(col) == 3 else None})
    return out


def _fields(doc: pymupdf.Document, page: int) -> list[dict]:
    from .pdf.objects import deref, get_obj

    out = []
    for w in doc[page].widgets() or []:
        rect = [float(deref(doc, v)) for v in deref(doc, get_obj(doc, w.xref).get("Rect"))]
        kind = {2: "checkbox", 3: "combo", 4: "list", 5: "radio", 6: "signature", 7: "text", 1: "button"}.get(w.field_type, "other")
        v = w.field_value
        if kind in ("checkbox", "radio"):
            v = v not in (None, False, "", "Off")
        out.append({"id": w.xref, "kind": kind, "name": w.field_name, "value": v if isinstance(v, (bool, str)) else str(v or ""), "rect": bbox_of([(rect[0], rect[1]), (rect[2], rect[3])]),
                    "options": [o if isinstance(o, str) else o[-1] for o in (w.choice_values or [])], "multiline": bool((w.field_flags or 0) & 4096), "required": bool((w.field_flags or 0) & 2), "readonly": bool((w.field_flags or 0) & 1)})
    return out


def doc_info(root: str) -> dict:
    r, st, doc = _open(root)
    md = doc.metadata or {}
    fonts: dict[str, dict] = {}
    for p in range(min(doc.page_count, 300)):
        for f in doc.get_page_fonts(p, full=True):
            nm, sub = split_name(f[3])
            fonts.setdefault(nm, {"name": nm, "type": f[2], "embedded": f[1] not in ("n/a", ""), "subset": sub, "pages": 0})["pages"] += 1
    libs: dict[str, dict] = {}
    for f in library(r / "fonts"):
        libs.setdefault(f.family, {"family": f.family, "source": f.source, "bold": False, "italic": False})
        libs[f.family]["bold"] |= f.bold
        libs[f.family]["italic"] |= f.italic
    comments = []
    for p in range(doc.page_count):
        if doc[p].first_annot:
            comments += [{"page": p, **a} for a in _annots(doc, p)]
    return {
        "metadata": {k: md.get(k) or "" for k in ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate", "format")},
        "toc": [{"level": l, "title": t, "page": max(0, p - 1)} for l, t, p in doc.get_toc(simple=True)],
        "attachments": [{"name": n, **{k: doc.embfile_info(n).get(k) for k in ("size", "description", "length")}} for n in doc.embfile_names()],
        "layers": [{"id": k, "name": v["name"], "on": v["on"]} for k, v in (doc.get_ocgs() or {}).items()],
        "fonts": sorted(fonts.values(), key=lambda f: -f["pages"]), "library": sorted(libs.values(), key=lambda f: ({"user": 0, "bundled": 1}.get(f["source"], 2), f["family"])),
        "comments": comments, "stamps": STAMPS, "sha256": st["sha"],
    }


def attachment(root: str, name: str) -> bytes:
    _, _, doc = _open(root)
    if name not in doc.embfile_names():
        raise EditError("Attachment not found")
    return doc.embfile_get(name)


def thumbnail(root: str, page: int, width: int) -> bytes:
    _, _, doc = _open(root)
    if not 0 <= page < doc.page_count:
        raise EditError("Page does not exist")
    pg = doc[page]
    k = min(width / pg.rect.width, width * 2 / pg.rect.height)
    return pg.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False).tobytes("png")


def image_data(root: str, xref: int) -> tuple[bytes, str]:
    _, _, doc = _open(root)
    d = doc.extract_image(xref)
    if not d:
        raise EditError("Image not available")
    if d["ext"] not in ("png", "jpeg", "jpg"):
        return pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(doc, xref)).tobytes("png"), "png"
    return d["image"], d["ext"]


def search(root: str, q: str, case: bool, whole: bool, limit: int = 500) -> dict:
    r, st, doc = _open(root)
    nq = unicodedata.normalize("NFC", q)
    rx = re.compile((r"(?<!\w)" if whole else "") + re.escape(nq).replace(r"\ ", r"\s+") + (r"(?!\w)" if whole else ""), 0 if case else re.I)
    hits, total = [], 0
    for p in range(doc.page_count):
        # cheap MuPDF pre-filter for plain Latin queries, exact model for the rest
        if nq.isascii() and len(nq) > 1 and not doc[p].search_for(nq[:60]):
            continue
        m = PageModel(doc, doc.page_xref(p))
        for l in m.lines:
            for h in rx.finditer(l.text):
                total += 1
                if len(hits) < limit:
                    pos, us = 0, []
                    for u in l.units:
                        if pos < h.end() and pos + len(u.text) > h.start():
                            us.append(u)
                        pos += len(u.text)
                    a, b = min(u.L for u in us), max(u.L + u.w for u in us)
                    hits.append({"page": p, "line": l.id, "start": h.start(), "end": h.end(), "context": l.text[max(0, h.start() - 40) : h.end() + 40],
                                 "quad": [l.point(a, l.P + l.asc), l.point(b, l.P + l.asc), l.point(b, l.P + l.desc), l.point(a, l.P + l.desc)]})
    return {"total": total, "hits": hits}


# ---- structure analysis ------------------------------------------------------
def layout(doc: pymupdf.Document, page: int, m: PageModel | None = None, body: float | None = None) -> dict:
    m = m or PageModel(doc, doc.page_xref(page))
    pg = doc[page]
    sizes: Counter = Counter()
    for l in m.lines:
        sizes[round(l.size * 2) / 2] += len(l.text)
    body = body or (sizes.most_common(1)[0][0] if sizes else 12)
    tables = []
    try:
        for t in pg.find_tables().tables:
            tables.append({"rect": _user_rect(doc, pg, pymupdf.Rect(t.bbox) * pg.derotation_matrix), "rows": t.row_count, "cols": t.col_count, "cells": t.extract()})
    except Exception:
        pass
    intab = lambda q: any(t["rect"][0] - 2 <= sum(p[0] for p in q) / 4 <= t["rect"][2] + 2 and t["rect"][1] - 2 <= sum(p[1] for p in q) / 4 <= t["rect"][3] + 2 for t in tables)
    b = box(doc, pg.xref)
    regs = []
    for bl in m.blocks:
        txt, l0 = block_text(bl), bl.lines[0]
        sz, bold = l0.size, all(u.host.gs.font.bold or u.host.gs.tr == 2 for u in l0.units if u.host and u.text.strip())
        y = l0.P
        if not txt.strip():
            continue
        if intab(l0.quad):
            kind = "table-cell"
        elif (y > b.y1 - 40 or y < b.y0 + 40) and len(bl.lines) == 1:
            kind = "header-footer"
        elif len(bl.lines) <= 3 and len(txt) < 200 and not re.search(r"[.,;।]$", txt.strip()) and (sz >= body * 1.15 or (bold and sz >= body * 0.98 and len(txt) < 120)):
            kind = "heading"
        elif re.match(r"^\s*([•▪◦●\-–*]|\(?[0-9০-৯a-zA-Zক-হ]{1,3}[.)।])\s+", txt):
            kind = "list"
        else:
            kind = "paragraph"
        q = [p for l in bl.lines for p in l.quad]
        regs.append({"id": bl.id, "kind": kind, "rect": [round(v, 2) for v in bbox_of(q)], "text": txt, "size": round(sz, 1), "lines": [l.id for l in bl.lines], "leading": bl.leading})
    regs.sort(key=lambda r: (-round(r["rect"][3] / 4), r["rect"][0]))
    hs = sorted({r["size"] for r in regs if r["kind"] == "heading"}, reverse=True)
    for r in regs:
        if r["kind"] == "heading":
            r["level"] = min(6, hs.index(r["size"]) + 1)
    paras = [r["rect"] for r in regs if r["kind"] == "paragraph" and r["rect"][2] - r["rect"][0] > 60]
    cols = 1
    if len(paras) > 1:
        mid = (b.x0 + b.x1) / 2
        left, right = [p for p in paras if p[2] < mid + 10], [p for p in paras if p[0] > mid - 10]
        if left and right and any(min(a[3], c[3]) - max(a[1], c[1]) > 0 for a in left for c in right):
            cols = 2
    scanned = not [l for l in m.lines if any(u.host and u.host.gs.tr != 3 for u in l.units)] and bool(m.images)
    return {"page": page, "body": body, "columns": cols, "regions": regs, "tables": tables, "images": len(m.images), "scanned": scanned, "ocr": scanned and bool(m.lines)}


def analyse(root: str, pages: list[int] | None) -> list[dict]:
    _, _, doc = _open(root)
    return [layout(doc, p) for p in (pages if pages is not None else range(doc.page_count)) if 0 <= p < doc.page_count]


def region_detect(root: str, page: int, rect: list, lang: str) -> dict:
    from .pdf.ocr import region_info

    r, _, doc = _open(root)
    return region_info(Ctx(doc, r), page, rect, lang)


# ---- preview -----------------------------------------------------------------
def preview(root: str, name: str, params: dict, width: int = 700, limit: int = 4) -> dict:
    """Runs an operation on a throw-away copy and renders the changed pages."""
    r, st, doc = _open(root)
    if st["locked"]:
        raise EditError("The author restricted editing. Unlock the document with its owner password first.")
    if name not in OPS:
        raise EditError("Unknown operation")
    new = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    c = Ctx(new, r)
    res = OPS[name][0](c, **params) or {}
    new = pymupdf.open(stream=new.tobytes(), filetype="pdf")
    shot = lambda d, i: "data:image/png;base64," + base64.b64encode(d[i].get_pixmap(matrix=pymupdf.Matrix(*([width / d[i].rect.width] * 2)), alpha=False).tobytes("png")).decode()
    idx = {doc.page_xref(i): i for i in range(doc.page_count)}
    ch = sorted(idx[x] for x in c.changed if x in idx)
    return {"pages": [{"page": i, "before": shot(doc, i), "after": shot(new, i)} for i in ch[:limit]], "changed": ch, "warnings": c.warnings, "result": res}


# ---- validation ----------------------------------------------------------------
def _pdfium(pdf: pdfium.PdfDocument, i: int, dpi: int) -> np.ndarray:
    return pdf[i].render(scale=dpi / 72, draw_annots=True).to_numpy()[:, :, :3].astype(np.int16)


def validate(root: str, max_pages: int = 200, dpi: int = 72) -> dict:
    """Compares the original upload with the current state, using PDFium, i.e. a
    renderer that is independent from the library that made the edits."""
    r, st, doc = _open(root)
    data = (r / "working.pdf").read_bytes()
    base = data[: st["base"]]
    old = pymupdf.open(stream=base, filetype="pdf")
    oi = {old.page_xref(i): i for i in range(old.page_count)}
    touched = {x for e in st["history"][: st["cursor"]] for x in e["pages"]}
    A, B = pdfium.PdfDocument(base), pdfium.PdfDocument(data)
    try:
        A.init_forms(), B.init_forms()
    except Exception:
        pass
    pages, ok = [], True
    for i in range(min(doc.page_count, max_pages)):
        x = doc.page_xref(i)
        if x not in oi:
            pages.append({"page": i, "status": "new", "diff": None})
            continue
        a, b = _pdfium(A, oi[x], dpi), _pdfium(B, i, dpi)
        if a.shape != b.shape:
            pages.append({"page": i, "status": "edited", "diff": 100.0, "rect": None, "note": "page size changed"})
            continue
        d = np.abs(a - b).max(axis=2) > 24
        row: dict[str, Any] = {"page": i, "status": "edited" if x in touched else "untouched", "diff": round(float(d.mean()) * 100, 3)}
        if d.any():
            ys, xs = np.where(d)
            k = 72 / dpi
            row["rect"] = [round(float(v) * k, 1) for v in (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)]
            if x not in touched:
                ok = False
                row["status"] = "unexpected"
        pages.append(row)
    orig_objs = old.xref_length()
    changed = sum(1 for k in range(1, orig_objs) if k < doc.xref_length() and doc.xref_object(k) != old.xref_object(k))
    return {"ok": ok, "pages": pages, "original_bytes_intact": True if st["repaired"] or st["encrypted"] else base == (r / "original.pdf").read_bytes(),
            "objects": {"original": orig_objs - 1, "modified": changed, "added": max(0, doc.xref_length() - orig_objs)}, "checked": len(pages), "total": doc.page_count, "renderer": "PDFium"}


# ---- export ---------------------------------------------------------------------
PERMS = {"print": pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ, "copy": pymupdf.PDF_PERM_COPY, "modify": pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ASSEMBLE, "annotate": pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM}


def export(root: str, out: str, mode: str = "standard", user_password: str = "", owner_password: str = "", permissions: list[str] | None = None, quality: str = "medium") -> dict:
    r, st, doc = _open(root)
    hist = st["history"][: st["cursor"]]
    redacted = any("redacted" in e["flags"] for e in hist)
    if mode == "incremental":
        if redacted:
            raise EditError("This document was redacted. An incremental save would keep the removed content inside the file, so choose the standard export.")
        if user_password or owner_password:
            raise EditError("Encryption needs the standard export")
        shutil.copyfile(r / "working.pdf", out)
    else:
        kw: dict[str, Any] = {"garbage": 3, "deflate": True}
        if mode == "compressed":
            dpi, q = {"low": (96, 50), "medium": (150, 70), "high": (220, 85)}.get(quality, (150, 70))
            doc.rewrite_images(dpi_threshold=int(dpi * 1.3), dpi_target=dpi, quality=q)
            kw.update(garbage=4, deflate_images=True, deflate_fonts=True, use_objstms=1)
        if user_password or owner_password:
            perm = pymupdf.PDF_PERM_ACCESSIBILITY
            for p in permissions if permissions is not None else list(PERMS):
                perm |= PERMS.get(p, 0)
            import secrets

            kw.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=user_password, owner_pw=owner_password or secrets.token_urlsafe(24), permissions=perm)
        doc.save(out, **kw)
    # the result must open in an independent engine
    chk = pdfium.PdfDocument(out, password=user_password or None)
    if len(chk) != doc.page_count:
        raise RuntimeError("export verification failed")
    chk[0].render(scale=0.2)
    size = Path(out).stat().st_size
    return {"size": size, "original_size": (r / "original.pdf").stat().st_size, "pages": doc.page_count, "signature_warning": st["signed"] and bool(hist or mode != "incremental")}


def extract_pages(root: str, out: str, groups: list[list[int]], names: list[str]) -> dict:
    """One output PDF per group; several groups become a ZIP."""
    import zipfile

    _, _, doc = _open(root)
    for g in groups:
        if not g or any(not 0 <= p < doc.page_count for p in g):
            raise EditError("Page range is outside the document")
    blobs = []
    for g in groups:
        d = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
        d.select(g)
        blobs.append(d.tobytes(garbage=3, deflate=True))
    if len(blobs) == 1:
        Path(out).write_bytes(blobs[0])
    else:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            for n, b in zip(names, blobs):
                z.writestr(n, b)
    return {"files": len(blobs)}


# ---- signatures ----------------------------------------------------------------
def sign(root: str, out: str, p12: bytes, password: str, reason: str, location: str, page: int | None, rect: list | None) -> dict:
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.stamp import TextStampStyle

    tmp = out + ".tmp"
    st = load(Path(root))
    export(root, tmp, "incremental" if st["signed"] and not any("redacted" in e["flags"] for e in st["history"][: st["cursor"]]) else "standard")
    key = Path(out + ".p12")
    try:
        key.write_bytes(p12)
        signer = signers.SimpleSigner.load_pkcs12(str(key), passphrase=password.encode() if password else None)
    finally:
        key.unlink(missing_ok=True)
    if signer is None:
        raise EditError("The certificate file or its password is not valid")
    with open(tmp, "rb") as f:
        w = IncrementalPdfFileWriter(f, strict=False)
        name = f"Signature_{int(time.time())}"
        spec = fields.SigFieldSpec(name, on_page=page or 0, box=tuple(int(v) for v in rect) if rect else None)
        ps = signers.PdfSigner(signers.PdfSignatureMetadata(field_name=name, reason=reason or None, location=location or None), signer=signer, new_field_spec=spec,
                               stamp_style=TextStampStyle(stamp_text="Digitally signed by %(signer)s\n%(ts)s") if rect else None)
        with open(out, "wb") as o:
            ps.sign_pdf(w, output=o)
    Path(tmp).unlink()
    return {"signer": signer.subject_name}


def signatures(root: str) -> list[dict]:
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    out = []
    r = Path(root)
    with open(r / "working.pdf", "rb") as f:
        try:
            sigs = PdfFileReader(f, strict=False).embedded_signatures
        except Exception:
            return []
        for s in sigs:
            row: dict[str, Any] = {"field": s.field_name, "signer": None, "intact": False, "modified": True, "trusted": False}
            try:
                v = validate_pdf_signature(s, ValidationContext(allow_fetching=False))
                row.update(signer=v.signing_cert.subject.human_friendly, intact=bool(v.intact and v.valid), modified=v.coverage.name != "ENTIRE_FILE", trusted=bool(v.trusted), time=str(v.signer_reported_dt or ""))
            except Exception as e:
                row["error"] = type(e).__name__
            out.append(row)
    return out
