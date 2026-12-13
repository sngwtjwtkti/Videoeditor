"""Fast draft previews: draft -> show -> full render, and the full render dropped when a newer
edit arrives. The job tests fake the renderer (no video work); one real render test runs only
where FFmpeg and librosa are installed."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from engine.edl import new_edl
from server import jobs
from server.store import LocalStore


@pytest.fixture
def st(tmp_path):
    return LocalStore(tmp_path)


def _project(st):
    p = st.create_project("Draft test")
    return p["id"]


def _fake_renderer(st, pid, calls, during_hd=None):
    """Stands in for render_version: writes tiny files where the real one would and records calls."""

    def fake(project_dir, edl, name, logo_path=None, progress=None, overlay_paths=None, draft=False):
        out = Path(project_dir) / "renders"
        out.mkdir(parents=True, exist_ok=True)
        stem = f"{name}_draft" if draft else name
        (out / f"{stem}.mp4").write_bytes(b"mp4")
        (out / f"{stem}.jpg").write_bytes(b"jpg")
        calls.append(("draft" if draft else "hd", name, edl["export"]["quality"]))
        if not draft and during_hd:
            during_hd()
            for _ in range(3):  # the renderer reports progress as it goes
                progress("render", 0.5)
        return {"path": str(out / f"{stem}.mp4"), "poster": str(out / f"{stem}.jpg"), "srt": None, "vtt": None,
                "duration": 12.5}
    return fake


def test_draft_then_full_render(st, monkeypatch):
    pid = _project(st)
    v = st.add_version(pid, new_edl(), "first", "system")
    calls, seen = [], []
    real_update = st.update_version

    def spy(p, vid, **fields):
        if "status" in fields:
            seen.append(fields["status"])
        return real_update(p, vid, **fields)
    monkeypatch.setattr(st, "update_version", spy)
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls))
    jobs.run_render(st, pid, v["id"], drafts=True)
    assert [c[0] for c in calls] == ["draft", "hd"]
    assert seen == ["rendering", "draft", "done"]
    got = st.get_version(pid, v["id"])
    assert got["draft_video_path"] == "engine/renders/v1_draft.mp4"
    assert got["video_path"] == "engine/renders/v1.mp4"


def test_drafts_off_renders_once(st, monkeypatch):
    pid = _project(st)
    v = st.add_version(pid, new_edl(), "first", "system")
    calls = []
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls))
    monkeypatch.setenv("CUTROOM_DRAFTS", "0")
    jobs.run_render(st, pid, v["id"])
    assert [c[0] for c in calls] == ["hd"]
    assert st.get_version(pid, v["id"])["status"] == "done"


def test_draft_quality_edl_needs_no_second_render(st, monkeypatch):
    pid = _project(st)
    e = new_edl()
    e["export"]["quality"] = "draft"
    v = st.add_version(pid, e, "draft only", "chat")
    calls = []
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls))
    jobs.run_render(st, pid, v["id"], drafts=True)
    assert [c[0] for c in calls] == ["hd"] and st.get_version(pid, v["id"])["status"] == "done"


def test_newer_edit_drops_the_full_render(st, monkeypatch):
    pid = _project(st)
    v1 = st.add_version(pid, new_edl(), "first", "system")
    calls = []
    clock = [1000.0]
    monkeypatch.setattr(jobs.time, "time", lambda: clock.__setitem__(0, clock[0] + 2.0) or clock[0])

    def newer_edit():
        st.add_version(pid, new_edl(speed=1.2), "faster", "chat")
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls, during_hd=newer_edit))
    jobs.run_render(st, pid, v1["id"], drafts=True)
    got = st.get_version(pid, v1["id"])
    assert got["status"] == "superseded"
    assert got["draft_video_path"] and not got["video_path"]  # the draft stays as this version's preview


def test_already_replaced_version_is_skipped(st, monkeypatch):
    pid = _project(st)
    v1 = st.add_version(pid, new_edl(), "first", "system")
    st.add_version(pid, new_edl(speed=1.2), "faster", "chat")
    calls = []
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls))
    jobs.run_render(st, pid, v1["id"], drafts=True)
    assert calls == [] and st.get_version(pid, v1["id"])["status"] == "superseded"


def test_variations_never_replace_each_other(st, monkeypatch):
    pid = _project(st)
    base = st.add_version(pid, new_edl(), "first", "system")
    vs = [st.add_version(pid, new_edl(), f"take {i}", "variation") for i in range(3)]
    calls = []
    monkeypatch.setattr(jobs, "render_version", _fake_renderer(st, pid, calls))
    for v in vs:
        jobs.run_render(st, pid, v["id"], drafts=True)
        assert st.get_version(pid, v["id"])["status"] == "done"
    # variations made from a version don't replace it either
    assert not jobs.is_superseded(st, pid, st.get_version(pid, base["id"]))
    st.add_version(pid, new_edl(), "a chat edit", "chat")
    assert jobs.is_superseded(st, pid, st.get_version(pid, base["id"]))


def test_recent_versions_is_light(st):
    pid = _project(st)
    for i in range(3):
        st.add_version(pid, new_edl(), f"v{i}", "chat")
    rv = st.recent_versions(pid)
    assert [r["number"] for r in rv] == [3, 2, 1] and set(rv[0]) == {"id", "number", "created_by", "status"}


def test_api_exposes_the_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("CUTROOM_DATA_DIR", str(tmp_path))
    import importlib

    import engine.config
    importlib.reload(engine.config)
    import server.store
    importlib.reload(server.store)
    import server.app
    importlib.reload(server.app)
    s = server.app.store
    pid = s.create_project("x")["id"]
    v = s.add_version(pid, new_edl(), "first", "system")
    s.update_version(pid, v["id"], status="draft", draft_video_path="engine/renders/v1_draft.mp4",
                     draft_poster_path="engine/renders/v1_draft.jpg")
    out = server.app._version_out(pid, s.get_version(pid, v["id"]))
    assert out["draft_video_url"] == f"/files/{pid}/engine/renders/v1_draft.mp4"
    assert out["video_url"] is None  # the full render isn't there yet


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_real_draft_render(tmp_path):
    pytest.importorskip("librosa")
    from engine.analyze import group_sentences, mark_fillers
    from engine.media import probe, run
    from engine.pipeline import PROXY_NAME, render_version

    d = tmp_path / "proj"
    d.mkdir()
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=4",
         "-f", "lavfi", "-i", "sine=f=220:d=4:sample_rate=48000", "-c:v", "libx264", "-preset", "ultrafast",
         "-g", "15", "-c:a", "aac", "-shortest", str(d / "master.mp4")])
    words = [{"id": i, "text": w, "start": 0.2 + i * 0.4, "end": 0.5 + i * 0.4, "prob": 0.9}
             for i, w in enumerate("Most people think editing is hard.".split())]
    mark_fillers(words)
    hop = 0.02
    a = {"duration": 4.0, "width": 1080, "height": 1920, "words": words, "sentences": group_sentences(words),
         "loudness": {"hop": hop, "db": [-18.0] * int(4 / hop)}, "faces": [],
         "color": {"black": 5, "median": 90, "white": 230}, "clips": [{"index": 0, "start": 0, "end": 4, "kind": "video"}]}
    (d / "analysis.json").write_text(json.dumps(a))
    e = new_edl()
    e["music"]["enabled"] = False
    res = render_version(d, e, "v1", draft=True)
    assert (d / PROXY_NAME).exists()  # the 720p working copy is made on the fly for older projects
    assert probe(d / PROXY_NAME)["width"] == 720
    info = probe(res["path"])
    assert res["path"].endswith("v1_draft.mp4") and (info["width"], info["height"]) == (540, 960)
    assert info["has_audio"]
