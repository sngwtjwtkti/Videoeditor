"""Background work queue. Renders are CPU-heavy, so one worker runs them in order.
(V1: an in-process thread. Later: Trigger.dev/Inngest feeding Modal workers, same job functions.)"""
from __future__ import annotations

import copy
import queue
import threading
import time
import traceback
from pathlib import Path

from engine.edl import new_edl
from engine.pipeline import prepare, render_version

FIRST_SUMMARY = ("First edit: silences and filler words cut, punch-in zooms, word-by-word captions, "
                 "music under the voice, framed vertical for TikTok/Reels/Shorts.")


class Worker:
    def __init__(self, store):
        self.store = store
        self.q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, kind: str, *args) -> None:
        self.q.put((kind, args))

    def pending(self) -> int:
        return self.q.qsize()

    def _run(self):
        while True:
            kind, args = self.q.get()
            try:
                getattr(self, f"_{kind}")(*args)
            except Exception:  # never let one bad job kill the worker
                traceback.print_exc()
            finally:
                self.q.task_done()

    # ------------------------------------------------------------ jobs
    def engine_dir(self, pid: str) -> Path:
        return self.store.project_dir(pid) / "engine"

    def _prepare(self, pid: str):
        st = self.store
        st.update_project(pid, status="processing", progress=0.02, error=None)
        last = [0.0]

        def prog(stage, p):
            frac = {"ingest": 0.05 + 0.25 * p, "analyze": 0.4, "ready": 1.0}.get(stage, 0.5)
            if time.time() - last[0] > 1.0 or stage == "ready":
                last[0] = time.time()
                st.update_project(pid, progress=round(frac, 3))
        try:
            clips = [st.local_asset(pid, a) for a in st.assets(pid, "clip")]
            if not clips:
                raise ValueError("No video clips uploaded")
            analysis = prepare(self.engine_dir(pid), clips, prog)
            st.update_project(pid, status="ready", progress=1.0, duration=analysis["duration"])
        except Exception as ex:
            st.update_project(pid, status="error", error=str(ex)[:500])
            raise
        v = st.add_version(pid, new_edl(), FIRST_SUMMARY, "system")
        st.add_message(pid, "assistant", "Here's your first edit: I cut the pauses and filler words, added punch-in "
                       "zooms, word-by-word captions and music under your voice, and framed it vertical. "
                       "Tell me what to change.", v["id"], "system")
        self._render(pid, v["id"])

    def _render(self, pid: str, vid: str):
        st = self.store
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
            if time.time() - last[0] > 1.0:
                last[0] = time.time()
                st.update_version(pid, vid, progress=round(0.05 + 0.9 * p, 3))
        try:
            res = render_version(self.engine_dir(pid), edl, f"v{v['number']}", logo_path, prog)
            st.publish_render(pid, vid, {"video_path": Path(res["path"]), "poster_path": Path(res["poster"]),
                                         "srt_path": Path(res["srt"]) if res.get("srt") else None,
                                         "vtt_path": Path(res["vtt"]) if res.get("vtt") else None})
            st.update_version(pid, vid, status="done", progress=1.0, duration=res["duration"])
        except Exception as ex:
            st.update_version(pid, vid, status="error", error=str(ex)[:500])
            raise
