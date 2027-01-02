"""Browser test of the whole application. Needs the frontend (E2E_URL, default
http://localhost:3000) and backend running, plus `pip install playwright`."""
import os
import re
import sys
from pathlib import Path

import pymupdf
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend" / "tests")]
from conftest import embedded_pdf, picture, scanned_pdf  # noqa: E402

URL = os.getenv("E2E_URL", "http://localhost:3000")
FIX = ROOT / "backend" / "tests" / "fixtures" / "chrome_mixed.pdf"


class Ui:
    def __init__(self, page, tmp):
        self.p, self.tmp, self.errors = page, tmp, []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)

    def open(self, data, name="doc.pdf"):
        f = self.tmp / name
        f.write_bytes(data)
        self.p.goto(URL)
        self.p.set_input_files("[data-testid=open-input]", str(f))
        self.ready()
        return self

    def ready(self, page=0):
        self.p.wait_for_selector(f"[data-testid=page-{page}][data-drawn=true]", timeout=30000)
        self.p.wait_for_timeout(150)

    def api(self, path):
        return self.p.evaluate("async p => (await fetch(`/api/docs/${location.hash.slice(1)}${p}`)).json()", path)

    def model(self, n=0):
        return self.api(f"/pages/{n}")

    def texts(self, n=0):
        return [l["text"] for l in self.model(n)["lines"]]

    def at(self, x, y, n=0):
        info = self.api("")["pages"][n]
        b = self.p.locator(f"[data-testid=page-{n}]").bounding_box()
        z = b["width"] / info["width"]
        return b["x"] + (x - info["box"][0]) * z, b["y"] + (info["box"][3] - y) * z

    def line(self, text, n=0):
        l = next(l for l in self.model(n)["lines"] if text in l["text"])
        q = l["quad"]
        return self.at(sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4, n)

    def drag(self, a, b):
        m = self.p.mouse
        m.move(*a), m.down(), m.move((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), m.move(*b), m.up()

    def tool(self, group, label):
        self.p.get_by_role("tab", name=group, exact=True).click()
        self.p.get_by_role("navigation").get_by_label(label, exact=True).click()

    def step(self, action):
        """Performs an action and waits until the server has applied it."""
        rev = self.api("")["rev"]
        action()
        for _ in range(400):
            if self.api("")["rev"] > rev and not self.p.locator(".animate-spin").count():
                break
            self.p.wait_for_timeout(100)
        else:
            raise AssertionError("the operation was never applied")
        self.p.wait_for_function("() => !document.querySelector('[data-testid=page-0]') || document.querySelector('[data-testid=page-0]').dataset.drawn === 'true'", timeout=30000)
        self.p.wait_for_timeout(350)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
        yield b
        b.close()


@pytest.fixture
def ui(browser, tmp_path):
    c = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    u = Ui(c.new_page(), tmp_path)
    yield u
    u.p.screenshot(path=str(tmp_path / "last.png"))
    assert not [e for e in u.errors if "422" not in e], u.errors
    c.close()


def test_text_editing(ui):
    ui.open(FIX.read_bytes())
    p = ui.p
    p.mouse.dblclick(*ui.line("Artificial"))
    p.fill("[data-testid=text-editor]", "Quantum Computing and Machine Learning")
    ui.step(lambda: p.keyboard.press("Enter"))
    assert "Quantum Computing and Machine Learning" in ui.texts()
    # style only the first word
    p.mouse.dblclick(*ui.line("Quantum"))
    p.keyboard.press("Home")
    for _ in range(7):
        p.keyboard.press("Shift+ArrowRight")
    ui.step(lambda: p.get_by_role("button", name="Underline", exact=True).click())
    r = next(l for l in ui.model()["lines"] if "Quantum" in l["text"])["runs"]
    assert r[0]["underline"] and not r[1]["underline"]
    # whole paragraph, in Bangla
    p.mouse.dblclick(*ui.line("Machine learning is"))
    p.get_by_role("button", name="Whole paragraph").click()
    v = p.input_value("[data-testid=text-editor]")
    p.fill("[data-testid=text-editor]", v.replace("explicit instructions", "স্পষ্ট নির্দেশনা (explicit instructions)"))
    ui.step(lambda: p.get_by_role("button", name="Apply", exact=True).click())
    assert "স্পষ্ট নির্দেশনা" in " ".join(ui.texts())
    # move by dragging, then properties panel, then undo everything
    x, y = ui.line("Bogura")
    p.mouse.click(x, y)
    ui.step(lambda: ui.drag((x, y), (x + 120, y + 30)))
    nx, _ = ui.line("Bogura")
    assert abs(nx - x - 120) < 3
    p.mouse.click(*ui.line("Dhaka"))
    ui.step(lambda: (p.get_by_label("Size", exact=True).fill("18"), p.keyboard.press("Enter")))
    assert next(l for l in ui.model()["lines"] if l["text"] == "Dhaka")["size"] == 18
    for _ in range(5):
        ui.step(lambda: p.keyboard.press("Control+z"))
    assert "Artificial Intelligence and Machine Learning" in ui.texts()
    assert p.get_by_label(re.compile("^Undo")).is_disabled()


def test_add_select_copy_delete(ui):
    ui.open(embedded_pdf())
    p = ui.p
    ui.tool("Edit", "Add text")
    p.mouse.click(*ui.at(320, 450))
    p.fill("[data-testid=ask-text]", "নতুন লাইন here")
    ui.step(lambda: p.get_by_role("button", name="Add", exact=True).click())
    assert "নতুন লাইন here" in ui.texts()
    ui.tool("Edit", "Select text")
    q = next(l for l in ui.model()["lines"] if "Learning 1" in l["text"])["quad"]
    y = (q[0][1] + q[3][1]) / 2
    ui.drag(ui.at(q[0][0] + 1, y), ui.at(q[1][0] - 1, y))
    ui.step(lambda: p.get_by_role("button", name="Highlight", exact=True).last.click())
    assert ui.model()["annots"][0]["kind"] == "Highlight"
    ui.tool("Edit", "Edit objects")
    p.mouse.click(*ui.line("Learning 2"))
    ui.step(lambda: p.keyboard.press("Delete"))
    assert not any("Learning 2" in t for t in ui.texts())


def test_images(ui):
    ui.open(embedded_pdf())
    p = ui.p
    img = ui.tmp / "n.png"
    img.write_bytes(picture(200, 200, (180, 20, 20)))
    p.mouse.click(*ui.at(160, 482))
    p.get_by_label("Flip horizontally").wait_for()
    ui.step(lambda: ui.drag(ui.at(160, 482), ui.at(260, 402)))
    m = ui.model()["images"][0]["matrix"]
    assert abs(m[4] - 172) < 3 and abs(m[5] - 342) < 3
    p.get_by_label("Flip horizontally").wait_for()
    ui.step(lambda: p.get_by_label("Flip horizontally").click())
    assert ui.model()["images"][0]["matrix"][0] < 0
    ui.step(lambda: p.set_input_files("[data-testid=replace-input]", str(img)))
    assert ui.model()["images"][0]["width"] == 200
    p.mouse.click(*ui.at(262, 402))
    p.get_by_label("Crop", exact=True).click()
    ui.step(lambda: ui.drag(ui.at(220, 360), ui.at(262, 440)))
    assert ui.model()["images"][0]["crop"] != [0, 0, 1, 1]
    p.set_input_files("[data-testid=image-input]", str(img))
    ui.step(lambda: p.mouse.click(*ui.at(400, 480)))
    assert len(ui.model()["images"]) == 2


def test_comment_tools(ui):
    ui.open(embedded_pdf())
    p = ui.p
    for name in ("Draw", "Line", "Arrow", "Rectangle", "Ellipse", "Stamp"):
        ui.tool("Comment", name)
        ui.step(lambda: ui.drag(ui.at(330, 500), ui.at(480, 420)))
    ui.tool("Comment", "Highlight")
    q = next(l for l in ui.model()["lines"] if "Learning 0" in l["text"])["quad"]
    ui.step(lambda: ui.drag(ui.at(q[3][0], q[3][1] + 4), ui.at(q[3][0] + 80, q[3][1] + 4)))
    ui.tool("Comment", "Sticky note")
    p.mouse.click(*ui.at(500, 700))
    p.fill("[data-testid=ask-text]", "দেখুন")
    ui.step(lambda: p.get_by_role("button", name="Add", exact=True).click())
    assert {a["kind"] for a in ui.model()["annots"]} >= {"Ink", "Line", "Square", "Circle", "Stamp", "Highlight", "Text"}
    p.get_by_role("tab", name="Comments").click()
    p.get_by_text("দেখুন").first.wait_for()


def test_forms_and_redaction(ui):
    ui.open(embedded_pdf())
    p = ui.p
    ui.tool("Forms", "Text field")
    ui.drag(ui.at(320, 600), ui.at(520, 570))
    ui.step(lambda: p.get_by_role("button", name="Add", exact=True).click())
    ui.tool("Edit", "Edit objects")
    p.mouse.click(*ui.at(400, 585))
    p.fill("[data-testid=field-value]", "ঢাকা")
    ui.step(lambda: p.get_by_role("button", name="Fill in").click())
    assert ui.model()["fields"][0]["value"] == "ঢাকা"
    ui.tool("Document", "Redact")
    q = next(l for l in ui.model()["lines"] if "Learning 1" in l["text"])["quad"]
    ui.drag(ui.at(q[3][0] - 2, q[3][1] - 1), ui.at(q[1][0] + 2, q[1][1] + 1))
    ui.step(lambda: p.get_by_role("button", name="Remove content").click())
    assert not any("Learning 1" in t for t in ui.texts())


def test_pages_find_and_export(ui):
    ui.open(embedded_pdf())
    p = ui.p
    ui.step(lambda: p.get_by_label("Insert blank page").click())
    ui.step(lambda: p.locator("[data-testid=thumb-1]").drag_to(p.locator("[data-testid=thumb-0]"), target_position={"x": 60, "y": 10}))
    assert ui.texts(0) == [] and len(ui.texts(1)) == 4
    p.keyboard.press("Control+f")
    p.fill("[data-testid=find]", "machine")
    p.keyboard.press("Enter")
    p.get_by_text("1 / 8").wait_for()
    p.fill("[data-testid=replace]", "Deep")
    ui.step(lambda: p.locator("[data-testid=replace-all]").click())
    assert all("Deep Learning" in t for t in ui.texts(1))
    p.get_by_role("button", name="Close", exact=True).click()
    p.get_by_role("button", name="Download").click()
    with p.expect_download() as d:
        p.locator("[data-testid=export-go]").click()
    d.value.save_as(ui.tmp / "out.pdf")
    doc = pymupdf.open(ui.tmp / "out.pdf")
    assert doc.page_count == 3 and "Deep Learning" in doc[1].get_text()


def test_scan_and_assistant(ui):
    ui.open(scanned_pdf())
    p = ui.p
    ui.tool("Document", "OCR")
    ui.step(lambda: p.get_by_role("button", name="Run OCR").click())
    assert any("invoice" in t for t in ui.texts())
    ui.tool("Edit", "Edit scanned or outlined text")
    ui.drag(ui.at(36, 244), ui.at(360, 210))
    p.wait_for_function("() => document.querySelector('[data-testid=ask-text]')?.value.includes('invoice')", timeout=30000)
    p.fill("[data-testid=ask-text]", "Scanned receipt number 1")
    ui.step(lambda: p.get_by_role("button", name="Replace", exact=True).click())
    assert any(l["text"] == "Scanned receipt number 1" and not l["hidden"] for l in ui.model()["lines"])
    p.get_by_role("tab", name="Assistant").click()
    p.fill("[data-testid=ai-input]", "“receipt” এর বদলে “voucher” লেখো")
    p.keyboard.press("Enter")
    p.get_by_role("button", name="Preview").click()
    ui.step(lambda: p.get_by_role("button", name="Apply changes").click())
    assert any("voucher" in t for t in ui.texts())


@pytest.mark.parametrize("name,button", [("Watermark", "Add watermark"), ("Header, footer, page numbers", "Add to pages"), ("Bates numbers", "Add numbers")])
def test_page_mark_dialogs(ui, name, button):
    ui.open(embedded_pdf())
    n = len(ui.texts(1))
    ui.tool("Document", name)
    ui.step(lambda: ui.p.get_by_role("button", name=button).click())
    assert len(ui.texts(1)) == n + 1


def test_compare_share_bangla(ui):
    ui.open(embedded_pdf())
    p = ui.p
    p.mouse.click(*ui.line("Learning 3"))
    ui.step(lambda: p.keyboard.press("ArrowDown"))
    ui.tool("Document", "Compare with original")
    p.get_by_text("Pages you did not edit look exactly as before.").wait_for(timeout=30000)
    p.keyboard.press("Escape")
    p.get_by_label("Share", exact=True).click()
    p.get_by_role("button", name="Create link").click()
    p.wait_for_function("() => [...document.querySelectorAll('dialog input')].some(i => i.value.includes('/api/share/'))")
    p.keyboard.press("Escape")
    p.get_by_label("Settings", exact=True).click()
    p.get_by_label("Language").select_option("bn")
    p.get_by_text("সেটিংস").first.wait_for()
