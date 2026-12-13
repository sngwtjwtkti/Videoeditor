"""Outputs beyond the main MP4: other platforms, GIF, audio, thumbnail, OTIO timeline,
publishing metadata (title, description, hashtags, chapters) and style variations."""
from __future__ import annotations

import copy
import json
import re
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from .config import FONTS_DIR, PLATFORMS, WORK_FPS
from .media import run
from .planner import STOPWORDS, Plan, hook_score


# ------------------------------------------------------------------ simple file exports
def export_gif(video: Path, out: Path, width: int = 360, fps: int = 10, max_seconds: float = 8.0) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-t", f"{max_seconds}", "-i", str(video), "-vf",
         f"fps={fps},scale={width}:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];"
         f"[b][p]paletteuse=dither=bayer:bayer_scale=4", str(out)])
    return out


def export_audio(video: Path, out: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vn", "-c:a", "libmp3lame", "-q:a", "2", str(out)])
    return out


def export_thumbnail(video: Path, out: Path, title: str = "", landscape: bool | None = None,
                     times: list[float] | None = None, centers: dict | None = None) -> Path:
    """Pick the best frame (sharp, bright enough, a face if there is one) and add a bold title."""
    from PIL import Image, ImageDraw, ImageFont

    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1)
    fps_v = cap.get(cv2.CAP_PROP_FPS) or WORK_FPS
    if times:  # sample the clean source footage at moments that made the edit
        idxs = [int(t * fps_v) for t in times][:24]
    else:
        idxs = list(np.linspace(int(n * 0.05), max(0, n - 2), num=min(24, max(1, n)), dtype=int))
    best, best_score, best_c = None, -1.0, (0.5, 0.45)
    import mediapipe as mp

    from .analyze import _face_detector
    _, det = _face_detector()
    for j, i in enumerate(idxs):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        ok, fr = cap.read()
        if not ok:
            continue
        g = cv2.cvtColor(cv2.resize(fr, (320, int(320 * fr.shape[0] / fr.shape[1]))), cv2.COLOR_BGR2GRAY)
        sharp = cv2.Laplacian(g, cv2.CV_64F).var()
        bright = 1 - abs(g.mean() - 120) / 120
        small = cv2.resize(fr, (480, int(480 * fr.shape[0] / fr.shape[1])))
        res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(small[:, :, ::-1])))
        dets = sorted(res.detections or [], key=lambda d: -d.bounding_box.width * d.bounding_box.height)
        face = (dets[0].bounding_box.width * dets[0].bounding_box.height / (small.shape[0] * small.shape[1])) if dets else 0
        c = ((dets[0].bounding_box.origin_x + dets[0].bounding_box.width / 2) / small.shape[1],
             (dets[0].bounding_box.origin_y + dets[0].bounding_box.height / 2) / small.shape[0]) if dets else (0.5, 0.45)
        if not dets and centers and times and j < len(times) and times[j] in centers:
            c = centers[times[j]]  # the analysis saw a (small) face here
            face = 0.01
        score = np.log1p(sharp) * (0.5 + bright) * (1 + 6 * face) * (3.0 if face > 0 else 1.0)  # faces sell thumbnails
        if score > best_score:
            best, best_score, best_c = fr, score, c
    cap.release()
    det.close()
    det.close = lambda: None
    if best is None:
        raise ValueError("no frames")
    # trim black padding bars (clips of different shapes get padded in the master)
    g = cv2.cvtColor(best, cv2.COLOR_BGR2GRAY)
    ys, xs = np.where(g > 12)
    if len(xs) > 100:
        x0_, x1_, y0_, y1_ = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        fx_, fy_ = best_c[0] * best.shape[1], best_c[1] * best.shape[0]
        best = best[y0_:y1_, x0_:x1_]
        best_c = ((fx_ - x0_) / best.shape[1], (fy_ - y0_) / best.shape[0])
    h, w = best.shape[:2]
    landscape = (w >= h) if landscape is None else landscape
    tw, th = (1280, 720) if landscape else (1080, 1920)
    s = max(tw / w, th / h)
    img = cv2.resize(best, (int(w * s), int(h * s)))
    # crop around the face (face slightly above centre), not the frame centre
    x0 = int(min(max(best_c[0] * img.shape[1] - tw / 2, 0), img.shape[1] - tw))
    y0 = int(min(max(best_c[1] * img.shape[0] - th * 0.38, 0), img.shape[0] - th))
    img = img[y0:y0 + th, x0:x0 + tw]
    img = cv2.convertScaleAbs(img, alpha=1.1, beta=6)
    if title:
        pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        d = ImageDraw.Draw(pil)
        size = int(th * (0.13 if landscape else 0.075))
        font = ImageFont.truetype(str(FONTS_DIR / "Anton-Regular.ttf"), size)
        words, lines, cur = title.upper().split(), [], ""
        for wd in words:
            test = (cur + " " + wd).strip()
            if d.textlength(test, font=font) > tw * 0.88 and cur:
                lines.append(cur)
                cur = wd
            else:
                cur = test
        lines.append(cur)
        y = th * (0.62 if landscape else 0.68) - len(lines) * size * 0.55
        for i, ln in enumerate(lines[:3]):
            lw = d.textlength(ln, font=font)
            fill = (255, 230, 0) if i == len(lines[:3]) - 1 else (255, 255, 255)
            d.text(((tw - lw) / 2, y), ln, font=font, fill=fill, stroke_width=max(4, size // 12), stroke_fill=(0, 0, 0))
            y += size * 1.08
        img = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return out


def export_otio(plan: Plan, master_name: str, out: Path, fps: int = WORK_FPS) -> Path:
    """OpenTimelineIO JSON: opens in DaVinci Resolve, Premiere (via plugin) and Final Cut (via converter)."""
    def rt(sec):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": round(sec * fps)}
    clips = []
    for i, s in enumerate(plan.segments):
        dur = s.out_len
        src_start = s.src_start if s.kind != "reverse" else s.src_start
        clips.append({
            "OTIO_SCHEMA": "Clip.2", "name": f"cut {i + 1}" + ("" if s.kind == "normal" else f" ({s.kind})"),
            "metadata": {"cutroom": {"kind": s.kind, "speed": s.speed}},
            "media_references": {"DEFAULT_MEDIA": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": master_name,
                                                   "available_range": None, "metadata": {}}},
            "active_media_reference_key": "DEFAULT_MEDIA",
            "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(src_start),
                             "duration": rt(dur if s.kind == "freeze" else s.src_dur)},
            "effects": ([{"OTIO_SCHEMA": "LinearTimeWarp.1", "effect_name": "speed", "time_scalar": s.speed,
                          "metadata": {}}] if abs(s.speed - 1) > 1e-3 else []) +
                       ([{"OTIO_SCHEMA": "FreezeFrame.1", "effect_name": "freeze", "time_scalar": 0.0, "metadata": {}}]
                        if s.kind == "freeze" else []),
            "markers": [], "enabled": True})
    track = {"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "children": clips, "markers": [],
             "effects": [], "metadata": {}, "source_range": None, "enabled": True}
    atrack = dict(track, name="A1", kind="Audio", children=copy.deepcopy(clips))
    tl = {"OTIO_SCHEMA": "Timeline.1", "name": "Cutroom edit", "metadata": {},
          "global_start_time": None,
          "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": [track, atrack], "markers": [],
                     "effects": [], "metadata": {}, "source_range": None, "enabled": True}}
    out.write_text(json.dumps(tl, indent=1))
    return out


# ------------------------------------------------------------------ metadata
def _clean(t: str) -> str:
    return re.sub(r"[^a-z0-9']", "", t.lower())


def metadata(plan: Plan, analysis: dict, platform: str) -> dict:
    """Title, description, hashtags and chapters from what was actually said (free, local)."""
    words = analysis.get("words", [])
    sents = [s for s in analysis.get("sentences", []) if s["id"] not in plan.dropped_sentences and not s.get("filler_only")]
    if not sents:
        return {"title": "", "description": "", "hashtags": [], "chapters": []}
    best = max(sents, key=lambda s: hook_score(s, words))
    clean_text = lambda s: re.sub(r"\s+", " ", " ".join(words[i]["text"] for i in s["word_ids"] if not words[i].get("filler"))).strip()
    title = clean_text(best).rstrip(".,!?")
    if len(title) > 70:
        title = title[:67].rsplit(" ", 1)[0] + "…"
    title = title[:1].upper() + title[1:]
    desc = " ".join(clean_text(s) for s in sents[:3])
    counts = Counter(_clean(w["text"]) for w in plan.words if not w.get("filler"))
    generic = {"want", "everyone", "today", "show", "something", "people", "thing", "things", "think", "going", "make",
               "know", "like", "just", "really", "used", "needed", "that's", "it's", "lot", "whole", "follow", "done", "hey"}
    keys = sorted((w for w, c in counts.items() if w and w not in STOPWORDS and w not in generic and len(w) > 3
                   and not w.isdigit()), key=lambda w: (-counts[w], -len(w)))[:6]
    tags = ["#" + k for k in keys]
    tags += {"tiktok": ["#fyp", "#tiktok"], "reels": ["#reels", "#instagram"], "shorts": ["#shorts"],
             "youtube": [], "square": [], "portrait": []}.get(platform, [])
    chapters = []
    if plan.duration > 60 or platform == "youtube":
        step = max(1, len(sents) // 5)
        for i in range(0, len(sents), step):
            s = sents[i]
            kept = [w for w in plan.words if w.get("sentence") == s["id"]]
            out_t = kept[0]["out_start"] if kept else (plan.src_to_out(s["start"] + 0.05) or 0.0)
            label = " ".join(clean_text(s).split()[:6]).rstrip(".,!?")
            chapters.append({"t": round(out_t, 1), "label": label})
        if chapters:
            chapters[0]["t"] = 0.0
    def ts(t):
        return f"{int(t // 60)}:{int(t % 60):02d}"
    chapter_text = "\n".join(f"{ts(c['t'])} {c['label']}" for c in chapters)
    return {"title": title, "description": desc + (("\n\n" + chapter_text) if chapter_text else ""),
            "hashtags": tags, "chapters": chapters}


# ------------------------------------------------------------------ variations ("give me 3 versions")
VARIATIONS = [
    ("Bold & punchy", {"captions": {"style": "bold"}, "cuts": {"pace": "fast"}, "music": {"track": "upbeat"},
                       "transitions": {"between_cuts": "zoom"}, "audio": {"sfx": True}, "emojis": {"enabled": True}}),
    ("Clean & calm", {"captions": {"style": "minimal"}, "cuts": {"pace": "calm"}, "music": {"track": "chill"},
                      "look": {"preset": "warm", "intensity": 0.7}, "zooms": {"cut_scale": 1.06}}),
    ("Cinematic", {"captions": {"style": "karaoke"}, "music": {"track": "cinematic"}, "look": {"preset": "cinematic"},
                   "effects": {"grain": 0.25, "vignette": 0.4}, "transitions": {"between_cuts": "crossfade"}}),
]


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def variations(edl: dict) -> list[tuple[str, dict]]:
    return [(name, _deep_merge(edl, over)) for name, over in VARIATIONS]


def platform_edl(edl: dict, platform: str) -> dict:
    if platform not in PLATFORMS:
        raise ValueError(f"unknown platform {platform}")
    e = copy.deepcopy(edl)
    e["format"] = {"platform": platform}
    return e


def thumbnail_times(plan: Plan, analysis: dict) -> list[float]:
    """Moments that made the edit, preferring ones where the analysis saw a face."""
    mids = [(s.src_start + s.src_end) / 2 for s in plan.segments if s.kind == "normal"]
    quarter = [s.src_start + (s.src_end - s.src_start) * q for s in plan.segments if s.kind == "normal" for q in (0.25, 0.75)]
    cand = sorted(set(round(t, 2) for t in mids + quarter))
    faces = analysis.get("faces") or []
    if faces:
        ft = np.array([f["t"] for f in faces])
        with_face = [t for t in cand if np.min(np.abs(ft - t)) < 0.3]
        if with_face:
            return with_face
    return cand


def face_centers(times: list[float], analysis: dict) -> dict:
    faces = analysis.get("faces") or []
    out = {}
    for t in times:
        if faces:
            f = min(faces, key=lambda x: abs(x["t"] - t))
            if abs(f["t"] - t) < 0.3:
                out[t] = (f["x"], f["y"])
    return out


def highlights(plan: Plan, analysis: dict, n: int = 3, target: float = 30.0) -> list[tuple[float, float]]:
    """Best non-overlapping windows of whole sentences (source time) for long-to-short clips."""
    words = analysis.get("words", [])
    sents = [s for s in analysis.get("sentences", []) if not s.get("filler_only")]
    if not sents:
        return []
    scores = {s["id"]: hook_score(s, words) for s in sents}
    windows = []
    for i in range(len(sents)):
        j, total = i, 0.0
        while j < len(sents) and sents[j]["end"] - sents[i]["start"] <= target * 1.25:
            j += 1
        chunk = sents[i:j]
        if not chunk:
            continue
        dur = chunk[-1]["end"] - chunk[0]["start"]
        if dur < min(target * 0.4, 8):
            continue
        val = scores[chunk[0]["id"]] * 2 + sum(scores[s["id"]] for s in chunk) / len(chunk)
        windows.append((val, chunk[0]["start"], chunk[-1]["end"]))
    picked = []
    for val, a, b in sorted(windows, reverse=True):
        if all(b <= pa or a >= pb for pa, pb in picked):
            picked.append((a, b))
        if len(picked) >= n:
            break
    return sorted((max(0.0, a - 0.1), b + 0.3) for a, b in picked)


STYLE_KEYS = ("captions", "music", "look", "effects", "transitions", "zooms", "progress_bar", "emojis", "cta",
              "logo", "color", "background", "format", "export")


def style_of(edl: dict) -> dict:
    """The reusable look of an edit (not its content-specific cuts)."""
    st = {k: copy.deepcopy(edl[k]) for k in STYLE_KEYS if k in edl}
    st["zooms"] = {k: v for k, v in st.get("zooms", {}).items() if k not in ("manual", "emphasis_words")}
    st["emojis"] = {"enabled": st.get("emojis", {}).get("enabled", False)}
    st["audio"] = {k: edl["audio"][k] for k in ("enhance", "sfx", "bleep") if k in edl.get("audio", {})}
    st["cuts"] = {"pace": edl["cuts"].get("pace"), "hook_first": edl["cuts"].get("hook_first", False)}
    return st


def apply_style(edl: dict, style: dict) -> dict:
    return _deep_merge(edl, style)


def brand_to_style(brand: dict) -> dict:
    """Brand kit fields -> EDL overrides."""
    st: dict = {}
    if brand.get("caption_style"):
        st.setdefault("captions", {})["style"] = brand["caption_style"]
    ov = {}
    if brand.get("highlight_color"):
        ov["highlight_color"] = brand["highlight_color"]
    if brand.get("text_color"):
        ov["color"] = brand["text_color"]
    if ov:
        st.setdefault("captions", {})["overrides"] = ov
    if brand.get("music_track"):
        st["music"] = {"enabled": True, "track": brand["music_track"]}
    if brand.get("look"):
        st["look"] = {"preset": brand["look"]}
    if brand.get("cta_text"):
        st["cta"] = {"enabled": True, "text": brand["cta_text"]}
    if brand.get("use_logo"):
        st["logo"] = {"enabled": True, "asset": "brand", "position": brand.get("logo_position", "top-right")}
    if brand.get("progress_color"):
        st["progress_bar"] = {"enabled": True, "color": brand["progress_color"]}
    return st
