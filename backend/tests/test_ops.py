import io

import numpy as np
import pymupdf
import pypdfium2 as pdfium
import pytest

from app import reads, store
from app.pdf.objects import EditError
from conftest import diff_rows, embedded_pdf, picture, scanned_pdf


def test_undo_redo_restores_exact_bytes(open_pdf):
    s = open_pdf(embedded_pdf())
    states = [s.bytes]
    s.op("text.edit", page=0, line="t0", text="One")
    states.append(s.bytes)
    s.op("page.delete", pages=[1])
    states.append(s.bytes)
    s.op("image.delete", page=0, image="i0")
    states.append(s.bytes)
    for want in states[-2::-1]:
        store.undo_redo(str(s.root), False)
        assert s.bytes == want
    for want in states[1:]:
        store.undo_redo(str(s.root), True)
        assert s.bytes == want
    store.undo_redo(str(s.root), False)
    s.op("text.edit", page=0, line="t1", text="Branch")
    with pytest.raises(EditError):
        store.undo_redo(str(s.root), True)


def test_image_lifecycle(open_pdf):
    s = open_pdf(embedded_pdf())
    im = s.model().images[0]
    m = list(im.mat)
    m[4] += 50
    s.op("image.set", page=0, image="i0", matrix=m, crop=[0.25, 0, 1, 1], opacity=0.5)
    n = s.model().images[0]
    assert np.allclose(n.mat, m, atol=1e-3) and n.crop[0] == 0.25 and n.alpha == 0.5
    s.op("image.set", page=0, image="i0", opacity=1, crop=[0, 0, 1, 1])
    s.op("image.replace", page=0, image="i0", asset=s.asset(picture(200, 200, (200, 30, 30), "JPEG")))
    n = s.model().images[0]
    assert (n.w, n.h) == (200, 200)
    bx = s.model(1).images[0]
    assert (bx.w, bx.h) == (360, 240)  # the other page still has the shared original
    before = s.pixels()
    s.op("image.add", page=0, asset=s.asset(picture()), x=300, y=100, width=90)
    assert diff_rows(before, s.pixels())
    assert len(s.model().images) == 2
    s.op("image.delete", page=0, image="i0")
    assert len(s.model().images) == 1


def test_moved_image_escapes_clip(open_pdf):
    s = open_pdf("chrome_mixed.pdf")
    im = s.model().images[0]
    m = list(im.mat)
    m[4] += 200
    m[5] += 300
    s.op("image.set", page=0, image=im.id, matrix=m)
    x, y = int(m[4] + m[0] * 0.6), int(792 - m[5] - m[3] * 0.6)
    assert abs(s.pixels()[y, x] - np.array([240, 180, 40])).max() < 30 or abs(s.pixels()[y, x][::-1] - np.array([240, 180, 40])).max() < 30


def test_pages(open_pdf):
    s = open_pdf(embedded_pdf())
    s.op("page.insert", at=1)
    s.op("page.duplicate", page=0)
    assert s.doc.page_count == 4
    s.op("text.edit", page=1, line="t0", text="Copy only")
    assert "Copy only" in s.texts(1) and "Copy only" not in s.texts(0)
    s.op("page.move", order=[3, 2, 1, 0])
    assert "Copy only" in s.texts(2)
    s.op("page.rotate", pages=[0], angle=90)
    assert s.doc[0].rotation == 90
    s.op("page.crop", pages=[1], rect=[50, 50, 400, 500])
    assert s.last["doc"]["pages"][1]["width"] == 350
    s.op("page.merge", asset=s.asset(scanned_pdf()), at=0)
    assert s.doc.page_count == 5 and s.doc[0].rect.width == 500
    s.op("page.replace", page=1, asset=s.asset(scanned_pdf()))
    assert s.doc.page_count == 5
    with pytest.raises(EditError):
        s.op("page.delete", pages=[0, 1, 2, 3, 4])


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_annotations_land_where_drawn(open_pdf, rot):
    d = pymupdf.open()
    p = d.new_page(width=400, height=600)
    p.insert_text((100, 200), "Target", fontsize=20)
    p.set_cropbox(pymupdf.Rect(20, 30, 380, 580))
    p.set_rotation(rot)
    s = open_pdf(d.tobytes())
    l = s.find("Target")
    r = [l.L0, l.P - 4, l.L1, l.P + 16]
    s.op("annot.add", page=0, kind="rect", rect=r, color="#ff0000", text="বাংলা মন্তব্য", author="M")
    a = reads._annots(s.doc, 0)[0]
    assert np.allclose(a["rect"], r, atol=2) and a["text"] == "বাংলা মন্তব্য"
    s.op("redact.apply", areas=[{"page": 0, "rect": r}])
    assert not s.texts() and not reads._annots(s.doc, 0)


def test_annotation_kinds_and_edits(open_pdf):
    s = open_pdf(embedded_pdf())
    q = s.find("Learning 0").quad
    for k in ("highlight", "underline", "strikeout"):
        s.op("annot.add", page=0, kind=k, quads=[q])
    s.op("annot.add", page=0, kind="note", points=[[300, 300]], text="hi")
    s.op("annot.add", page=0, kind="ink", strokes=[[[100, 100], [120, 140], [150, 90]]])
    s.op("annot.add", page=0, kind="arrow", points=[[100, 200], [200, 250]])
    s.op("annot.add", page=0, kind="circle", rect=[300, 400, 360, 440], fill="#ffeeaa")
    s.op("annot.add", page=0, kind="textbox", rect=[300, 500, 500, 540], text="মন্তব্য box", size=14, color="#003366")
    s.op("annot.add", page=0, kind="stamp", rect=[300, 600, 450, 650], stamp=0)
    an = reads._annots(s.doc, 0)
    assert len(an) == 9
    ink = next(a for a in an if a["kind"] == "Ink")
    s.op("annot.update", page=0, annot=ink["id"], dx=40, dy=10, color="#00aa00")
    n = next(a for a in reads._annots(s.doc, 0) if a["id"] == ink["id"])
    assert abs(n["rect"][0] - ink["rect"][0] - 40) < 1.5 and n["color"] == "#00aa00"
    for a in an:
        s.op("annot.delete", page=0, annot=a["id"])
    assert not reads._annots(s.doc, 0)


def test_forms(open_pdf):
    s = open_pdf(embedded_pdf())
    s.op("form.add", page=0, kind="text", name="full_name", rect=[72, 500, 300, 522])
    s.op("form.add", page=0, kind="checkbox", name="agree", rect=[72, 470, 86, 484])
    s.op("form.add", page=0, kind="combo", name="city", rect=[72, 430, 200, 450], options=["Dhaka", "Bogura"])
    f = {x["name"]: x for x in reads._fields(s.doc, 0)}
    before = s.pixels()
    s.op("form.fill", page=0, field=f["full_name"]["id"], value="আবুল আলা")
    s.op("form.fill", page=0, field=f["agree"]["id"], value=True)
    s.op("form.fill", page=0, field=f["city"]["id"], value="Bogura")
    f = {x["name"]: x for x in reads._fields(s.doc, 0)}
    assert f["full_name"]["value"] == "আবুল আলা" and f["agree"]["value"] is True and f["city"]["value"] == "Bogura"
    assert diff_rows(before, s.pixels())
    s.op("form.flatten")
    assert not reads._fields(s.doc, 0)


def test_redaction_removes_content_from_file(open_pdf, tmp_path):
    s = open_pdf("chrome_mixed.pdf")
    r = s.op("redact.apply", terms=["Rahim", "কৃত্রিম"])
    assert r["result"]["redacted"] == 2
    with pytest.raises(EditError):
        reads.export(str(s.root), str(tmp_path / "x.pdf"), "incremental")
    reads.export(str(s.root), str(tmp_path / "x.pdf"))
    txt = pdfium.PdfDocument(tmp_path / "x.pdf")[0].get_textpage().get_text_range()
    assert "Rahim" not in txt and "Karim" in txt and "কৃত্রিম" not in txt
    d = pymupdf.open(tmp_path / "x.pdf")
    assert not any(b"Rahim" in (d.xref_stream(i) or b"") for i in range(1, d.xref_length()) if d.xref_is_stream(i))


def test_page_marks(open_pdf):
    s = open_pdf(embedded_pdf())
    clean = s.pixels()
    s.op("watermark.add", text="খসড়া DRAFT")
    s.op("headerfooter.add", slots={"tl": "Report", "bc": "পৃষ্ঠা {page} / {pages}"})
    s.op("bates.add", prefix="DU", start=7)
    t = s.texts(1)
    assert "পৃষ্ঠা 2 / 2" in t and "DU000008" in t
    for k in ("watermark", "headerfooter", "bates"):
        s.op("stamp.remove", kind=k)
    assert diff_rows(clean, s.pixels()) is None


def test_document_data(open_pdf):
    s = open_pdf(embedded_pdf())
    s.op("meta.set", title="শিরোনাম", author="Moududi")
    s.op("toc.set", items=[{"level": 1, "title": "অধ্যায় ১", "page": 0}, {"level": 2, "title": "Sub", "page": 1}])
    s.op("attach.add", asset=s.asset(b"hello"), name="a.txt")
    i = reads.doc_info(str(s.root))
    assert i["metadata"]["title"] == "শিরোনাম" and [t["title"] for t in i["toc"]] == ["অধ্যায় ১", "Sub"] and i["attachments"][0]["name"] == "a.txt"
    assert reads.attachment(str(s.root), "a.txt") == b"hello"


def test_encryption(open_pdf, tmp_path):
    s = open_pdf(embedded_pdf())
    out = tmp_path / "enc.pdf"
    reads.export(str(s.root), str(out), user_password="পাস1", owner_password="boss", permissions=["print"])
    d = pymupdf.open(out)
    assert d.needs_pass
    s2 = open_pdf(out.read_bytes())
    assert s2.info["needs_password"]
    assert store.prepare(str(s2.root), 100, "wrong").get("wrong")
    assert store.prepare(str(s2.root), 100, "পাস1")["locked"]  # user password: editing stays forbidden
    with pytest.raises(EditError, match="restricted"):
        s2.op("page.delete", pages=[0])
    assert not store.prepare(str(s2.root), 100, "boss")["locked"]
    s2.op("page.delete", pages=[0])


def test_ocr_keeps_scan_and_aligns(open_pdf):
    s = open_pdf(scanned_pdf())
    before = s.pixels()
    r = s.op("ocr.run", lang="eng")["result"]
    assert r["words"] >= 8 and diff_rows(before, s.pixels()) is None
    l = s.find("invoice")
    assert "Scanned invoice number 4821" in l.text and abs(l.L0 - 40) < 4 and abs(l.P - 220) < 5
    with pytest.raises(EditError):
        open_pdf(embedded_pdf()).op("ocr.run")


def test_scanned_text_edit(open_pdf):
    s = open_pdf(scanned_pdf())
    s.op("ocr.run", lang="eng")
    n = len(s.model().images)
    l = s.find("invoice")
    s.op("region.replace", page=0, rect=[l.L0 - 3, l.P - 7, l.L1 + 3, l.P + 20], text="Scanned receipt number 7777")
    vis = [x for x in s.model().to_json()["lines"] if not x["hidden"]]
    assert vis[0]["text"] == "Scanned receipt number 7777" and 17 < vis[0]["size"] < 27
    assert len(s.model().images) == n + 1  # original scan kept, patch added


def test_outlined_text_fallback(open_pdf):
    d = pymupdf.open()
    p = d.new_page(width=400, height=200)
    from fontTools.pens.svgPathPen import SVGPathPen  # noqa: F401
    from fontTools.ttLib import TTFont
    from conftest import FONTS

    f = TTFont(FONTS / "Arimo-Regular.ttf")
    gs, cm, x, out = f.getGlyphSet(), f.getBestCmap(), 40.0, []
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    from fontTools.pens.qu2cuPen import Qu2CuPen

    for ch in "OUTLINE 42":
        rec = DecomposingRecordingPen(gs)
        gs[cm[ord(ch)]].draw(Qu2CuPen(rec, 1, all_cubic=True))
        k = 30 / f["head"].unitsPerEm
        for o, a in rec.value:
            pts = " ".join(f"{x + px * k:.2f} {100 + py * k:.2f}" for px, py in a)
            out.append({"moveTo": pts + " m", "lineTo": pts + " l", "curveTo": pts + " c", "closePath": "h"}[o])
        out.append("f")
        x += gs[cm[ord(ch)]].width * k
    from app.pdf.objects import set_page_content

    set_page_content(d, p.xref, "\n".join(out).encode())
    s = open_pdf(d.tobytes())
    assert not s.texts()
    info = reads.region_detect(str(s.root), 0, [35, 90, 260, 130], "eng")
    assert isinstance(info["style"]["bold"], bool)
    assert info["text"].replace(" ", "") == "OUTLINE42"
    s.op("region.replace", page=0, rect=[35, 90, 260, 130], text="OUTLINE 43")
    assert s.texts() == ["OUTLINE 43"] and not s.model().paths and not s.model().images


def test_validation_report(open_pdf):
    s = open_pdf(embedded_pdf())
    s.op("text.edit", page=0, line="t0", text="Changed")
    v = reads.validate(str(s.root))
    assert v["ok"] and v["original_bytes_intact"]
    assert [p["status"] for p in v["pages"]] == ["edited", "untouched"] and v["pages"][1]["diff"] == 0


@pytest.mark.parametrize("mode", ["standard", "incremental", "compressed"])
def test_export_modes(open_pdf, tmp_path, mode):
    s = open_pdf("chrome_mixed.pdf")
    s.op("text.edit", page=0, line="t0", text="Exported")
    r = reads.export(str(s.root), str(tmp_path / "o.pdf"), mode)
    assert r["pages"] == 1
    if mode != "compressed":
        assert diff_rows(s.pixels(), s.pixels(data=(tmp_path / "o.pdf").read_bytes())) is None


def _p12():
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12

    k = rsa.generate_private_key(65537, 2048)
    n = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test Signer")])
    now = dt.datetime.now(dt.timezone.utc)
    c = x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(5).not_valid_before(now - dt.timedelta(1)).not_valid_after(now + dt.timedelta(30)).add_extension(
        x509.KeyUsage(True, True, False, False, False, False, False, False, False), True).sign(k, hashes.SHA256())
    return pkcs12.serialize_key_and_certificates(b"t", k, c, None, serialization.BestAvailableEncryption(b"pw"))


def test_digital_signature(open_pdf, tmp_path):
    s = open_pdf(embedded_pdf())
    s.op("text.edit", page=0, line="t0", text="Signed text")
    out = tmp_path / "signed.pdf"
    reads.sign(str(s.root), str(out), _p12(), "pw", "ok", "Dhaka", 0, [300, 100, 480, 150])
    s2 = open_pdf(out.read_bytes())
    assert s2.info["signed"]
    sig = reads.signatures(str(s2.root))[0]
    assert "Test Signer" in sig["signer"] and sig["intact"] and not sig["modified"]
    s2.op("text.edit", page=0, line="t1", text="Tampered")
    assert reads.signatures(str(s2.root))[0]["modified"]
    with pytest.raises(EditError):
        reads.sign(str(s.root), str(out), _p12(), "bad", "", "", 0, None)


def test_sanitize(open_pdf):
    d = pymupdf.open()
    d.new_page()
    x = d.get_new_xref()
    d.update_object(x, "<</S/JavaScript/JS(app.alert\\(1\\))>>")
    d.xref_set_key(d.pdf_catalog(), "OpenAction", f"{x} 0 R")
    s = open_pdf(d.tobytes())
    assert s.info["scripts"]
    s.op("doc.sanitize")
    assert s.doc.xref_get_key(s.doc.pdf_catalog(), "OpenAction")[0] == "null"


def test_damaged_and_foreign_files(open_pdf):
    with pytest.raises(EditError):
        open_pdf(b"GIF89a not a pdf")
    good = embedded_pdf()
    s = open_pdf(good[: len(good) - 200])  # truncated: xref is lost and gets rebuilt
    assert s.info["repaired"]
    s.op("text.edit", page=0, line="t0", text="Still works")
    assert "Still works" in s.texts()
