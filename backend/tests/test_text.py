import pymupdf
import pytest

from app.pdf.objects import EditError
from conftest import diff_rows, embedded_pdf


def style(s, text, page=0):
    j = s.model(page).to_json()
    return next(l for l in j["lines"] if text in l["text"])["runs"]


@pytest.mark.parametrize("name", ["chrome_mixed.pdf", "libreoffice_mixed.pdf"])
def test_rewriting_every_line_is_pixel_identical(open_pdf, name):
    s = open_pdf(name)
    before = s.pixels(dpi=120)
    m = s.model()
    s.op("text.many", edits=[{"page": 0, "line": l.id, "text": l.text} for l in m.lines])
    assert diff_rows(before, s.pixels(dpi=120), 0) is None


def test_partial_edit_keeps_everything_else(open_pdf):
    """The headline requirement of the specification."""
    s = open_pdf(embedded_pdf())
    before, line = s.pixels(), s.find("Learning 1")
    old = style(s, "Learning 1")[0]
    s.op("text.edit", page=0, line=line.id, text="Artificial Learning and Machine Learning 1")
    new = style(s, "Learning 1")
    assert [l for l in s.texts() if "Learning" in l][1] == "Artificial Learning and Machine Learning 1"
    assert len(new) == 1 and {k: new[0][k] for k in ("font", "size", "color", "bold")} == {k: old[k] for k in ("font", "size", "color", "bold")}
    assert not s.last["warnings"]
    lo, hi = diff_rows(before, s.pixels())
    assert 115 < lo and hi < 136  # only the edited line (baseline 130) changed
    assert diff_rows(s.pixels(1), before * 0 + s.pixels(1, data=(s.root / "original.pdf").read_bytes())) is None
    assert s.bytes.startswith((s.root / "original.pdf").read_bytes())


def test_missing_glyph_uses_matching_font_and_tells_user(open_pdf):
    s = open_pdf(embedded_pdf())
    s.op("text.edit", page=0, line=s.find("Learning 0").id, text="Quantum Xylophone and Machine Learning 0")
    fonts = {r["family"] for r in style(s, "Learning 0")}
    assert fonts == {"Tinos"}  # the same family from the library: no visible change, no warning
    d = pymupdf.open()
    d.new_page().insert_text((72, 100), "Plain")
    s2 = open_pdf(d.tobytes())
    s2.op("text.edit", page=0, line="t0", text="Plain বাংলা")
    assert s2.texts() == ["Plain বাংলা"] and "Helvetica" in s2.last["warnings"][0]


def test_bangla_edit_same_font(open_pdf):
    s = open_pdf("chrome_mixed.pdf")
    line = s.find("বাংলা")
    new = line.text.replace("দ্রুত", "অত্যন্ত দ্রুত")
    s.op("text.edit", page=0, line=line.id, text=new)
    assert new in s.texts()
    assert {r["family"] for r in style(s, "বাংলা")} == {"HindSiliguri", "Hind Siliguri"} or {r["font"] for r in style(s, "বাংলা")} == {"HindSiliguri-Regular"}
    assert not s.last["warnings"]
    # a second edit of already edited Bangla text
    line = s.find("অত্যন্ত")
    s.op("text.edit", page=0, line=line.id, text=line.text.replace("অত্যন্ত ", ""))
    assert any("গবেষণা দ্রুত এগিয়ে" in __import__("unicodedata").normalize("NFC", t) or "গবেষণা দ্রুত" in t for t in s.texts())


def test_paragraph_reflow_keeps_leading_lines(open_pdf):
    s = open_pdf("chrome_mixed.pdf")
    m = s.model()
    b = next(b for b in m.blocks if len(b.lines) >= 4)
    before = s.pixels()
    first = b.lines[0]
    from app.pdf.model import block_text

    s.op("text.block", page=0, block=b.id, text=block_text(b).replace("deep learning", "very deep reinforcement learning"))
    texts = s.texts()
    assert first.text in texts
    lo, _ = diff_rows(before, s.pixels())
    assert lo > 792 - first.P + 3
    assert any("very deep reinforcement" in t for t in texts)


def test_styles_round_trip(open_pdf):
    s = open_pdf("chrome_mixed.pdf")
    t = "Artificial Intelligence and Machine Learning"
    s.op("text.style", items=[{"page": 0, "line": s.find(t).id, "range": [0, 10]}], style={"color": "#c00000", "italic": True, "underline": True, "size": 24, "opacity": 0.5, "spacing": 1})
    r = style(s, t)
    assert r[0]["end"] in (10, 11) and r[0]["color"] == "#c00000" and r[0]["italic"] and r[0]["underline"] and r[0]["size"] == 24 and r[0]["opacity"] == 0.5 and r[0]["spacing"] == 1
    assert r[1]["color"] != "#c00000" and not r[1]["underline"] and not r[1]["italic"]
    s.op("text.style", items=[{"page": 0, "line": s.find(t).id}], style={"italic": False, "underline": False, "bold": False})
    r = style(s, t)
    assert not any(x["italic"] or x["underline"] or x["bold"] for x in r)


def test_synthetic_bold_keeps_original_font(open_pdf, monkeypatch):
    from app.pdf import editor

    monkeypatch.setattr(editor, "variant", lambda *a, **k: None)
    s = open_pdf(embedded_pdf())
    s.op("text.style", items=[{"page": 0, "line": s.find("Learning 3").id}], style={"bold": True, "italic": True})
    r = style(s, "Learning 3")
    assert r[0]["font"] == "Carlito" or "Carlito" in r[0]["font"]
    assert r[0]["bold"] and r[0]["italic"] and "synthesised" in s.last["warnings"][0]


def test_move_delete_insert(open_pdf):
    s = open_pdf(embedded_pdf())
    l = s.find("Learning 2")
    s.op("text.move", page=0, lines=[l.id], dx=30, dy=-200)
    n = s.find("Learning 2")
    assert abs(n.L0 - l.L0 - 30) < 0.05 and abs(n.P - l.P + 200) < 0.05
    s.op("text.delete", page=0, lines=[n.id])
    assert not any("Learning 2" in t for t in s.texts())
    s.op("text.insert", page=0, x=72, y=500, text="নতুন লেখা and English", size=16, font="Noto Serif Bengali")
    assert "নতুন লেখা and English" in s.texts()


def test_find_replace_across_lines_and_pages(open_pdf):
    s = open_pdf("chrome_mixed.pdf")
    r = s.op("text.replace", find="statistical algorithms", replace="numerical methods")
    assert r["result"]["replaced"] == 1  # spans a line break
    assert "numerical methods" in " ".join(s.texts())
    s = open_pdf(embedded_pdf())
    assert s.op("text.replace", find="machine", replace="Deep")["result"]["replaced"] == 8
    assert not any("Machine" in t for t in s.texts(1))


def test_rotated_text_and_page(open_pdf):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((200, 400), "Vertical label", rotate=90)
    p.insert_text((72, 100), "Flat label")
    p.set_rotation(90)
    s = open_pdf(d.tobytes())
    l = s.find("Vertical")
    s.op("text.edit", page=0, line=l.id, text="Vertical banner")
    n = s.find("Vertical")
    assert n.text == "Vertical banner" and abs(n.angle - l.angle) < 1e-6 and abs(n.L0 - l.L0) < 0.01 and abs(n.P - l.P) < 0.01


def test_text_in_shared_form_is_copied_on_write(open_pdf):
    src = pymupdf.open()
    src.new_page(width=300, height=100).insert_text((20, 50), "Letterhead Ltd")
    d = pymupdf.open()
    for _ in range(2):
        d.new_page().show_pdf_page(pymupdf.Rect(50, 50, 350, 150), src, 0)
    s = open_pdf(d.tobytes())
    s.op("text.edit", page=0, line=s.find("Letterhead").id, text="Letterhead Inc")
    assert s.texts(0) == ["Letterhead Inc"] and s.texts(1) == ["Letterhead Ltd"]


def test_bad_requests_leave_document_untouched(open_pdf):
    s = open_pdf(embedded_pdf())
    b = s.bytes
    for name, kw in [("text.edit", {"page": 0, "line": "t999", "text": "x"}), ("text.edit", {"page": 9, "line": "t0", "text": "x"}), ("nope", {}), ("text.edit", {"foo": 1}), ("text.style", {"items": [{"page": 0, "line": "t0"}], "style": {"color": "javascript"}})]:
        with pytest.raises(EditError):
            s.op(name, **kw)
    assert s.bytes == b
