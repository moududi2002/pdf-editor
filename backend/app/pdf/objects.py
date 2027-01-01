"""Thin helpers over PyMuPDF's low level xref API."""
from __future__ import annotations

from typing import Any

import pymupdf

from .content import Name, Ref, num, parse_object, pdf_str


class EditError(Exception):
    """User-facing, expected failure of an editing operation."""


def get_obj(doc: pymupdf.Document, xref: int) -> Any:
    return parse_object(doc.xref_object(xref, compressed=True))


def deref(doc: pymupdf.Document, v: Any) -> Any:
    hops = 0
    while isinstance(v, Ref):
        v = get_obj(doc, v.num) if 0 < v.num < doc.xref_length() else None
        hops += 1
        if hops > 20:
            return None
    return v


def to_pdf(v: Any) -> str:
    if isinstance(v, Ref):
        return f"{v.num} 0 R"
    if isinstance(v, Name):
        out = "".join(
            c if 33 <= ord(c) < 127 and c not in "()<>[]{}/%#" else "".join(f"#{b:02X}" for b in c.encode("utf-8", "surrogateescape"))
            for c in v
        )
        return "/" + out
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return num(v)
    if isinstance(v, bytes):
        return pdf_str(v)
    if isinstance(v, dict):
        return "<<" + "".join(f"{to_pdf(Name(k))} {to_pdf(x)}" for k, x in v.items()) + ">>"
    if isinstance(v, (list, tuple)):
        return "[" + " ".join(to_pdf(x) for x in v) + "]"
    return str(v)


def new_obj(doc: pymupdf.Document, value: Any, stream: bytes | None = None) -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, value if isinstance(value, str) else to_pdf(value))
    if stream is not None:
        doc.update_stream(xref, stream, new=True, compress=True)
    return xref


def inherited(doc: pymupdf.Document, page_xref: int, key: str) -> Any:
    x, seen = page_xref, set()
    while x and x not in seen:
        seen.add(x)
        d = get_obj(doc, x)
        if not isinstance(d, dict):
            return None
        if key in d:
            return d[key]
        p = d.get("Parent")
        x = p.num if isinstance(p, Ref) else 0
    return None


def add_resource(doc: pymupdf.Document, holder_xref: int, category: str, name: str, ref: int) -> None:
    """Register `name` in the /Resources of a page or form, handling inheritance
    and indirect sub-dictionaries without disturbing existing entries."""
    d = get_obj(doc, holder_xref)
    res = d.get("Resources")
    if res is None:
        res = inherited(doc, holder_xref, "Resources") or {}
        doc.xref_set_key(holder_xref, "Resources", to_pdf(res))
    target, prefix = holder_xref, "Resources/"
    if isinstance(res, Ref):
        target, prefix, res = res.num, "", deref(doc, res) or {}
    cat = res.get(category)
    if isinstance(cat, Ref):
        cd = deref(doc, cat) or {}
        cd[name] = Ref(ref)
        doc.update_object(cat.num, to_pdf(cd))
    else:
        cat = dict(cat or {})
        cat[name] = Ref(ref)
        doc.xref_set_key(target, prefix + category, to_pdf(cat))


def page_content(doc: pymupdf.Document, page_xref: int) -> bytes:
    c = get_obj(doc, page_xref).get("Contents")
    if isinstance(c, Ref) and isinstance(get_obj(doc, c.num), list):
        c = get_obj(doc, c.num)
    refs = [c] if isinstance(c, Ref) else (c or [])
    return b"\n".join(doc.xref_stream(r.num) or b"" for r in refs if isinstance(r, Ref))


def set_page_content(doc: pymupdf.Document, page_xref: int, data: bytes) -> None:
    """Always writes a fresh stream: content streams may be shared by pages."""
    x = new_obj(doc, {}, data)
    doc.xref_set_key(page_xref, "Contents", f"{x} 0 R")
