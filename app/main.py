"""SEMAR Studio: web app for generating short videos from a topic."""
from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config, security
from app.factory.routes import router as factory_router
from app.services import llm, material, subtitle, voice
from app.tasks import TaskManager, VideoParams

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="SEMAR Studio", version="1.1.0")
tasks = TaskManager()
app.include_router(factory_router)

# Order matters: CORS must wrap auth so 401 responses still carry CORS headers.
app.add_middleware(security.AuthMiddleware)
if security.ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=security.ALLOWED_ORIGINS,
        allow_methods=["*"],
        allow_headers=["authorization", "content-type"],
        max_age=600,
    )

MAX_UPLOAD = 500 * 1024 * 1024
TASK_ID = re.compile(r"^[0-9a-f]{32}$")


def _safe_name(name: str) -> str:
    stem = re.sub(r"[^\w.-]+", "_", Path(name or "file").name).strip("._") or "file"
    return stem[:80]


async def _save_upload(upload: UploadFile, folder: Path, allowed: set[str]) -> str:
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(400, f"Unsupported file type: {ext or 'none'}")
    name = f"{uuid.uuid4().hex[:8]}_{_safe_name(Path(upload.filename).stem)}{ext}"
    target = folder / name
    size = 0
    with target.open("wb") as fh:
        while chunk := await upload.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                fh.close()
                target.unlink(missing_ok=True)
                raise HTTPException(413, "File is larger than 500 MB.")
            fh.write(chunk)
    return name


# ---------------- health & settings ----------------
@app.get("/api/health")
def health():
    return {"auth": security.auth_enabled(), "ffmpeg": bool(config.ffmpeg_bin("ffmpeg"))}


@app.get("/api/config")
def get_config():
    return config.public_view(config.load())


@app.post("/api/config")
def set_config(body: dict):
    return config.public_view(config.save(body))


# ---------------- script & keywords ----------------
class ScriptRequest(BaseModel):
    subject: str = Field(..., min_length=1, max_length=500)
    language: str = ""
    paragraphs: int = Field(1, ge=1, le=5)


class TermsRequest(BaseModel):
    subject: str = Field("", max_length=500)
    script: str = Field("", max_length=20000)
    amount: int = Field(5, ge=1, le=10)


@app.post("/api/script")
async def make_script(req: ScriptRequest):
    try:
        script = await run_in_threadpool(llm.generate_script, req.subject, req.language, req.paragraphs)
    except llm.LLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"script": script}


@app.post("/api/terms")
async def make_terms(req: TermsRequest):
    try:
        terms = await run_in_threadpool(llm.generate_terms, req.subject, req.script, req.amount)
    except llm.LLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"terms": terms}


# ---------------- voices, music, fonts, materials ----------------
@app.get("/api/voices")
async def voices():
    try:
        return await run_in_threadpool(voice.list_voices)
    except Exception as exc:
        raise HTTPException(502, f"Could not load the voice list: {exc}") from exc


class PreviewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)
    voice: str
    rate: float = Field(1.0, ge=0.5, le=2.0)


@app.post("/api/voices/preview")
async def preview_voice(req: PreviewRequest):
    out = config.STORAGE / "preview.mp3"
    try:
        await run_in_threadpool(voice.synthesize, req.text, req.voice, req.rate, 1.0, out)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return FileResponse(out, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/bgm")
def list_bgm():
    return sorted(f.name for f in config.BGM_DIR.iterdir() if f.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg"))


@app.post("/api/bgm")
async def upload_bgm(file: UploadFile = File(...)):
    return {"name": await _save_upload(file, config.BGM_DIR, {".mp3", ".m4a", ".wav", ".ogg"})}


@app.get("/api/fonts")
def fonts():
    return subtitle.list_fonts()


@app.post("/api/fonts")
async def upload_font(file: UploadFile = File(...)):
    return {"name": await _save_upload(file, config.FONTS_DIR, {".ttf", ".otf"})}


@app.get("/api/materials")
def list_materials():
    files = sorted(config.UPLOADS_DIR.iterdir(), key=lambda f: f.stat().st_mtime, reverse=True)
    return [
        {"name": f.name, "type": "image" if material.is_image(f) else "video", "url": security.sign(f"/uploads/{f.name}")}
        for f in files
        if f.suffix.lower() in material.VIDEO_EXT | material.IMAGE_EXT
    ]


@app.post("/api/materials")
async def upload_materials(files: list[UploadFile] = File(...)):
    allowed = material.VIDEO_EXT | material.IMAGE_EXT
    return [{"name": await _save_upload(f, config.UPLOADS_DIR, allowed)} for f in files]


@app.delete("/api/materials/{name}")
def delete_material(name: str):
    path = config.UPLOADS_DIR / _safe_name(name)
    if path.name != name or not path.exists():
        raise HTTPException(404, "Not found")
    path.unlink()
    return {"ok": True}


# ---------------- tasks ----------------
@app.post("/api/tasks")
def create_task(params: VideoParams):
    if not params.subject.strip() and not params.script.strip():
        raise HTTPException(400, "Give a video subject or write a script.")
    return {"id": tasks.submit(params)}


def _with_links(task: dict) -> dict:
    """Copy of a task whose media paths carry signed, expiring links."""
    out = dict(task)
    out["outputs"] = [{k: security.sign(v) for k, v in o.items()} for o in task.get("outputs", [])]
    for key in ("srt", "audio"):
        if out.get(key):
            out[key] = security.sign(out[key])
    return out


@app.get("/api/tasks")
def list_tasks():
    return [_with_links(t) for t in tasks.list()]


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str):
    task = tasks.get(task_id) if TASK_ID.match(task_id) else None
    if not task:
        raise HTTPException(404, "Task not found")
    return _with_links(task)


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    if not TASK_ID.match(task_id) or not tasks.delete(task_id):
        raise HTTPException(400, "Task not found or still running")
    return {"ok": True}


app.mount("/files", StaticFiles(directory=config.TASKS_DIR), name="files")
app.mount("/uploads", StaticFiles(directory=config.UPLOADS_DIR), name="uploads")
app.mount("/factory", StaticFiles(directory=config.FACTORY_DIR), name="factory")
app.mount("/", StaticFiles(directory=config.WEB_DIR, html=True), name="web")
