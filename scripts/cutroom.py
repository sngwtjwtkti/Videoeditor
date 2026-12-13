"""Command-line Cutroom: edit a video without the server.

  python scripts/cutroom.py my_clip.mp4 -o edited.mp4
  python scripts/cutroom.py my_clip.mp4 -o edited.mp4 --say "karaoke captions, chill music, 30 seconds"
  python scripts/cutroom.py a.mp4 b.mp4 -o joined.mp4 --platform youtube
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brain import chat  # noqa: E402
from engine.edl import new_edl  # noqa: E402
from engine.pipeline import load_analysis, prepare, render_version  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Raw clip in, finished short out.")
    ap.add_argument("clips", nargs="+", help="video or photo files, in order")
    ap.add_argument("-o", "--out", default="edited.mp4")
    ap.add_argument("--say", action="append", default=[], help="an edit request (repeatable)")
    ap.add_argument("--platform", help="tiktok | reels | shorts | youtube | square | portrait")
    ap.add_argument("--edl", help="start from this EDL JSON file")
    ap.add_argument("--logo", help="logo image (turns the logo on)")
    ap.add_argument("--draft", action="store_true", help="half resolution, fast")
    ap.add_argument("--keep", help="keep the working folder here")
    a = ap.parse_args()

    work = Path(a.keep) if a.keep else Path(tempfile.mkdtemp(prefix="cutroom-"))
    log = lambda stage, p: print(f"\r{stage:8s} {p * 100:5.1f}%", end="", flush=True)  # noqa: E731
    print("Understanding the footage…")
    prepare(work, a.clips, log)
    print()
    edl = json.loads(Path(a.edl).read_text()) if a.edl else new_edl()
    if a.platform:
        edl["format"] = {"platform": a.platform}
    if a.logo:
        edl["logo"] = {**edl.get("logo", {}), "enabled": True, "asset": "cli"}
    if a.draft:
        edl["export"] = {"quality": "draft"}
    analysis = load_analysis(work)
    for msg in a.say:
        r = chat(msg, edl, analysis)
        edl = r["edl"]
        print(f"> {msg}\n  {r['reply']} [{r['brain']}]")
    print("Rendering…")
    res = render_version(work, edl, "out", a.logo, log)
    print()
    out = Path(a.out)
    shutil.copyfile(res["path"], out)
    for ext in ("srt", "vtt"):
        if res.get(ext):
            shutil.copyfile(res[ext], out.with_suffix(f".{ext}"))
    out.with_suffix(".edl.json").write_text(json.dumps(edl, indent=1))
    print(f"Done: {out} ({res['duration']:.1f}s, {res['width']}x{res['height']})")
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
