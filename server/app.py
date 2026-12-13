"""Cutroom API + the tiny UI.

Run:  uvicorn server.app:app --port 8000   then open http://localhost:8000
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import hmac

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from brain import chat as brain_chat
from brain import check_claude, which_brain
from brain.ops import apply_ops, explain
from engine.config import CAPTION_STYLES, PLATFORMS
from engine.edl import normalize
from engine.music import list_tracks
from engine.pipeline import load_analysis
from engine.planner import build_plan

from . import jobs
from .store import make_store

def _load_dotenv(path: Path) -> None:
    """Read KEY=value lines from .env (no extra dependency). Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if v.strip():
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")
app = FastAPI(title="Cutroom", version="0.2.0")
store = make_store()
worker = jobs.make_worker(store)


def _access_key() -> str | None:
    """Who may use this server. Env var wins; in production the key lives in Supabase
    (table app_config, key 'access_key'), so nobody has to paste it anywhere."""
    if os.environ.get("CUTROOM_ACCESS_KEY"):
        return os.environ["CUTROOM_ACCESS_KEY"]
    if store.kind == "supabase":
        try:
            rows = store._get("app_config", key="eq.access_key")
            return rows[0]["value"] if rows else None
        except Exception:
            return None
    return None


ACCESS_KEY = _access_key()

@app.middleware("http")
async def require_key(request: Request, call_next):
    path = request.url.path
    if ACCESS_KEY and not (path == "/" or path.startswith("/static") or path == "/api/health"):
        given = request.headers.get("x-cutroom-key") or request.cookies.get("cutroom_key") or ""
        if not hmac.compare_digest(given.encode(), ACCESS_KEY.encode()):
            return JSONResponse({"detail": "locked"}, status_code=401)
    return await call_next(request)


@app.get("/api/health")
def health():
    return {"ok": True, "store": store.kind, "worker": type(worker).__name__, "locked": bool(ACCESS_KEY)}
STATIC = Path(__file__).parent / "static"


def _engine_dir(pid: str) -> Path:
    return store.project_dir(pid) / "engine"


def _project_or_404(pid: str) -> dict:
    try:
        return store.get_project(pid)
    except KeyError:
        raise HTTPException(404, "Project not found")


def _analysis(pid: str) -> dict:
    try:
        return load_analysis(_engine_dir(pid))
    except FileNotFoundError:
        jobs.refresh_files()  # written by a job container moments ago?
    try:
        return load_analysis(_engine_dir(pid))
    except FileNotFoundError:
        raise HTTPException(409, "This video is still being processed")


def _version_out(pid: str, v: dict) -> dict:
    out = {k: v.get(k) for k in ("id", "number", "summary", "created_by", "status", "progress", "error",
                                 "duration", "created_at", "edl")}
    for k in ("video_path", "poster_path", "srt_path", "vtt_path"):
        out[k.replace("_path", "_url")] = store.file_url(pid, v.get(k)) if v.get("status") == "done" else None
    return out


async def _save_upload(f: UploadFile) -> Path:
    tmp = Path(tempfile.mkdtemp()) / Path(f.filename or "upload").name
    with tmp.open("wb") as out:
        shutil.copyfileobj(f.file, out, length=1024 * 1024)
    return tmp


# ------------------------------------------------------------------ meta
@app.get("/api/meta")
def meta():
    return {"brain": which_brain(), "store": store.kind, "platforms": PLATFORMS,
            "caption_styles": list(CAPTION_STYLES), "music": list_tracks() + [{"id": "custom", "label": "My upload"}]}


# ------------------------------------------------------------------ projects
@app.post("/api/projects")
async def create_project(files: list[UploadFile] = File(...), title: str = Form("")):
    if not files:
        raise HTTPException(400, "Add at least one clip")
    proj = store.create_project(title or Path(files[0].filename or "video").stem)
    for f in files:
        store.add_asset(proj["id"], "clip", await _save_upload(f), f.filename or "clip.mp4")
    store.update_project(proj["id"], status="processing")
    worker.submit("prepare", proj["id"])
    return store.get_project(proj["id"])


@app.post("/api/projects/{pid}/retry")
def retry_project(pid: str):
    """Reprocess the uploaded clips after a failure (no re-upload needed)."""
    proj = _project_or_404(pid)
    if proj["status"] not in ("error", "uploading"):
        raise HTTPException(409, f"Project is {proj['status']}")
    store.update_project(pid, status="processing", progress=0, error=None)
    worker.submit("prepare", pid)
    return store.get_project(pid)


@app.get("/api/projects")
def list_projects():
    return store.list_projects()


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    proj = _project_or_404(pid)
    return {"project": proj, "versions": [_version_out(pid, v) for v in store.versions(pid)],
            "messages": store.messages(pid),
            "assets": [{k: a[k] for k in ("id", "kind", "filename", "position")} for a in store.assets(pid)]}


@app.get("/api/projects/{pid}/transcript")
def transcript(pid: str, version_id: str | None = None):
    _project_or_404(pid)
    a = _analysis(pid)
    vs = store.versions(pid)
    v = next((x for x in vs if x["id"] == version_id), vs[-1] if vs else None)
    plan = build_plan(normalize(v["edl"] if v else {}), a)
    kept = {w["id"]: w for w in plan.words}
    return {"duration": a["duration"], "plan": plan.to_dict(),
            "sentences": [{"id": s["id"], "dropped": s["id"] in plan.dropped_sentences,
                           "words": [{"id": i, "text": a["words"][i]["text"], "filler": a["words"][i].get("filler"),
                                      "kept": i in kept, "out_start": kept[i]["out_start"] if i in kept else None}
                                     for i in s["word_ids"]]} for s in a["sentences"]]}


# ------------------------------------------------------------------ editing
class ChatIn(BaseModel):
    message: str
    brain: str | None = None  # "local" forces the free brain (no API cost)


@app.get("/api/brain/check")
def brain_check():
    """Validates the Claude key and model without spending anything (token counting is free)."""
    return check_claude()


@app.post("/api/projects/{pid}/chat")
def chat(pid: str, body: ChatIn):
    proj = _project_or_404(pid)
    if proj["status"] != "ready":
        raise HTTPException(409, "This video is still being processed")
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "Type what you want")
    vs = store.versions(pid)
    current = next((v for v in vs if v["id"] == proj.get("current_version_id")), vs[-1] if vs else None)
    if msg.lower() in ("undo", "go back", "undo that", "previous version"):
        # step back from the version the current one came from (so undo, undo keeps going back)
        num = current["number"] if current else 1
        if current and current.get("created_by") == "restore":
            digits = "".join(ch for ch in (current.get("summary") or "") if ch.isdigit())
            num = int(digits) if digits else num
        target = next((v for v in vs if v["number"] == num - 1), None)
        if target is None:
            reply = "There's nothing before this version."
            store.add_message(pid, "user", msg)
            store.add_message(pid, "assistant", reply)
            return {"reply": reply, "version": None}
        return restore_version(pid, target["id"], user_message=msg)
    history = [{"role": m["role"], "content": m["content"]} for m in store.messages(pid)]
    store.add_message(pid, "user", msg)
    res = brain_chat(msg, current["edl"] if current else {}, _analysis(pid), history, force_local=body.brain == "local")
    version = None
    if res["changed"]:
        version = store.add_version(pid, res["edl"], res["summary"], "chat")
        worker.submit("render", pid, version["id"])
    store.add_message(pid, "assistant", res["reply"], version["id"] if version else None, res["brain"])
    return {"reply": res["reply"], "summary": res["summary"], "brain": res["brain"], "usage": res["usage"],
            "errors": res["errors"], "version": _version_out(pid, version) if version else None}


class EdlIn(BaseModel):
    edl: dict | None = None
    ops: list[dict] | None = None
    note: str | None = None


@app.post("/api/projects/{pid}/versions")
def new_version(pid: str, body: EdlIn):
    """Manual/API edits: send a whole EDL, or ops to apply to the current one."""
    proj = _project_or_404(pid)
    a = _analysis(pid)
    vs = store.versions(pid)
    cur = next((v for v in vs if v["id"] == proj.get("current_version_id")), vs[-1] if vs else None)
    base = normalize(cur["edl"] if cur else {})
    if body.edl is not None:
        new, errors = normalize(body.edl), []
    else:
        plan = build_plan(base, a)
        new, errors = apply_ops(base, body.ops or [], a, plan)
    summary = body.note or explain(base, new, build_plan(base, a), build_plan(new, a))
    v = store.add_version(pid, new, summary, "manual" if body.edl is not None else "api")
    worker.submit("render", pid, v["id"])
    return {"version": _version_out(pid, v), "errors": errors}


@app.post("/api/projects/{pid}/versions/{vid}/restore")
def restore_version(pid: str, vid: str, user_message: str | None = None):
    _project_or_404(pid)
    try:
        old = store.get_version(pid, vid)
    except KeyError:
        raise HTTPException(404, "Version not found")
    v = store.add_version(pid, old["edl"], f"Restored version {old['number']}", "restore")
    if old.get("status") == "done" and old.get("video_path"):
        v = store.update_version(pid, v["id"], status="done", progress=1.0, duration=old["duration"],
                                 **{k: old.get(k) for k in ("video_path", "poster_path", "srt_path", "vtt_path")})
    else:
        worker.submit("render", pid, v["id"])
    reply = f"Back to version {old['number']}."
    if user_message:
        store.add_message(pid, "user", user_message)
    store.add_message(pid, "assistant", reply, v["id"], "system")
    return {"reply": reply, "version": _version_out(pid, v)}


@app.post("/api/projects/{pid}/assets/{kind}")
async def upload_asset(pid: str, kind: str, file: UploadFile = File(...)):
    _project_or_404(pid)
    if kind not in ("logo", "music"):
        raise HTTPException(400, "kind must be logo or music")
    a = store.add_asset(pid, kind, await _save_upload(file), file.filename or kind)
    return {"id": a["id"], "kind": kind, "filename": a["filename"]}


@app.get("/api/projects/{pid}/versions/{vid}")
def get_version(pid: str, vid: str):
    try:
        return _version_out(pid, store.get_version(pid, vid))
    except KeyError:
        raise HTTPException(404, "Version not found")


# ------------------------------------------------------------------ files + UI
@app.get("/files/{pid}/{path:path}")
def files(pid: str, path: str):
    base = store.project_dir(pid).resolve()
    p = (base / path).resolve()
    if base not in p.parents:
        raise HTTPException(404, "File not found")
    if not p.is_file():
        jobs.refresh_files()  # a job container may have just written it
    if not p.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(p)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
