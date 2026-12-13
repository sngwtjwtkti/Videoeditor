"""Background work. The job functions are plain functions; *where* they run is swappable:

- LocalWorker: an in-process thread (dev, tests, a single server).
- ModalWorker: each job is spawned as its own Modal container (production), so a render
  never blocks the web server and nothing is lost if the web container scales down.
"""
from __future__ import annotations

import copy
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
    v = st.add_version(pid, new_edl(), FIRST_SUMMARY, "system")
    st.add_message(pid, "assistant", "Here's your first edit: I cut the pauses and filler words, added punch-in "
                   "zooms, word-by-word captions and music under your voice, and framed it vertical. "
                   "Tell me what to change.", v["id"], "system")
    return v["id"]


def run_render(store, pid: str, vid: str) -> None:
    st = store
    refresh_files()
    v = st.get_version(pid, vid)
    st.update_version(pid, vid, status="rendering", progress=0.01, error=None)
    edl = copy.deepcopy(v["edl"])
    logo = next(iter(st.assets(pid, "logo")), None)
    logo_path = st.local_asset(pid, logo) if logo else None
    if logo_path and edl.get("logo", {}).get("enabled"):
        edl["logo"]["asset"] = logo["id"]
    music = next(iter(st.assets(pid, "music")), None)
    if music and edl.get("music", {}).get("track") == "custom":
        edl["music"]["asset_path"] = str(st.local_asset(pid, music))
    last = [0.0]

    def prog(stage, p):
        if time.time() - last[0] > 1.5:
            last[0] = time.time()
            st.update_version(pid, vid, progress=round(0.05 + 0.9 * p, 3))
    try:
        res = render_version(engine_dir(st, pid), edl, f"v{v['number']}", logo_path, prog)
        files_written()
        st.publish_render(pid, vid, {"video_path": Path(res["path"]), "poster_path": Path(res["poster"]),
                                     "srt_path": Path(res["srt"]) if res.get("srt") else None,
                                     "vtt_path": Path(res["vtt"]) if res.get("vtt") else None})
        st.update_version(pid, vid, status="done", progress=1.0, duration=res["duration"])
    except Exception as ex:
        st.update_version(pid, vid, status="error", error=str(ex)[:500])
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
