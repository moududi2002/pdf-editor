import io
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="pdfed-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pymupdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw

from app import store
from app.pdf.model import PageModel

FIX = Path(__file__).parent / "fixtures"
FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"


def picture(w=360, h=240, color=(40, 90, 160), fmt="PNG") -> bytes:
    im = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(im)
    d.ellipse((60, 40, w - 60, h - 40), fill=(240, 180, 40))
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def embedded_pdf() -> bytes:
    """Several subsetted, embedded fonts plus an image shared by two pages."""
    d = pymupdf.open()
    for n in range(2):
        p = d.new_page()
        for i, f in enumerate(("Tinos-Regular", "Arimo-Bold", "Cousine-Italic", "Carlito-Regular")):
            p.insert_font(f"F{i}", fontfile=str(FONTS / f"{f}.ttf"))
            p.insert_text((72, 100 + 30 * i), f"Artificial Intelligence and Machine Learning {i}", fontname=f"F{i}", fontsize=14, color=(0.1, 0.2, 0.1 * i))
        p.insert_image(pymupdf.Rect(72, 300, 252, 420), stream=picture())
    d.subset_fonts()
    return d.tobytes(garbage=3, deflate=True)


def scanned_pdf(text="Scanned invoice number 4821", rotate=0) -> bytes:
    s = pymupdf.open()
    p = s.new_page(width=500, height=300)
    p.insert_text((40, 80), text, fontsize=22)
    p.insert_text((40, 130), "Total amount due is 950 taka", fontsize=22)
    pm = p.get_pixmap(dpi=200)
    d = pymupdf.open()
    q = d.new_page(width=500, height=300)
    q.insert_image(q.rect, stream=pm.tobytes("jpeg"))
    return d.tobytes()


class Session:
    """Drives the document store the way the API does."""

    def __init__(self, data: bytes, tmp: Path, name="t.pdf", password=None):
        self.id, self.root = store.create(tmp, name)
        (self.root / "original.pdf").write_bytes(data)
        self.info = store.prepare(str(self.root), 5000, password)

    def op(self, name, /, **kw):
        self.last = store.run_op(str(self.root), name, kw, None)
        return self.last

    def asset(self, data: bytes) -> str:
        aid = os.urandom(16).hex()
        (self.root / "assets" / aid).write_bytes(data)
        return aid

    @property
    def bytes(self):
        return (self.root / "working.pdf").read_bytes()

    @property
    def doc(self):
        return pymupdf.open(stream=self.bytes)

    def model(self, page=0) -> PageModel:
        d = self.doc
        m = PageModel(d, d.page_xref(page))
        m._keep = d
        return m

    def texts(self, page=0):
        return [l.text for l in self.model(page).lines]

    def find(self, text, page=0):
        return next(l for l in self.model(page).lines if text in l.text)

    def pixels(self, page=0, dpi=72, data=None):
        pdf = pdfium.PdfDocument(data or self.bytes)
        pdf.init_forms()
        return pdf[page].render(scale=dpi / 72, draw_annots=True, may_draw_forms=True).to_numpy()[:, :, :3].astype(int)


def diff_rows(a, b, tol=24):
    """Vertical extent (in points at 72 dpi) where two renderings differ."""
    m = np.abs(a - b).max(axis=2) > tol
    ys = np.where(m.any(axis=1))[0]
    return (int(ys.min()), int(ys.max())) if len(ys) else None


@pytest.fixture
def open_pdf(tmp_path):
    return lambda data, **k: Session(data if isinstance(data, bytes) else (FIX / data).read_bytes(), tmp_path, **k)
