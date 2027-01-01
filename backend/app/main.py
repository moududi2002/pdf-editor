from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import ai, reads, store
from .config import settings
from .pdf.fontlib import import_user_font
from .pdf.objects import EditError
from .pdf.ocr import languages
from .worker import workers

log = logging.getLogger("pdf-editor")
locks: dict[str, asyncio.Lock] = {}
LONG = {"ocr.run", "text.replace", "redact.apply", "batch", "page.merge", "watermark.add", "headerfooter.add", "bates.add"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    async def sweep():
        while True:
            store.cleanup(settings.data_dir, settings.ttl_hours)
            for f in (settings.data_dir / "_shares").glob("*.json"):
                if json.loads(f.read_text())["expires"] < time.time():
                    f.with_suffix(".pdf").unlink(missing_ok=True)
                    f.unlink(missing_ok=True)
            for k in [k for k, l in locks.items() if not l.locked() and not (settings.data_dir / k).exists()]:
                locks.pop(k, None)
            await asyncio.sleep(900)

    task = asyncio.create_task(sweep())
    yield
    task.cancel()
    workers.reset()


app = FastAPI(title="PDF Editor API", version="1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors, allow_methods=["*"], allow_headers=["*"], expose_headers=["Content-Disposition", "Accept-Ranges", "Content-Range", "Content-Length"])


@app.middleware("http")
async def headers(req: Request, call_next):
    res = await call_next(req)
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; sandbox" if not req.url.path.startswith("/docs") else "default-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net data:"
    res.headers.setdefault("Cache-Control", "no-store")
    return res


@app.exception_handler(EditError)
async def edit_error(_: Request, e: EditError):
    return JSONResponse({"detail": str(e)}, 422)


@app.exception_handler(Exception)
async def crash(req: Request, e: Exception):
    log.exception("unhandled error on %s", req.url.path)
    return JSONResponse({"detail": "The operation failed and the document was left unchanged."}, 500)


def root(did: str) -> Path:
    r = settings.data_dir / did
    if not re.fullmatch(r"[0-9a-f]{32}", did) or not (r / "state.json").exists():
        raise EditError("This document session has expired. Please upload the file again.")
    return r


def lock(did: str) -> asyncio.Lock:
    return locks.setdefault(did, asyncio.Lock())


def clean_name(n: str | None, default: str = "document.pdf") -> str:
    n = re.sub(r"[\x00-\x1f\x7f/\\<>:\"|?*]", "_", (n or "").split("/")[-1].split("\\")[-1]).strip(". ")[:180]
    return n or default


def disposition(name: str, kind: str = "attachment") -> dict:
    return {"Content-Disposition": f"{kind}; filename=\"{name.encode('ascii', 'replace').decode().replace('?', '_')}\"; filename*=UTF-8''{quote(name)}"}


async def receive(up: UploadFile, dest: Path, limit_mb: int) -> int:
    n = 0
    with open(dest, "wb") as f:
        while chunk := await up.read(1 << 20):
            n += len(chunk)
            if n > limit_mb << 20:
                f.close()
                dest.unlink()
                raise EditError(f"The file is larger than {limit_mb} MB")
            f.write(chunk)
    if not n:
        dest.unlink()
        raise EditError("The file is empty")
    return n


# ---- sessions --------------------------------------------------------------
@app.get("/api/health")
async def health():
    return {"ok": True, "ocr": await asyncio.to_thread(languages), "ai": {"enabled": settings.ai_enabled, "model": settings.ai_model or None, "host": re.sub(r"^https?://|/.*$", "", settings.ai_url) or None}, "max_upload_mb": settings.max_upload_mb}


@app.post("/api/docs")
async def upload(file: UploadFile = File(...)):
    if sum(1 for _ in settings.data_dir.iterdir()) >= settings.max_docs:
        raise EditError("The server is full right now; please try later")
    did, r = store.create(settings.data_dir, clean_name(file.filename))
    try:
        await receive(file, r / "original.pdf", settings.max_upload_mb)
        return await workers.run(store.prepare, str(r), settings.max_pages)
    except BaseException:
        shutil.rmtree(r, ignore_errors=True)
        raise


class Unlock(BaseModel):
    password: str = Field(max_length=256)


@app.post("/api/docs/{did}/unlock")
async def unlock(did: str, b: Unlock):
    r = root(did)
    async with lock(did):
        st = store.load(r)
        if st.get("ready") and not st["locked"]:
            return await workers.run(store.get_summary, str(r))
        out = await workers.run(store.prepare, str(r), settings.max_pages, b.password)
    if out.get("needs_password"):
        raise EditError("That password is not correct")
    return out


@app.get("/api/docs/{did}")
async def get_doc(did: str):
    return await workers.run(store.get_summary, str(root(did)))


class Rename(BaseModel):
    name: str


@app.patch("/api/docs/{did}")
async def rename(did: str, b: Rename):
    r = root(did)
    async with lock(did):
        st = store.load(r)
        st["name"] = clean_name(b.name)
        store.save(r, st)
    return {"name": st["name"]}


@app.delete("/api/docs/{did}")
async def delete_doc(did: str):
    shutil.rmtree(root(did), ignore_errors=True)
    return {"ok": True}


@app.get("/api/docs/{did}/file")
async def file(did: str, rev: int = 0):
    """Current bytes for the viewer. Supports HTTP range requests."""
    r = root(did)
    if rev and store.load(r)["rev"] != rev:
        return JSONResponse({"detail": "stale revision"}, 409)
    return FileResponse(r / "working.pdf", media_type="application/pdf", headers=disposition("view.pdf", "inline"))


@app.get("/api/docs/{did}/original")
async def original(did: str):
    r = root(did)
    return FileResponse(r / "original.pdf", media_type="application/pdf", headers=disposition(store.load(r)["name"]))


# ---- editing ---------------------------------------------------------------
class OpBody(BaseModel):
    op: str
    params: dict[str, Any] = {}
    rev: int | None = None


@app.post("/api/docs/{did}/ops")
async def run_op(did: str, b: OpBody):
    r = root(did)
    async with lock(did):
        return await workers.run(store.run_op, str(r), b.op, b.params, b.rev, timeout=settings.long_timeout if b.op in LONG else None)


@app.post("/api/docs/{did}/preview")
async def preview(did: str, b: OpBody):
    return await workers.run(reads.preview, str(root(did)), b.op, b.params, timeout=settings.long_timeout)


@app.post("/api/docs/{did}/undo")
async def undo(did: str):
    async with lock(did):
        return await workers.run(store.undo_redo, str(root(did)), False)


@app.post("/api/docs/{did}/redo")
async def redo(did: str):
    async with lock(did):
        return await workers.run(store.undo_redo, str(root(did)), True)


@app.post("/api/docs/{did}/assets")
async def add_asset(did: str, file: UploadFile = File(...)):
    r = root(did)
    aid = secrets.token_hex(16)
    n = await receive(file, r / "assets" / aid, settings.max_upload_mb)
    return {"id": aid, "name": clean_name(file.filename, "file"), "size": n}


@app.post("/api/docs/{did}/fonts")
async def add_font(did: str, file: UploadFile = File(...)):
    r = root(did)
    tmp = r / "assets" / secrets.token_hex(16)
    await receive(file, tmp, 30)
    try:
        info = await workers.run(import_user_font, tmp.read_bytes(), r / "fonts")
    except EditError:
        raise
    except Exception as e:
        raise EditError(str(e) if isinstance(e, ValueError) else "This is not a usable font file (TTF/OTF)") from e
    finally:
        tmp.unlink(missing_ok=True)
    return {"family": info.family, "bold": info.bold, "italic": info.italic}


# ---- reading ---------------------------------------------------------------
@app.get("/api/docs/{did}/pages/{page}")
async def page(did: str, page: int):
    return await workers.run(reads.page_model, str(root(did)), page)


@app.get("/api/docs/{did}/pages/{page}/thumb")
async def thumb(did: str, page: int, w: int = Query(160, ge=40, le=600), v: int = 0):
    data = await workers.run(reads.thumbnail, str(root(did)), page, w)
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/docs/{did}/images/{xref}")
async def image(did: str, xref: int):
    data, ext = await workers.run(reads.image_data, str(root(did)), xref)
    return Response(data, media_type=f"image/{'jpeg' if ext in ('jpg', 'jpeg') else 'png'}")


@app.get("/api/docs/{did}/info")
async def info(did: str):
    return await workers.run(reads.doc_info, str(root(did)))


@app.get("/api/docs/{did}/attachments")
async def attachment(did: str, name: str):
    data = await workers.run(reads.attachment, str(root(did)), name)
    return Response(data, media_type="application/octet-stream", headers=disposition(clean_name(name, "file")))


@app.get("/api/docs/{did}/search")
async def search(did: str, q: str = Query(min_length=1, max_length=300), case: bool = False, whole: bool = False):
    return await workers.run(reads.search, str(root(did)), q, case, whole, timeout=settings.long_timeout)


class Region(BaseModel):
    page: int
    rect: list[float] = Field(min_length=4, max_length=4)
    lang: str = "ben+eng"


@app.post("/api/docs/{did}/region")
async def region(did: str, b: Region):
    return await workers.run(reads.region_detect, str(root(did)), b.page, b.rect, b.lang)


@app.get("/api/docs/{did}/validate")
async def validate(did: str):
    return await workers.run(reads.validate, str(root(did)), timeout=settings.long_timeout)


@app.get("/api/docs/{did}/signatures")
async def signatures(did: str):
    return await workers.run(reads.signatures, str(root(did)))


# ---- export ----------------------------------------------------------------
class Export(BaseModel):
    mode: str = Field("standard", pattern="^(standard|incremental|compressed)$")
    user_password: str = Field("", max_length=127)
    owner_password: str = Field("", max_length=127)
    permissions: list[str] | None = None
    quality: str = Field("medium", pattern="^(low|medium|high)$")


def export_slot(r: Path, ext: str = "pdf") -> tuple[str, Path]:
    for f in (r / "exports").iterdir():
        if time.time() - f.stat().st_mtime > 3600:
            f.unlink(missing_ok=True)
    k = secrets.token_hex(16)
    return k, r / "exports" / f"{k}.{ext}"


def stem(r: Path) -> str:
    return re.sub(r"\.pdf$", "", store.load(r)["name"], flags=re.I)


@app.post("/api/docs/{did}/export")
async def export(did: str, b: Export):
    r = root(did)
    k, out = export_slot(r)
    async with lock(did):
        res = await workers.run(reads.export, str(r), str(out), b.mode, b.user_password, b.owner_password, b.permissions, b.quality, timeout=settings.long_timeout)
    return {**res, "url": f"/api/docs/{did}/exports/{k}.pdf?name={quote(stem(r) + '-edited.pdf')}"}


class Extract(BaseModel):
    groups: list[list[int]] = Field(min_length=1, max_length=2000)


@app.post("/api/docs/{did}/extract")
async def extract(did: str, b: Extract):
    r = root(did)
    ext = "pdf" if len(b.groups) == 1 else "zip"
    k, out = export_slot(r, ext)
    names = [f"{stem(r)}-{i + 1:03d}.pdf" for i in range(len(b.groups))]
    res = await workers.run(reads.extract_pages, str(r), str(out), b.groups, names, timeout=settings.long_timeout)
    return {**res, "url": f"/api/docs/{did}/exports/{k}.{ext}?name={quote(stem(r) + ('-pages.pdf' if ext == 'pdf' else '-split.zip'))}"}


@app.post("/api/docs/{did}/sign")
async def sign(did: str, cert: UploadFile = File(...), password: str = Form(""), reason: str = Form(""), location: str = Form(""), page: int = Form(0), rect: str = Form("")):
    r = root(did)
    p12 = await cert.read(1 << 20)
    box = [float(v) for v in rect.split(",")] if re.fullmatch(r"(-?[\d.]+,){3}-?[\d.]+", rect) else None
    k, out = export_slot(r)
    async with lock(did):
        res = await workers.run(reads.sign, str(r), str(out), p12, password, reason[:200], location[:200], page, box)
    return {**res, "url": f"/api/docs/{did}/exports/{k}.pdf?name={quote(stem(r) + '-signed.pdf')}"}


@app.get("/api/docs/{did}/exports/{name}")
async def get_export(did: str, name: str, name_q: str = Query("", alias="name")):
    f = root(did) / "exports" / name
    if not re.fullmatch(r"[0-9a-f]{32}\.(pdf|zip)", name) or not f.exists():
        raise EditError("This download has expired; please export again")
    return FileResponse(f, media_type="application/pdf" if name.endswith("pdf") else "application/zip", headers=disposition(clean_name(name_q)))


class Share(BaseModel):
    hours: int = Field(24, ge=1, le=168)


@app.post("/api/docs/{did}/share")
async def share(did: str, b: Share):
    """A read-only snapshot behind an unguessable, expiring link."""
    r = root(did)
    d = settings.data_dir / "_shares"
    d.mkdir(exist_ok=True)
    tok = secrets.token_urlsafe(24)
    async with lock(did):
        await workers.run(reads.export, str(r), str(d / f"{tok}.pdf"), timeout=settings.long_timeout)
    exp = time.time() + b.hours * 3600
    (d / f"{tok}.json").write_text(json.dumps({"name": store.load(r)["name"], "expires": exp}))
    return {"path": f"/api/share/{tok}", "expires": exp}


@app.get("/api/share/{tok}")
async def get_share(tok: str):
    f = settings.data_dir / "_shares" / f"{tok}.json"
    if not re.fullmatch(r"[\w-]{32}", tok) or not f.exists():
        raise EditError("This link does not exist or has expired")
    m = json.loads(f.read_text())
    if m["expires"] < time.time():
        raise EditError("This link has expired")
    return FileResponse(f.with_suffix(".pdf"), media_type="application/pdf", headers=disposition(m["name"]))


# ---- assistant -------------------------------------------------------------
class Ask(BaseModel):
    prompt: str = Field(min_length=2, max_length=4000)
    page: int = 0
    lang: str = "bn"
    consent: bool = False
    selection: list[dict] | None = None


@app.post("/api/docs/{did}/ai/plan")
async def ai_plan(did: str, b: Ask):
    r = str(root(did))
    plan = None if b.selection else await workers.run(ai.local_plan, r, b.prompt, b.page, b.lang, timeout=settings.long_timeout)
    if plan is None:
        if not settings.ai_enabled:
            return {"kind": "none", "reason": "no-model"}
        if not b.consent:
            return {"kind": "consent", "host": re.sub(r"^https?://|/.*$", "", settings.ai_url), "model": settings.ai_model}
        t = b.prompt.lower().translate(ai.BN)
        n = len((await workers.run(store.get_summary, r))["pages"])
        blocks = b.selection or await workers.run(ai.collect_text, r, ai.parse_pages(t, n), b.page, timeout=settings.long_timeout)
        if not blocks:
            raise EditError("There is no readable text on these pages. Run OCR first.")
        plan = await ai.llm_plan(b.prompt, blocks)
    plan["id"] = hashlib.sha1(json.dumps(plan, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return plan


class Apply(BaseModel):
    items: list[dict] = Field(min_length=1)
    label: str = "AI"
    rev: int | None = None


@app.post("/api/docs/{did}/ai/preview")
async def ai_preview(did: str, b: Apply):
    return await workers.run(reads.preview, str(root(did)), "batch", ai.to_batch(b.items, b.label), timeout=settings.long_timeout)


@app.post("/api/docs/{did}/ai/apply")
async def ai_apply(did: str, b: Apply):
    r = root(did)
    async with lock(did):
        return await workers.run(store.run_op, str(r), "batch", ai.to_batch(b.items, b.label), b.rev, timeout=settings.long_timeout)
