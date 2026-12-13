"""Understanding: turn a video into data the brain and the renderer can use.

Produces analysis.json with:
  words      every spoken word with exact start/end and a filler flag
  sentences  words grouped into sentences (the units the brain keeps or drops)
  loudness   audio level every 20 ms (silence detection runs on this, any threshold)
  faces      where the main face is over time (for reframing)
  color      exposure / white-balance measurements (for auto colour)
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

import numpy as np

from .config import HARD_FILLERS, MODELS_DIR, SOFT_FILLER_PHRASES, SOFT_FILLERS, WHISPER_MODEL
from .media import iter_frames, probe, read_audio

LOUD_HOP = 0.02  # seconds per loudness value
FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/"
                  "blaze_face_short_range/float16/1/blaze_face_short_range.tflite")

_whisper = None


def _clean(word: str) -> str:
    return re.sub(r"[^a-z']", "", word.lower())


# ------------------------------------------------------------------ speech
def transcribe(audio16k: np.ndarray) -> list[dict]:
    global _whisper
    from faster_whisper import WhisperModel

    if _whisper is None:
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
                                download_root=str(MODELS_DIR / "whisper"))
    # the prompt nudges Whisper to keep "um"/"uh" instead of silently dropping them
    segs, _ = _whisper.transcribe(audio16k, word_timestamps=True, beam_size=5,
                                  initial_prompt="Umm, uh, so, like, you know, I mean, um, let me, uh, see.")
    words = []
    for s in segs:
        for w in s.words or []:
            text = w.word.strip()
            if not text:
                continue
            words.append({"id": len(words), "text": text, "start": round(float(w.start), 3),
                          "end": round(float(w.end), 3), "prob": round(float(w.probability), 3)})
    return words


def mark_fillers(words: list[dict]) -> None:
    """Flag filler words. Hard fillers always; soft ones only when they stand alone
    (between commas or at the start of a phrase), so real uses of 'like' survive."""
    n = len(words)
    for w in words:
        w["filler"] = _clean(w["text"]) in HARD_FILLERS

    def soft_len(i: int) -> int:
        """Length of a soft filler (word or phrase) starting at i, else 0."""
        for p in SOFT_FILLER_PHRASES:
            if i + len(p) <= n and tuple(_clean(words[i + k]["text"]) for k in range(len(p))) == p:
                return len(p)
        return 1 if _clean(words[i]["text"]) in SOFT_FILLERS else 0

    i = 0
    while i < n:
        starts_phrase = i == 0 or words[i - 1]["text"][-1:] in ",.!?" or words[i - 1]["filler"]
        if words[i]["filler"] or not starts_phrase or not soft_len(i):
            i += 1
            continue
        # a run of soft fillers ("so like, you know,") that ends on a comma is padding;
        # "So today I..." has no comma after "So", so real sentences are kept
        j, end_with_comma = i, None
        while j < n and not words[j]["filler"] and (L := soft_len(j)):
            j += L
            if words[j - 1]["text"][-1:] in ",.":
                end_with_comma = j
        if end_with_comma:
            for k in range(i, end_with_comma):
                words[k]["filler"] = True
            i = end_with_comma
        else:
            i += 1


def group_sentences(words: list[dict]) -> list[dict]:
    sents, cur = [], []
    for w in words:
        cur.append(w)
        gap_next = None
        idx = w["id"]
        if idx + 1 < len(words):
            gap_next = words[idx + 1]["start"] - w["end"]
        if w["text"][-1:] in ".!?" or (gap_next is not None and gap_next > 1.2):
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    out = []
    for i, s in enumerate(sents):
        real = [w for w in s if not w["filler"]]
        out.append({"id": i, "start": s[0]["start"], "end": s[-1]["end"],
                    "word_ids": [w["id"] for w in s],
                    "text": " ".join(w["text"] for w in s),
                    "filler_only": len(real) == 0})
        for w in s:
            w["sentence"] = i
    return out


# ------------------------------------------------------------------ loudness
def loudness_envelope(audio16k: np.ndarray, rate: int = 16000) -> list[float]:
    hop = int(rate * LOUD_HOP)
    n = len(audio16k) // hop
    if n == 0:
        return []
    frames = audio16k[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    return [round(float(x), 1) for x in np.maximum(db, -90)]


# ------------------------------------------------------------------ faces
def _face_detector():
    import mediapipe as mp

    model = MODELS_DIR / "blaze_face_short_range.tflite"
    if not model.exists():
        model.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(FACE_MODEL_URL, model)
    opts = mp.tasks.vision.FaceDetectorOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(model)), min_detection_confidence=0.5)
    return mp, mp.tasks.vision.FaceDetector.create_from_options(opts)


def _tiles(w: int, h: int, last: tuple | None) -> list[tuple[int, int, int]]:
    """Square crops to search. The short-range detector needs the face to fill a good part
    of its input, so wide frames are scanned in overlapping squares; we look near the
    last known face first, then the full frame, then finer tiles."""
    out = []
    if last:
        cx, cy, fw = last[0] * w, last[1] * h, last[2] * w
        s = int(min(min(w, h), max(fw * 3.2, min(w, h) * 0.35)))
        x = int(min(max(cx - s / 2, 0), w - s))
        y = int(min(max(cy - s / 2, 0), h - s))
        out.append((x, y, s))
    s = min(w, h)
    n = max(1, int(np.ceil(max(w, h) / s * 1.5)))
    for i in range(n):
        off = int(round(i * (max(w, h) - s) / max(1, n - 1)))
        out.append((off, 0, s) if w >= h else (0, off, s))
    s2 = s // 2
    for y in range(0, h - s2 + 1, max(1, s2 // 2)):
        for x in range(0, w - s2 + 1, max(1, s2 // 2)):
            out.append((x, y, s2))
    return out


def track_faces(path: str | Path, sample_fps: float = 5.0) -> tuple[list[dict], dict]:
    """Main-face centre over time (normalised 0-1) plus colour stats from the same frames."""
    import cv2

    mp, det = _face_detector()
    faces, lum, means = [], [], []
    face_boxes, frames, prev_small = [], [], None
    last = None
    try:
        for t, frame in iter_frames(path, sample_fps, 960):
            h, w = frame.shape[:2]
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            best = None
            boxes = []
            for x0, y0, s in _tiles(w, h, last):
                crop = np.ascontiguousarray(rgb[y0:y0 + s, x0:x0 + s])
                res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
                for d in res.detections or []:
                    if d.categories and d.categories[0].score < 0.6:
                        continue
                    b = d.bounding_box
                    area = b.width * b.height
                    box = ((x0 + b.origin_x + b.width / 2) / w, (y0 + b.origin_y + b.height / 2) / h,
                           b.width / w, b.height / h)
                    boxes.append([round(v, 4) for v in box])
                    if best is None or area > best[0]:
                        best = (area, *box)
                if best:
                    break
            face_boxes.append({"t": round(t, 3), "boxes": boxes})
            last = best[1:4] if best else None
            if best:
                faces.append({"t": round(t, 3), "x": round(best[1], 4), "y": round(best[2], 4),
                              "w": round(best[3], 4), "h": round(best[4], 4)})
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            lum.append(np.percentile(gray, [1, 50, 99]))
            small = cv2.resize(gray, (160, max(2, int(160 * h / w))))
            motion = float(np.mean(cv2.absdiff(small, prev_small))) if prev_small is not None and prev_small.shape == small.shape else 0.0
            prev_small = small
            frames.append({"t": round(t, 3), "lum": round(float(gray.mean()), 1),
                           "sharp": round(float(cv2.Laplacian(small, cv2.CV_64F).var()), 1), "motion": round(motion, 2)})
            mid = (gray > 30) & (gray < 225)
            if mid.any():
                means.append(frame[mid].mean(axis=0))
    finally:
        det.close()
        det.close = lambda: None  # avoid a noisy second close at interpreter exit
    color = {}
    if lum:
        L = np.median(np.array(lum), axis=0)
        color = {"black": float(L[0]), "median": float(L[1]), "white": float(L[2])}
        if means:
            b, g, r = np.median(np.array(means), axis=0)
            color.update({"mean_b": float(b), "mean_g": float(g), "mean_r": float(r)})
    color["face_boxes"] = face_boxes
    color["frames"] = frames
    return faces, color


# ------------------------------------------------------------------ main
def analyze(path: str | Path) -> dict:
    info = probe(path)
    audio = read_audio(path, 16000)
    words = transcribe(audio) if len(audio) > 1600 else []
    mark_fillers(words)
    sentences = group_sentences(words)
    faces, color = track_faces(path) if info["has_video"] else ([], {})
    face_boxes = color.pop("face_boxes", [])
    frames = color.pop("frames", [])
    return {
        "duration": info["duration"], "width": info.get("width"), "height": info.get("height"),
        "words": words, "sentences": sentences,
        "loudness": {"hop": LOUD_HOP, "db": loudness_envelope(audio)},
        "faces": faces, "face_boxes": face_boxes, "frames": frames, "color": color,
    }


def clip_quality(analysis: dict, spans: list[dict]) -> None:
    """Flag bad takes per clip: too dark, blurry and silent, or a blink-length pocket recording."""
    db = np.asarray(analysis["loudness"]["db"], dtype=np.float32)
    hop = analysis["loudness"]["hop"]
    speech_level = float(np.percentile(db, 90)) if db.size else -20.0
    frames = analysis.get("frames") or []
    for sp in spans:
        fs = [f for f in frames if sp["start"] <= f["t"] <= sp["end"]]
        seg = db[int(sp["start"] / hop): int(sp["end"] / hop)]
        speech = float(np.mean(seg > speech_level - 14)) if seg.size else 0.0
        lumv = float(np.median([f["lum"] for f in fs])) if fs else 128.0
        sharp = float(np.median([f["sharp"] for f in fs])) if fs else 100.0
        sp.update({"speech": round(speech, 3), "lum": round(lumv, 1), "sharp": round(sharp, 1)})
        why = None
        if sp["end"] - sp["start"] < 0.7:
            why = "too short"
        elif lumv < 18:
            why = "too dark"
        elif sharp < 6 and speech < 0.1 and sp.get("kind") != "image":
            why = "blurry and silent"
        sp["bad"] = why
