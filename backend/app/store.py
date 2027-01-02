"""On-disk document sessions.

`working.pdf` only ever grows by PDF incremental updates: the uploaded bytes
stay as an untouched prefix and each operation appends just the objects it
changed. Undo therefore cuts the tail off (and keeps it for redo), which makes
history operation-based and costs disk space only for the delta.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import pymupdf

from .pdf.objects import EditError
from .pdf.ops import OPS, Ctx, box, rotation

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)


def load(root: Path) -> dict:
    return json.loads((root / "state.json").read_text())


def save(root: Path, st: dict) -> None:
    tmp = root / "state.tmp"
    tmp.write_text(json.dumps(st))
    os.replace(tmp, root / "state.json")


def create(data_dir: Path, name: str) -> tuple[str, Path]:
    did = uuid.uuid4().hex
    root = data_dir / did
    for d in ("assets", "cache", "redo", "exports", "fonts"):
        (root / d).mkdir(parents=True)
    os.chmod(root, 0o700)
    save(root, {"id": did, "name": name, "created": time.time(), "ready": False})
    return did, root


def prepare(root: str, max_pages: int, password: str | None = None) -> dict:
    """Validate original.pdf and derive the working copy."""
    r = Path(root)
    st = load(r)
    src = r / "original.pdf"
    with open(src, "rb") as f:
        if b"%PDF-" not in f.read(1024):
            raise EditError("This file is not a PDF")
    try:
        doc = pymupdf.open(src, filetype="pdf")
    except Exception as e:
        raise EditError("The PDF is damaged and could not be repaired") from e
    encrypted = bool(doc.metadata and doc.metadata.get("encryption")) or doc.needs_pass
    locked = False
    if doc.needs_pass:
        rc = doc.authenticate(password) if password else 0
        if not rc:
            return {"id": st["id"], "name": st["name"], "ready": False, "needs_password": True, "wrong": bool(password)}
        locked = not rc & 4 and not doc.permissions & pymupdf.PDF_PERM_MODIFY
    elif encrypted:
        rc = doc.authenticate(password) if password else 2
        locked = not rc & 4 and not doc.permissions & pymupdf.PDF_PERM_MODIFY
        if password and locked:
            raise EditError("That is not the owner password")
    if not 0 < doc.page_count <= max_pages:
        raise EditError(f"The PDF must have between 1 and {max_pages} pages")
    repaired = doc.is_repaired
    w = r / "working.pdf"
    if encrypted or repaired or not doc.can_save_incrementally():
        doc.save(w, garbage=0, encryption=pymupdf.PDF_ENCRYPT_NONE)
    else:
        shutil.copyfile(src, w)
    js = False
    for x in range(1, min(doc.xref_length(), 200_000)):
        try:
            o = doc.xref_object(x, compressed=True)
        except Exception:
            continue
        if "/JavaScript" in o or "/JS" in o or "/Launch" in o:
            js = True
            break
    size = w.stat().st_size
    st.update({
        "ready": True, "rev": 1, "history": [], "cursor": 0, "base": size, "versions": {}, "locked": locked, "encrypted": encrypted,
        "repaired": repaired, "scripts": js, "signed": doc.get_sigflags() == 3 or _has_signature(doc), "sha": hashlib.sha256(src.read_bytes()).hexdigest(),
    })
    save(r, st)
    return summary(r, st, doc)


def _has_signature(doc: pymupdf.Document) -> bool:
    return doc.get_sigflags() > 0 and any(w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE and w.is_signed for p in doc for w in p.widgets() or [])


def summary(r: Path, st: dict, doc: pymupdf.Document | None = None) -> dict:
    doc = doc or pymupdf.open(r / "working.pdf")
    pages = []
    for i in range(doc.page_count):
        x = doc.page_xref(i)
        b, rot = box(doc, x), rotation(doc, x)
        w, h = (b.height, b.width) if rot in (90, 270) else (b.width, b.height)
        pages.append({"id": x, "v": st["versions"].get(str(x), 1), "width": round(w, 2), "height": round(h, 2), "rotation": rot, "box": [round(v, 2) for v in b]})
    h, c = st["history"], st["cursor"]
    return {
        "id": st["id"], "name": st["name"], "ready": True, "rev": st["rev"], "pages": pages, "locked": st["locked"], "encrypted": st["encrypted"],
        "signed": st["signed"], "scripts": st["scripts"], "repaired": st["repaired"], "redacted": any("redacted" in e["flags"] for e in h[:c]),
        "undo": h[c - 1]["label"] if c else None, "redo": h[c]["label"] if c < len(h) else None, "size": (r / "working.pdf").stat().st_size,
        "history": [{"label": e["label"], "time": e["time"], "bytes": e["after"] - e["before"]} for e in h], "cursor": c,
    }


def run_op(root: str, name: str, params: dict[str, Any], rev: int | None) -> dict:
    r = Path(root)
    st = load(r)
    if not st.get("ready"):
        raise EditError("The document is not open yet")
    if st["locked"]:
        raise EditError("The author restricted editing. Unlock the document with its owner password first.")
    if rev is not None and rev != st["rev"]:
        raise EditError("The document changed in the meantime; please try again")
    if name not in OPS:
        raise EditError("Unknown operation")
    fn, label = OPS[name]
    w = r / "working.pdf"
    before = w.stat().st_size
    doc = pymupdf.open(w)
    ctx = Ctx(doc, r)
    try:
        res = fn(ctx, **params) or {}
        doc.save(w, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        doc.close()
        check = pymupdf.open(w)
        if check.is_repaired or not check.page_count:
            raise RuntimeError("the updated file failed its integrity check")
        check.close()
    except BaseException as e:
        try:
            doc.close()
        except Exception:
            pass
        with open(w, "r+b") as f:
            f.truncate(before)
        if isinstance(e, TypeError) and "argument" in str(e):
            raise EditError("Invalid parameters for this operation") from e
        raise
    for f in (r / "redo").iterdir():
        f.unlink()
    after = w.stat().st_size
    st["rev"] += 1
    st["history"] = st["history"][: st["cursor"]] + [{
        "op": name, "label": params.get("label") or label, "time": time.time(), "before": before, "after": after,
        "pages": sorted(ctx.changed), "flags": sorted(ctx.flags)}]
    st["cursor"] += 1
    for x in ctx.changed:
        st["versions"][str(x)] = st["rev"]
    save(r, st)
    return {"doc": summary(r, st), "result": res, "warnings": ctx.warnings}


def undo_redo(root: str, redo: bool) -> dict:
    r = Path(root)
    st = load(r)
    w, c = r / "working.pdf", st["cursor"]
    if redo:
        if c >= len(st["history"]):
            raise EditError("Nothing to redo")
        e = st["history"][c]
        tail = r / "redo" / f"{c}.bin"
        with open(w, "ab") as out, open(tail, "rb") as f:
            shutil.copyfileobj(f, out)
        tail.unlink()
        st["cursor"] = c + 1
    else:
        if not c:
            raise EditError("Nothing to undo")
        e = st["history"][c - 1]
        with open(w, "r+b") as f:
            f.seek(e["before"])
            (r / "redo" / f"{c - 1}.bin").write_bytes(f.read())
            f.truncate(e["before"])
        st["cursor"] = c - 1
    st["rev"] += 1
    for x in e["pages"]:
        st["versions"][str(x)] = st["rev"]
    save(r, st)
    return {"doc": summary(r, st), "result": {"label": e["label"]}, "warnings": []}


def get_summary(root: str) -> dict:
    r = Path(root)
    st = load(r)
    return summary(r, st) if st.get("ready") else {"id": st["id"], "name": st["name"], "ready": False, "needs_password": True}


def cleanup(data_dir: Path, ttl_hours: int) -> int:
    n, now = 0, time.time()
    for d in data_dir.iterdir() if data_dir.exists() else []:
        try:
            if d.name.startswith("_"):
                continue
            if d.is_dir() and now - (d / "state.json").stat().st_mtime > ttl_hours * 3600:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        except FileNotFoundError:
            if now - d.stat().st_mtime > 3600:
                shutil.rmtree(d, ignore_errors=True)
    return n
