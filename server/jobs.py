"""Background work. The job functions are plain functions; *where* they run is swappable:

- LocalWorker: an in-process thread (dev, tests, a single server).
- ModalWorker: each job is spawned as its own Modal container (production), so a render
  never blocks the web server and nothing is lost if the web container scales down.
"""
from __future__ import annotations

import copy
import os
import queue
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

from engine.edl import new_edl
from engine.pipeline import prepare, render_version

FIRST_SUMMARY = ("First edit: silences and filler words cut, punch-in zooms, word-by-word captions, "
                 "music under the voice, framed vertical for TikTok/Reels/Shorts.")

# On Modal the project files live on a shared Volume: writers commit, readers reload.
HOOKS: dict[str, Callable[[], None] | None] = {"commit": None, "reload": None}


def files_written() -> None:
    if HOOKS["commit"]:
        HOOKS["commit"]()


def refresh_files() -> None:
    if HOOKS["reload"]:
        try:
            HOOKS["reload"]()
        except Exception:  # a reload can fail while files are open; the next one will catch up
            traceback.print_exc()


def engine_dir(store, pid: str) -> Path:
    return store.project_dir(pid) / "engine"


def run_prepare(store, pid: str) -> str | None:
    """Ingest + analyse the clips, then create the first version. Returns its id."""
    st = store
    refresh_files()
    st.update_project(pid, status="processing", progress=0.02, error=None)
    last = [0.0]

    def prog(stage, p):
        frac = {"ingest": 0.05 + 0.25 * p, "analyze": 0.4, "ready": 1.0}.get(stage, 0.5)
        if time.time() - last[0] > 1.5 or stage == "ready":
            last[0] = time.time()
            st.update_project(pid, progress=round(frac, 3))
    try:
        clips = [st.local_asset(pid, a) for a in st.assets(pid, "clip")]
        if not clips:
            raise ValueError("No video clips uploaded")
        analysis = prepare(engine_dir(st, pid), clips, prog)
        files_written()
        st.update_project(pid, status="ready", progress=1.0, duration=analysis["duration"])
    except Exception as ex:
        st.update_project(pid, status="error", error=str(ex)[:500])
        raise
    first = new_edl()
    try:
        brand = st.kv_get("brand_kits", "default")
        if brand and brand["data"].get("apply_to_new"):
            from engine import exports as _ex
            from engine.edl import normalize as _norm

            first = _norm(_ex.apply_style(first, _ex.brand_to_style(brand["data"])))
    except Exception:
        traceback.print_exc()
    # the real editor: Claude watches the transcript and makes the first cut + style decisions
    from engine.pipeline import load_analysis

    from brain import first_edit
    directed = None
    try:
        directed = first_edit(first, load_analysis(engine_dir(st, pid)))
    except Exception:
        traceback.print_exc()
    if directed and directed.get("edl"):
        cost = (directed.get("usage") or {}).get("cost_usd")
        v = st.add_version(pid, directed["edl"], directed["summary"] or FIRST_SUMMARY, "system")
        st.add_message(pid, "assistant", directed["reply"] + " Tell me what to change.", v["id"],
                       f"claude (${cost:.4f})" if cost is not None else "claude")
        return v["id"]
    v = st.add_version(pid, first, FIRST_SUMMARY, "system")
    note = f" (Claude couldn't make this edit: {directed['error']})" if directed and directed.get("error") else ""
    st.add_message(pid, "assistant", "Here's your first edit: I cut the pauses and filler words, added punch-in "
                   "zooms, word-by-word captions and music under your voice, and framed it vertical. "
                   "Tell me what to change." + note, v["id"], "system")
    return v["id"]


class Superseded(Exception):
    """A newer edit arrived while this version was rendering: its full render isn't needed."""


def drafts_enabled() -> bool:
    return os.environ.get("CUTROOM_DRAFTS", "1").strip().lower() not in ("0", "false", "no", "off")


def is_superseded(store, pid: str, v: dict) -> bool:
    """True when the person has already moved past this version, so rendering it in full is wasted.
    Variations ("give me 3 versions", shorts) are siblings the person picks between: they never
    replace each other, and a variation batch made from this version doesn't replace it either."""
    if v.get("created_by") == "variation":
        return False
    return any(x["number"] > v["number"] and x.get("created_by") != "variation"
               for x in store.recent_versions(pid))


def run_render(store, pid: str, vid: str, drafts: bool | None = None) -> None:
    """Draft first (a rough preview in seconds), then the full-quality render. If a newer edit
    arrives meanwhile, the full render is dropped and the draft stays as this version's preview."""
    st = store
    refresh_files()
    v = st.get_version(pid, vid)
    drafts = drafts_enabled() if drafts is None else drafts
    if drafts and is_superseded(st, pid, v):  # it was replaced before its turn even came
        st.update_version(pid, vid, status="superseded", progress=0.0)
        return
    st.update_version(pid, vid, status="rendering", progress=0.01, error=None)
    edl = copy.deepcopy(v["edl"])
    logo = next(iter(st.assets(pid, "logo")), None)
    logo_path = st.local_asset(pid, logo) if logo else None
    if logo_path and edl.get("logo", {}).get("enabled"):
        edl["logo"]["asset"] = logo["id"]
    music = next(iter(st.assets(pid, "music")), None)
    if music and edl.get("music", {}).get("track") == "custom":
        edl["music"]["asset_path"] = str(st.local_asset(pid, music))
    overlay_paths = {a["id"]: str(st.local_asset(pid, a)) for a in st.assets(pid, "image")}
    name = f"v{v['number']}"
    wants_hd = (edl.get("export") or {}).get("quality", "high") != "draft"
    try:
        if drafts and wants_hd:
            d0 = time.time()
            dres = render_version(engine_dir(st, pid), edl, name, logo_path, None, overlay_paths, draft=True)
            files_written()
            st.publish_render(pid, vid, {"draft_video_path": Path(dres["path"]), "draft_poster_path": Path(dres["poster"])})
            st.update_version(pid, vid, status="draft", progress=0.05, duration=dres["duration"])
            print(f"[cutroom] {pid} {name}: draft in {time.time() - d0:.1f}s", flush=True)
            if is_superseded(st, pid, v):
                raise Superseded()
        last = [0.0, time.time()]

        def prog(stage, p):
            now = time.time()
            if now - last[0] > 1.5:
                last[0] = now
                st.update_version(pid, vid, progress=round(0.05 + 0.9 * p, 3))
            if drafts and now - last[1] > 3.0:  # a newer edit? stop here, the draft already shows this one
                last[1] = now
                if is_superseded(st, pid, v):
                    raise Superseded()
        h0 = time.time()
        res = render_version(engine_dir(st, pid), edl, name, logo_path, prog, overlay_paths)
        files_written()
        st.publish_render(pid, vid, {"video_path": Path(res["path"]), "poster_path": Path(res["poster"]),
                                     "srt_path": Path(res["srt"]) if res.get("srt") else None,
                                     "vtt_path": Path(res["vtt"]) if res.get("vtt") else None})
        st.update_version(pid, vid, status="done", progress=1.0, duration=res["duration"])
        print(f"[cutroom] {pid} {name}: full render in {time.time() - h0:.1f}s", flush=True)
    except Superseded:
        st.update_version(pid, vid, status="superseded")
        print(f"[cutroom] {pid} {name}: full render dropped, a newer edit arrived", flush=True)
        return
    except Exception as ex:
        st.update_version(pid, vid, status="error", error=str(ex)[:500])
        fire_webhook(st, pid, {"event": "render.failed", "project_id": pid, "version_id": vid, "error": str(ex)[:300]})
        raise
    fire_webhook(st, pid, {"event": "render.done", "project_id": pid, "version_id": vid, "number": v["number"],
                           "duration": res["duration"], "video_path": f"/files/{pid}/engine/renders/v{v['number']}.mp4"})


def fire_webhook(store, pid: str, payload: dict) -> None:
    """POST to the project's webhook URL, if it has one. Never breaks the job."""
    try:
        url = (store.get_project(pid) or {}).get("webhook_url")
        if url and url.startswith(("https://", "http://")):
            import httpx

            httpx.post(url, json=payload, timeout=10.0)
    except Exception:
        traceback.print_exc()


def run_export(store, pid: str, vid: str, kind: str, platform: str | None = None, title: str = "") -> dict:
    """Extra outputs for a finished version: another platform, GIF, MP3, thumbnail, OTIO timeline."""
    from engine import exports
    from engine.pipeline import load_analysis
    from engine.planner import build_plan

    st = store
    refresh_files()
    v = st.get_version(pid, vid)
    key = f"{kind}:{platform}" if platform else kind
    st.set_export(pid, vid, key, {"status": "working"})
    d = engine_dir(st, pid)
    renders = d / "renders"
    main_mp4 = renders / f"v{v['number']}.mp4"
    try:
        if kind == "platform":
            e = exports.platform_edl(v["edl"], platform)
            logo = next(iter(st.assets(pid, "logo")), None)
            overlay_paths = {a["id"]: str(st.local_asset(pid, a)) for a in st.assets(pid, "image")}
            res = render_version(d, e, f"v{v['number']}_{platform}", st.local_asset(pid, logo) if logo else None,
                                 None, overlay_paths)
            out = Path(res["path"])
        elif kind == "gif":
            out = exports.export_gif(main_mp4, renders / f"v{v['number']}.gif")
        elif kind == "audio":
            out = exports.export_audio(main_mp4, renders / f"v{v['number']}.mp3")
        elif kind == "thumbnail":
            analysis = load_analysis(d)
            plan = build_plan(v["edl"], analysis)
            if not title:
                title = exports.metadata(plan, analysis, v["edl"]["format"]["platform"])["title"]
                words = title.replace("…", "").split()
                if len(words) > 6:  # thumbnails need a punchy few words, not a sentence
                    title = " ".join(words[:6]).rstrip(",.;:") + "…"
            times = exports.thumbnail_times(plan, analysis)
            landscape = platform == "youtube" if platform else None
            out = exports.export_thumbnail(d / "master.mp4", renders / f"v{v['number']}_thumb.jpg", title, landscape,
                                           times, exports.face_centers(times, analysis))
        elif kind == "otio":
            plan = build_plan(v["edl"], load_analysis(d))
            out = exports.export_otio(plan, "master.mp4", renders / f"v{v['number']}.otio")
        else:
            raise ValueError(f"unknown export {kind}")
        files_written()
        done = {"status": "done", "path": str(out.relative_to(st.project_dir(pid)))}
        st.set_export(pid, vid, key, done)
        return done
    except Exception as e2:
        st.set_export(pid, vid, key, {"status": "error", "error": str(e2)[:300]})
        raise


class LocalWorker:
    """One background thread; renders run in order."""

    def __init__(self, store):
        self.store = store
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def submit(self, kind: str, *args) -> None:
        self.q.put((kind, args))

    def _run(self):
        while True:
            kind, args = self.q.get()
            try:
                if kind == "prepare":
                    vid = run_prepare(self.store, *args)
                    if vid:
                        run_render(self.store, args[0], vid)
                elif kind == "export":
                    run_export(self.store, *args)
                else:
                    run_render(self.store, *args)
            except Exception:  # never let one bad job kill the worker
                traceback.print_exc()
            finally:
                self.q.task_done()


class ModalWorker:
    """Spawns each job as its own Modal function call (wired up in modal_app.py)."""

    def __init__(self, spawners: dict[str, Callable]):
        self.spawners = spawners

    def submit(self, kind: str, *args) -> None:
        files_written()  # uploads must be visible to the job's container
        self.spawners[kind](*args)


SPAWNERS: dict[str, Callable] | None = None  # set by modal_app.py before the server starts


def make_worker(store):
    return ModalWorker(SPAWNERS) if SPAWNERS else LocalWorker(store)
