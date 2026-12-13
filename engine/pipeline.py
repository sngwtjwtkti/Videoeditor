"""One-call entry points: prepare a project from clips, then render any EDL."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .analyze import analyze, clip_quality
from .edl import normalize
from .media import concat_clips, ingest_clip, kind_of, make_proxy
from .planner import build_plan
from .render import Progress, render


def prepare(project_dir: str | Path, clips: list[str | Path], progress: Progress | None = None) -> dict:
    """Ingest clips (any format) -> one master source -> analysis.json."""
    d = Path(project_dir)
    (d / "work").mkdir(parents=True, exist_ok=True)
    work, kinds = [], []
    for i, c in enumerate(clips):
        kinds.append(kind_of(c))
        if progress:
            progress("ingest", i / max(1, len(clips)))
        dst = d / "work" / f"clip{i:02d}.mp4"
        ingest_clip(c, dst)
        work.append(dst)
    master = d / "master.mp4"
    spans = concat_clips(work, master)
    ensure_proxy(d)
    if progress:
        progress("analyze", 0.5)
    a = analyze(master)
    for sp, k in zip(spans, kinds):
        sp["kind"] = k
    clip_quality(a, spans)
    a["clips"] = spans
    (d / "analysis.json").write_text(json.dumps(a))
    if progress:
        progress("ready", 1.0)
    return a


def load_analysis(project_dir: str | Path) -> dict:
    return json.loads((Path(project_dir) / "analysis.json").read_text())


def plan_for(project_dir: str | Path, edl: dict) -> dict:
    return build_plan(normalize(edl), load_analysis(project_dir)).to_dict()


PROXY_NAME = "master_720.mp4"


def ensure_proxy(project_dir: str | Path) -> Path:
    """The 720p working copy used for drafts. Made at upload; made on the fly for older projects."""
    d = Path(project_dir)
    proxy = d / PROXY_NAME
    if not proxy.exists():
        make_proxy(d / "master.mp4", proxy)
    return proxy


def render_version(project_dir: str | Path, edl: dict, name: str, logo_path: str | Path | None = None,
                   progress: Progress | None = None, overlay_paths: dict | None = None,
                   draft: bool = False) -> dict:
    """Render one EDL. draft=True: a fast rough preview (half size, from the 720p copy, the slow
    extras skipped) written as `{name}_draft.mp4`; the full render keeps the plain name."""
    d = Path(project_dir)
    edl = normalize(edl)
    analysis = load_analysis(d)
    plan = build_plan(edl, analysis)
    out_dir = d / "renders"
    out_dir.mkdir(exist_ok=True)
    source = d / "master.mp4"
    if draft:
        edl = copy.deepcopy(edl)
        edl["export"]["quality"] = "draft"
        source = ensure_proxy(d)
        name = f"{name}_draft"
    res = render(source, plan, edl, analysis, out_dir / f"{name}.mp4", d / "work" / name,
                 Path(logo_path) if logo_path else None, progress, overlay_paths, draft=draft)
    res["plan"] = plan.to_dict()
    return res
