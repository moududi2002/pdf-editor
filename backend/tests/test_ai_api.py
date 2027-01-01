import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from app import ai, main
from conftest import embedded_pdf, scanned_pdf


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def up(c, data, name="ডক.pdf"):
    r = c.post("/api/docs", files={"file": (name, data, "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()


def test_full_http_flow(client):
    d = up(client, embedded_pdf())
    u = f"/api/docs/{d['id']}"
    r = client.get(u + "/file", headers={"Range": "bytes=0-99"}, params={"rev": 1})
    assert r.status_code == 206 and len(r.content) == 100
    pg = client.get(u + "/pages/0").json()
    e = client.post(u + "/ops", json={"op": "text.edit", "rev": 1, "params": {"page": 0, "line": pg["lines"][0]["id"], "text": "Hello"}}).json()
    assert e["doc"]["rev"] == 2 and e["doc"]["undo"] == "Text changed"
    assert client.post(u + "/ops", json={"op": "page.delete", "rev": 1, "params": {"pages": [0]}}).status_code == 422
    assert client.get(u + "/file", params={"rev": 1}).status_code == 409
    assert client.get(u + "/search", params={"q": "hello"}).json()["total"] == 1
    assert client.get(u + "/pages/1/thumb").content[:4] == b"\x89PNG"
    x = client.post(u + "/export", json={}).json()
    f = client.get(x["url"])
    assert f.content[:5] == b"%PDF-" and "attachment" in f.headers["content-disposition"] and f.headers["x-content-type-options"] == "nosniff"
    z = client.post(u + "/extract", json={"groups": [[0], [1]]}).json()
    assert client.get(z["url"]).content[:2] == b"PK"
    s = client.post(u + "/share", json={"hours": 1}).json()
    assert client.get(s["path"]).content[:5] == b"%PDF-"
    assert client.get("/api/share/" + "a" * 32).status_code == 422
    assert client.post(u + "/undo").json()["doc"]["redo"] == "Text changed"
    client.delete(u)
    assert client.get(u).status_code == 422


def test_rejects_bad_uploads(client):
    assert client.post("/api/docs", files={"file": ("x.pdf", b"<html>", "application/pdf")}).status_code == 422
    assert client.post("/api/docs", files={"file": ("x.pdf", b"", "application/pdf")}).status_code == 422
    assert client.get("/api/docs/..%2f..%2fetc").status_code in (404, 422)


def plan(c, d, prompt, **k):
    return c.post(f"/api/docs/{d['id']}/ai/plan", json={"prompt": prompt, **k}).json()


@pytest.mark.parametrize("prompt", ["এই PDF-এর সব Heading Bold করো", "Make all headings bold"])
def test_ai_headings(client, prompt):
    d = up(client, (main.Path(__file__).parent / "fixtures" / "chrome_mixed.pdf").read_bytes())
    p = plan(client, d, prompt)
    assert p["kind"] == "ops" and any("Artificial" in i["title"] for i in p["items"]) and not any("Machine learning is" in i["title"] for i in p["items"])


def test_ai_preview_then_apply(client):
    d = up(client, embedded_pdf())
    p = plan(client, d, "সব পেজের ফন্ট সাইজ ১২ করো")
    u = f"/api/docs/{d['id']}"
    pv = client.post(u + "/ai/preview", json={"items": p["items"]}).json()
    assert pv["changed"] == [0, 1] and pv["pages"][0]["before"] != pv["pages"][0]["after"]
    assert client.get(u).json()["rev"] == 1  # preview changed nothing
    r = client.post(u + "/ai/apply", json={"items": p["items"], "label": p["title"]}).json()
    assert r["doc"]["cursor"] == 1
    assert {l["size"] for l in client.get(u + "/pages/1").json()["lines"]} == {12}


def test_ai_other_local_intents(client):
    d = up(client, scanned_pdf())
    assert plan(client, d, "এই Scanned PDF-কে Searchable PDF বানাও")["items"][0]["ops"][0]["op"] == "ocr.run"
    d = up(client, (main.Path(__file__).parent / "fixtures" / "chrome_mixed.pdf").read_bytes())
    lay = plan(client, d, "এই PDF-এর Layout Analysis করো")
    assert lay["view"] == "layout" and lay["data"][0]["tables"] == 1
    t = plan(client, d, "টেবিল খুঁজে বের করো")["data"][0]
    assert t["cells"][1] == ["Rahim", "87", "Dhaka"]
    assert plan(client, d, '"Dhaka" এর বদলে "Khulna" দাও')["items"][0]["ops"][0]["replace"] == "Khulna"
    assert plan(client, d, "translate to French")["kind"] == "none"


def test_llm_needs_consent_and_is_validated(client, monkeypatch):
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(q)
            b = json.loads(q["messages"][1]["content"])["blocks"][0]
            a = {"answer": "ok", "edits": [{"page": b["page"], "id": b["id"], "text": "Translated title"}, {"page": 77, "id": "b9", "text": "bogus"}]}
            out = json.dumps({"choices": [{"message": {"content": "```json\n" + json.dumps(a) + "\n```"}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import dataclasses

    cfg = dataclasses.replace(main.settings, ai_url=f"http://127.0.0.1:{srv.server_port}/v1", ai_model="m")
    monkeypatch.setattr(main, "settings", cfg)
    monkeypatch.setattr(ai, "settings", cfg)
    d = up(client, embedded_pdf())
    assert plan(client, d, "translate to French")["kind"] == "consent" and not seen
    p = plan(client, d, "translate to French", consent=True)
    assert len(seen) == 1 and len(p["items"]) == 1
    client.post(f"/api/docs/{d['id']}/ai/apply", json={"items": p["items"]})
    assert "Translated title" in [l["text"] for l in client.get(f"/api/docs/{d['id']}/pages/0").json()["lines"]]
    srv.shutdown()
