"""Cutroom API + the web app (server/static: index.html, app.css, app.js).

Run:  uvicorn server.app:app --port 8000   then open http://localhost:8000
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import hmac
import json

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
    if ACCESS_KEY and not (path == "/" or path.startswith("/static") or path == "/api/health" or path.startswith("/s/")):
        auth = request.headers.get("authorization") or ""
        given = (request.headers.get("x-cutroom-key") or request.cookies.get("cutroom_key")
                 or (auth[7:] if auth.lower().startswith("bearer ") else "") or "")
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
    # quick preview: shown while the full render runs (status "draft"), and kept when a newer edit
    # made the full render unnecessary (status "superseded")
    for k in ("draft_video_path", "draft_poster_path"):
        out[k.replace("_path", "_url")] = store.file_url(pid, v.get(k))
    out["label"] = v.get("label")
    out["share_url"] = f"/s/{v['share_token']}" if v.get("share_token") else None
    out["exports"] = {k: dict(x, url=store.file_url(pid, x.get("path")) if x.get("path") else None)
                      for k, x in (v.get("exports") or {}).items()}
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
    at: float | None = None   # where the user's player is (output seconds): "cut this", "zoom here"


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
    special = _special_command(pid, msg, current)
    if special is not None:
        return special
    res = brain_chat(msg, current["edl"] if current else {}, _analysis(pid), history, force_local=body.brain == "local",
                     at=body.at)
    version = None
    if res["changed"]:
        version = store.add_version(pid, res["edl"], res["summary"], "chat")
        worker.submit("render", pid, version["id"])
    cost = (res.get("usage") or {}).get("cost_usd")
    store.add_message(pid, "assistant", res["reply"], version["id"] if version else None,
                      f"{res['brain']} (${cost:.4f})" if cost is not None else res["brain"])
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
    if kind not in ("logo", "music", "image"):
        raise HTTPException(400, "kind must be logo, music or image")
    a = store.add_asset(pid, kind, await _save_upload(file), file.filename or kind)
    return {"id": a["id"], "kind": kind, "filename": a["filename"]}


@app.get("/api/projects/{pid}/versions/{vid}")
def get_version(pid: str, vid: str):
    try:
        return _version_out(pid, store.get_version(pid, vid))
    except KeyError:
        raise HTTPException(404, "Version not found")


# ------------------------------------------------------------------ V2: special chat commands
def _current(pid: str) -> dict | None:
    proj = store.get_project(pid)
    vs = store.versions(pid)
    return next((v for v in vs if v["id"] == proj.get("current_version_id")), vs[-1] if vs else None)


def _new_versions(pid: str, edls: list[tuple[str, dict]], created_by: str) -> list[dict]:
    out = []
    for label, e in edls:
        v = store.add_version(pid, normalize(e), label, created_by)
        try:
            v = store.update_version(pid, v["id"], label=label)
        except Exception:
            pass
        worker.submit("render", pid, v["id"])
        out.append(_version_out(pid, v))
    return out


def _special_command(pid: str, msg: str, current: dict | None):
    import re as _re

    from engine import exports as ex

    m = msg.lower().strip()
    base = normalize(current["edl"] if current else {})

    def reply(text: str, versions: list | None = None):
        store.add_message(pid, "user", msg)
        vid = versions[-1]["id"] if versions else None
        store.add_message(pid, "assistant", text, vid, "system")
        return {"reply": text, "summary": "", "brain": "system", "usage": None, "errors": [],
                "version": versions[-1] if versions else None, "versions": versions or []}

    if _re.search(r"\b(3|three|few|some) (versions|variations|options|takes)\b", m):
        vs = _new_versions(pid, ex.variations(base), "variation")
        return reply("Making 3 versions side by side: " + ", ".join(v["label"] or "" for v in vs) + ".", vs)
    mh = _re.search(r"\b(\d+|one|two|three|four|five)?\s*(shorts|clips|highlights)\b", m)
    if mh and _re.search(r"\b(make|cut|turn|give|create|get)\b", m):
        nmap = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        n = int(nmap.get(mh.group(1), mh.group(1) or 3)) if (mh.group(1) or "").strip() else 3
        mt = _re.search(r"(\d+)\s*(?:seconds?|secs?|s)\b", m)
        target = float(mt.group(1)) if mt else 30.0
        a = _analysis(pid)
        wins = ex.highlights(build_plan(base, a), a, min(n, 6), target)
        if not wins:
            return reply("I couldn't find enough speech to cut shorts from.")
        edls = []
        for i, (s0, s1) in enumerate(wins, 1):
            e = json.loads(json.dumps(base))
            e["cuts"]["trim_start"], e["cuts"]["trim_end"] = round(s0, 2), round(s1, 2)
            e["cuts"]["target_duration"] = target
            e["cuts"]["drop_sentences"] = []
            edls.append((f"Short {i} ({int(s0 // 60)}:{int(s0 % 60):02d})", e))
        vs = _new_versions(pid, edls, "variation")
        return reply(f"Cutting {len(vs)} shorts from the best moments.", vs)
    ms = _re.search(r"\bsave (?:this|the|my)? ?(?:style|look) as [\"']?(.+?)[\"']?$", msg, _re.I)
    if ms:
        store.kv_put("styles", ms.group(1).strip(), ex.style_of(base))
        return reply(f"Saved this look as the style \"{ms.group(1).strip()}\". Say \"use style {ms.group(1).strip()}\" on any video.")
    mu = _re.search(r"\b(?:use|apply) (?:the |my )?style [\"']?(.+?)[\"']?$", msg, _re.I)
    if mu:
        row = store.kv_get("styles", mu.group(1).strip())
        if not row:
            names = ", ".join(r["name"] for r in store.kv_all("styles")) or "none yet"
            return reply(f"I don't have a style called \"{mu.group(1).strip()}\". Saved styles: {names}.")
        vs = _new_versions(pid, [(f"Style: {row['name']}", ex.apply_style(base, row["data"]))], "style")
        return reply(f"Applied your style \"{row['name']}\".", vs)
    if _re.search(r"\b(use|apply) (my |the )?brand( kit)?\b", m):
        row = store.kv_get("brand_kits", "default")
        if not row:
            return reply("You don't have a brand kit yet. Set one up under Brand kit.")
        vs = _new_versions(pid, [("Brand kit", ex.apply_style(base, ex.brand_to_style(row["data"])))], "style")
        return reply("Applied your brand kit.", vs)
    return None


# ------------------------------------------------------------------ V2: exports, metadata, sharing
class ExportIn(BaseModel):
    kind: str                     # platform | gif | audio | thumbnail | otio
    platform: str | None = None
    title: str | None = None


@app.post("/api/projects/{pid}/versions/{vid}/export")
def export_version(pid: str, vid: str, body: ExportIn):
    _project_or_404(pid)
    v = store.get_version(pid, vid)
    if v.get("status") != "done":
        raise HTTPException(409, "Render this version first")
    if body.kind not in ("platform", "gif", "audio", "thumbnail", "otio"):
        raise HTTPException(400, "Unknown export")
    if body.kind == "platform" and body.platform not in PLATFORMS:
        raise HTTPException(400, f"platform must be one of {list(PLATFORMS)}")
    key = f"{body.kind}:{body.platform}" if body.kind == "platform" else body.kind
    store.set_export(pid, vid, key, {"status": "queued"})
    worker.submit("export", pid, vid, body.kind, body.platform, body.title or "")
    return {"queued": key}


@app.get("/api/projects/{pid}/versions/{vid}/metadata")
def version_metadata(pid: str, vid: str):
    from engine import exports as ex

    _project_or_404(pid)
    v = store.get_version(pid, vid)
    a = _analysis(pid)
    return ex.metadata(build_plan(normalize(v["edl"]), a), a, v["edl"]["format"]["platform"])


@app.post("/api/projects/{pid}/versions/{vid}/share")
def share_version(pid: str, vid: str):
    import secrets as _secrets

    _project_or_404(pid)
    v = store.get_version(pid, vid)
    if v.get("status") != "done":
        raise HTTPException(409, "Render this version first")
    token = v.get("share_token") or _secrets.token_urlsafe(10)
    store.update_version(pid, vid, share_token=token)
    return {"share_url": f"/s/{token}"}


@app.get("/s/{token}")
def share_page(token: str):
    from fastapi.responses import HTMLResponse

    hit = store.find_version_by_share(token)
    if not hit:
        raise HTTPException(404, "Link not found")
    pid, v = hit
    title = _project_or_404(pid)["title"]
    import html as _html
    t = _html.escape(title)
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t}</title><meta property="og:title" content="{t}"><meta property="og:type" content="video.other">
<meta property="og:image" content="/s/{token}/poster.jpg"><meta property="og:video" content="/s/{token}/video.mp4">
<style>body{{margin:0;background:#0b0b0c;color:#eee;font-family:system-ui;display:flex;flex-direction:column;align-items:center;min-height:100vh;justify-content:center}}
video{{max-height:82vh;max-width:96vw;border-radius:14px;background:#000}}a{{color:#ffe600;margin-top:14px}}small{{color:#888;margin-top:8px}}</style></head>
<body><video src="/s/{token}/video.mp4" poster="/s/{token}/poster.jpg" controls playsinline></video>
<a href="/s/{token}/video.mp4" download>Download</a><small>Made with Cutroom</small></body></html>""")


@app.get("/s/{token}/{name}")
def share_file(token: str, name: str):
    hit = store.find_version_by_share(token)
    if not hit or name not in ("video.mp4", "poster.jpg"):
        raise HTTPException(404, "Not found")
    pid, v = hit
    rel = v.get("video_path") if name == "video.mp4" else v.get("poster_path")
    p = (store.project_dir(pid) / (rel or "")).resolve()
    if not rel or not p.is_file():
        jobs.refresh_files()
    if not rel or not p.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(p)


# ------------------------------------------------------------------ V2: import from a link, webhooks
class UrlIn(BaseModel):
    url: str
    title: str | None = None


MAX_IMPORT = 2 * 1024 ** 3


def _download(url: str) -> Path:
    import httpx

    if not url.startswith(("https://", "http://")):
        raise HTTPException(400, "Use an http(s) link to a video or image file")
    name = Path(url.split("?")[0]).name or "clip.mp4"
    tmp = Path(tempfile.mkdtemp()) / name
    size = 0
    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as r:
        if r.status_code != 200:
            raise HTTPException(400, f"Couldn't download that link (HTTP {r.status_code})")
        ctype = r.headers.get("content-type", "")
        if not (ctype.startswith(("video/", "image/", "application/octet-stream", "binary/"))):
            raise HTTPException(400, "That link isn't a video or image file (for YouTube/TikTok pages, download the file first)")
        if "." not in name:
            ext = {"video/mp4": ".mp4", "video/quicktime": ".mov", "image/jpeg": ".jpg", "image/png": ".png"}.get(
                ctype.split(";")[0], ".mp4")
            tmp = tmp.with_name(name + ext)
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1024 * 1024):
                size += len(chunk)
                if size > MAX_IMPORT:
                    raise HTTPException(413, "File is larger than 2 GB")
                f.write(chunk)
    return tmp


@app.post("/api/projects/from_url")
def create_from_url(body: UrlIn):
    tmp = _download(body.url)
    proj = store.create_project(body.title or tmp.stem)
    store.add_asset(proj["id"], "clip", tmp, tmp.name)
    store.update_project(proj["id"], status="processing")
    worker.submit("prepare", proj["id"])
    return store.get_project(proj["id"])


class WebhookIn(BaseModel):
    url: str | None


@app.put("/api/projects/{pid}/webhook")
def set_webhook(pid: str, body: WebhookIn):
    _project_or_404(pid)
    if body.url and not body.url.startswith(("https://", "http://")):
        raise HTTPException(400, "Webhook must be an http(s) URL")
    return store.update_project(pid, webhook_url=body.url)


# ------------------------------------------------------------------ V2: brand kit + styles
@app.get("/api/brand")
def get_brand():
    row = store.kv_get("brand_kits", "default")
    return row["data"] if row else {}


@app.put("/api/brand")
def put_brand(body: dict):
    allowed = {"caption_style", "highlight_color", "text_color", "music_track", "look", "cta_text", "use_logo",
               "logo_position", "progress_color", "apply_to_new"}
    data = {k: v for k, v in body.items() if k in allowed}
    return store.kv_put("brand_kits", "default", data)["data"]


@app.get("/api/styles")
def list_styles():
    return [{"name": r["name"]} for r in store.kv_all("styles")]


# ------------------------------------------------------------------ V2: MCP (any AI agent can edit video)
MCP_TOOLS = [
    {"name": "list_projects", "description": "List the user's Cutroom video projects.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "create_project_from_url",
     "description": "Start a new video project from a direct link to a video/image file. Cutroom auto-edits it "
                    "(cuts pauses and filler words, captions, zooms, music, vertical framing).",
     "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}, "title": {"type": "string"}},
                     "required": ["url"]}},
    {"name": "get_project", "description": "Status, versions and video links of a project.",
     "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"}}, "required": ["project_id"]}},
    {"name": "edit_video",
     "description": "Edit a video in plain language, e.g. 'make it 30 seconds, karaoke captions, chill music'. "
                    "Creates a new version that renders in the background.",
     "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"},
                                                      "instruction": {"type": "string"}},
                     "required": ["project_id", "instruction"]}},
    {"name": "export_video",
     "description": "Make an extra output of the latest version: kind = platform (with platform tiktok|reels|shorts|"
                    "youtube|square|portrait), gif, audio, thumbnail or otio.",
     "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"}, "kind": {"type": "string"},
                                                      "platform": {"type": "string"}},
                     "required": ["project_id", "kind"]}},
    {"name": "get_transcript", "description": "What is said in the video, and what the current edit keeps or cuts.",
     "inputSchema": {"type": "object", "properties": {"project_id": {"type": "string"}}, "required": ["project_id"]}},
]


def _abs(request: Request, url: str | None) -> str | None:
    if not url:
        return None
    return url if url.startswith("http") else str(request.base_url).rstrip("/") + url


def _mcp_call(request: Request, name: str, args: dict) -> dict:
    if name == "list_projects":
        return {"projects": [{k: p.get(k) for k in ("id", "title", "status", "duration")} for p in store.list_projects()]}
    if name == "create_project_from_url":
        p = create_from_url(UrlIn(url=args["url"], title=args.get("title")))
        return {"project_id": p["id"], "status": p["status"], "note": "Processing; call get_project in ~1 minute."}
    if name == "get_project":
        d = get_project(args["project_id"])
        return {"project": {k: d["project"].get(k) for k in ("id", "title", "status", "progress", "error", "duration")},
                "versions": [{"id": v["id"], "number": v["number"], "status": v["status"], "summary": v["summary"],
                              "duration": v["duration"], "video_url": _abs(request, v["video_url"]),
                              "share_url": _abs(request, v.get("share_url")),
                              "exports": {k: _abs(request, x.get("url")) for k, x in (v.get("exports") or {}).items()}}
                             for v in d["versions"]]}
    if name == "edit_video":
        r = chat(args["project_id"], ChatIn(message=args["instruction"]))
        return {"reply": r["reply"], "summary": r.get("summary"),
                "version": {"id": r["version"]["id"], "number": r["version"]["number"]} if r.get("version") else None}
    if name == "export_video":
        v = _current(args["project_id"])
        if not v:
            raise HTTPException(409, "No version yet")
        return export_version(args["project_id"], v["id"], ExportIn(kind=args["kind"], platform=args.get("platform")))
    if name == "get_transcript":
        t = transcript(args["project_id"])
        return {"duration": t["plan"]["duration"], "sentences": [
            {"text": " ".join(w["text"] for w in s["words"]), "kept": not s["dropped"]} for s in t["sentences"]]}
    raise HTTPException(404, f"Unknown tool {name}")


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    """Model Context Protocol over Streamable HTTP (JSON responses). Auth: Authorization: Bearer <access key>."""
    from starlette.concurrency import run_in_threadpool

    msg = await request.json()
    batch = msg if isinstance(msg, list) else [msg]
    out = []
    for m in batch:
        mid, method, params = m.get("id"), m.get("method"), m.get("params") or {}
        if mid is None:  # notifications need no answer
            continue
        try:
            if method == "initialize":
                res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                       "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "cutroom", "version": app.version},
                       "instructions": "Cutroom edits videos from plain-language instructions. Create a project from a "
                                       "video URL, wait for status=ready, then call edit_video and get_project for links."}
            elif method == "ping":
                res = {}
            elif method == "tools/list":
                res = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                data = await run_in_threadpool(_mcp_call, request, params.get("name"), params.get("arguments") or {})
                res = {"content": [{"type": "text", "text": json.dumps(data, indent=1)}], "structuredContent": data,
                       "isError": False}
            else:
                out.append({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}})
                continue
            out.append({"jsonrpc": "2.0", "id": mid, "result": res})
        except HTTPException as he:
            out.append({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": str(he.detail)}],
                                                                "isError": True}})
        except Exception as e:
            out.append({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"Error: {e}"}],
                                                                "isError": True}})
    if not out:
        return JSONResponse(None, status_code=202)
    return JSONResponse(out if isinstance(msg, list) else out[0])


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
