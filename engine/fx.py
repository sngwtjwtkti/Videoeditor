"""V2 visual + sound effects. Everything here is free and local.

- looks / effects  -> FFmpeg filter strings (fast, applied while encoding)
- frame ops        -> OpenCV on each output frame (background, faces, chroma, emojis, overlays, progress bar)
- transitions      -> zoom / whip / slide / spin / glitch between jump cuts
- sound effects    -> a small synthesised pack (whoosh, pop, ding, riser, impact)
- music beats      -> librosa beat tracking, cached per track
"""
from __future__ import annotations

import json
import re
import wave
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .config import ASSETS, MODELS_DIR

EMOJI_DIR = ASSETS / "emoji"
SFX_DIR = ASSETS / "sfx"

# ------------------------------------------------------------------ colour looks (FFmpeg curves + eq)
_LOOKS = {
    # (curves filter args, eq saturation, eq contrast)
    "cinematic": ("r='0/0 0.25/0.22 0.75/0.80 1/1':g='0/0 0.5/0.48 1/0.97':b='0/0.06 0.3/0.32 0.75/0.70 1/0.92'", 0.92, 1.08),
    "teal_orange": ("r='0/0 0.3/0.26 0.7/0.78 1/1':g='0/0.02 0.5/0.5 1/0.96':b='0/0.10 0.35/0.40 0.7/0.62 1/0.88'", 1.05, 1.10),
    "warm": ("r='0/0.03 0.5/0.56 1/1':g='0/0.01 0.5/0.51 1/0.99':b='0/0 0.5/0.44 1/0.92'", 1.05, 1.02),
    "cool": ("r='0/0 0.5/0.45 1/0.94':g='0/0 0.5/0.5 1/0.99':b='0/0.04 0.5/0.56 1/1'", 0.98, 1.02),
    "vintage": ("r='0/0.10 0.5/0.55 1/0.93':g='0/0.08 0.5/0.50 1/0.88':b='0/0.10 0.5/0.42 1/0.78'", 0.75, 0.92),
    "bw": ("all='0/0 0.25/0.20 0.75/0.82 1/1'", 0.0, 1.12),
    "vibrant": ("all='0/0 0.25/0.23 0.75/0.78 1/1'", 1.35, 1.06),
    "moody": ("all='0/0 0.3/0.22 0.7/0.66 1/0.9'", 0.80, 1.15),
    "pastel": ("all='0/0.08 0.5/0.56 1/0.96'", 0.85, 0.90),
}


def look_filters(edl: dict) -> list[str]:
    out = []
    lk = edl.get("look") or {}
    preset, k = lk.get("preset", "none"), float(lk.get("intensity", 1.0))
    if preset in _LOOKS and k > 0:
        curves, sat, con = _LOOKS[preset]
        out.append(f"curves={curves}")
        sat = 1 + (sat - 1) * k
        con = 1 + (con - 1) * k
        out.append(f"eq=saturation={sat:.3f}:contrast={con:.3f}")
    fx = edl.get("effects") or {}
    if fx.get("vhs"):
        out += ["rgbashift=rh=4:bh=-4:rv=1", "noise=alls=14:allf=t", "gblur=sigma=0.7", "eq=saturation=1.25"]
    if fx.get("film"):
        out += ["noise=alls=9:allf=t", "vignette=angle=PI/4.5"]
    if fx.get("grain", 0) > 0:
        out.append(f"noise=alls={int(4 + 20 * fx['grain'])}:allf=t")
    if fx.get("vignette", 0) > 0:
        out.append(f"vignette=angle={0.2 + 0.6 * fx['vignette']:.3f}")
    return out


# ------------------------------------------------------------------ helpers
def hex_bgr(h: str) -> tuple[int, int, int]:
    h = (h or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)
    except ValueError:
        return 0, 0, 0


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _spring(x: float) -> float:
    """0 -> 1 with a little overshoot (pop-in)."""
    x = min(1.0, max(0.0, x))
    return 1 - np.exp(-6 * x) * np.cos(9 * x)


def paste_rgba(dst: np.ndarray, img: np.ndarray, cx: float, cy: float, scale: float = 1.0, alpha: float = 1.0):
    """Alpha-blend an RGBA/BGR image centred at (cx, cy)."""
    if scale <= 0.01 or alpha <= 0.01:
        return
    h, w = img.shape[:2]
    nw, nh = max(2, int(w * scale)), max(2, int(h * scale))
    im = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
    H, W = dst.shape[:2]
    ax0, ay0, ax1, ay1 = max(0, x0), max(0, y0), min(W, x0 + nw), min(H, y0 + nh)
    if ax1 <= ax0 or ay1 <= ay0:
        return
    crop = im[ay0 - y0:ay1 - y0, ax0 - x0:ax1 - x0]
    roi = dst[ay0:ay1, ax0:ax1]
    if crop.shape[2] == 4:
        a = (crop[:, :, 3:4].astype(np.float32) / 255.0) * alpha
        roi[:] = (crop[:, :, :3].astype(np.float32) * a + roi.astype(np.float32) * (1 - a)).astype(np.uint8)
    else:
        cv2.addWeighted(crop, alpha, roi, 1 - alpha, 0, dst=roi)


# ------------------------------------------------------------------ background segmentation
class Segmenter:
    """Person mask (MediaPipe selfie segmenter, free). Used for background blur/replace."""
    URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/"
           "selfie_segmenter.tflite")

    def __init__(self):
        import urllib.request

        import mediapipe as mp

        model = MODELS_DIR / "selfie_segmenter.tflite"
        if not model.exists():
            model.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(self.URL, model)
        self.mp = mp
        opts = mp.tasks.vision.ImageSegmenterOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model)), output_confidence_masks=True)
        self.seg = mp.tasks.vision.ImageSegmenter.create_from_options(opts)
        self.prev = None

    def mask(self, frame: np.ndarray) -> np.ndarray:
        """Float mask 0..1 (1 = person) at frame size, smoothed over time."""
        h, w = frame.shape[:2]
        small = cv2.resize(frame, (256, int(256 * h / w)) if w >= h else (int(256 * w / h), 256))
        rgb = np.ascontiguousarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
        res = self.seg.segment(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb))
        m = res.confidence_masks[0].numpy_view().copy()
        if m.ndim == 3:
            m = m[:, :, 0]
        if self.prev is not None and self.prev.shape == m.shape:
            m = 0.6 * m + 0.4 * self.prev  # temporal smoothing: no edge flicker
        self.prev = m
        m = cv2.GaussianBlur(m, (5, 5), 0)
        return cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)

    def close(self):
        try:
            self.seg.close()
            self.seg.close = lambda: None
        except Exception:
            pass


def apply_background(frame: np.ndarray, m: np.ndarray, mode: str, color: str, blur: int) -> np.ndarray:
    if float(m.mean()) < 0.03:  # nobody in this shot (photo, b-roll): leave it alone
        return frame
    if mode == "blur":
        h, w = frame.shape[:2]
        small = cv2.resize(frame, (w // 4, h // 4))
        k = max(3, (blur // 4) | 1)
        bg = cv2.resize(cv2.GaussianBlur(small, (k, k), 0), (w, h))
    else:
        bg = np.empty_like(frame)
        bg[:] = hex_bgr(color)
    a = m[:, :, None]
    return (frame.astype(np.float32) * a + bg.astype(np.float32) * (1 - a)).astype(np.uint8)


# ------------------------------------------------------------------ privacy + chroma
def blur_boxes(frame: np.ndarray, boxes: list[tuple[float, float, float, float]]):
    """Pixelate+blur normalised (cx, cy, w, h) boxes in place."""
    H, W = frame.shape[:2]
    for cx, cy, bw, bh in boxes:
        w, h = int(bw * W * 1.5), int(bh * H * 1.6)
        x0, y0 = max(0, int(cx * W - w / 2)), max(0, int(cy * H - h / 2))
        x1, y1 = min(W, x0 + w), min(H, y0 + h)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        roi = frame[y0:y1, x0:x1]
        small = cv2.resize(roi, (max(2, (x1 - x0) // 14), max(2, (y1 - y0) // 14)))
        roi[:] = cv2.GaussianBlur(cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST), (0, 0), 3)


def chroma_key(frame: np.ndarray, key_hex: str, similarity: float, replace: str, color: str = "#14171C") -> np.ndarray:
    key = np.uint8([[hex_bgr(key_hex)]])
    kh = int(cv2.cvtColor(key, cv2.COLOR_BGR2HSV)[0, 0, 0])
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    tol = int(10 + 40 * similarity)
    lo, hi = (kh - tol) % 180, (kh + tol) % 180
    sat_min = int(70 - 40 * similarity)
    if lo <= hi:
        m = cv2.inRange(hsv, (lo, sat_min, 40), (hi, 255, 255))
    else:
        m = cv2.inRange(hsv, (0, sat_min, 40), (hi, 255, 255)) | cv2.inRange(hsv, (lo, sat_min, 40), (179, 255, 255))
    m = cv2.GaussianBlur(m, (5, 5), 0).astype(np.float32) / 255.0
    return apply_background(frame, 1 - m, "blur" if replace == "blur" else "color", color, 41)


# ------------------------------------------------------------------ progress bar
def progress_bar(frame: np.ndarray, frac: float, color: str, position: str, safe_top: float):
    H, W = frame.shape[:2]
    h = max(4, int(H * 0.007))
    y = int(H * safe_top * 0.55) if position == "top" else H - h - int(H * 0.012)
    cv2.rectangle(frame, (0, y), (W, y + h), (40, 40, 40), -1)
    cv2.rectangle(frame, (0, y), (int(W * min(1, max(0, frac))), y + h), hex_bgr(color), -1)


# ------------------------------------------------------------------ emojis
KEYWORDS = {
    "fire": ["fire", "hot", "lit", "insane", "crazy"], "money": ["money", "cash", "rich", "dollars", "price", "paid", "profit", "sales"],
    "idea": ["idea", "ideas", "tip", "trick", "hack", "secret"], "video": ["video", "videos", "film", "editing", "edit", "clip"],
    "camera": ["camera", "photo", "photos"], "love": ["love", "loved", "heart"], "time": ["time", "minutes", "hours", "fast", "quick", "today"],
    "done": ["done", "finished", "easy", "simple", "works"], "no": ["never", "wrong", "mistake", "fail", "bad"],
    "stop": ["stop", "don't", "dont"], "rocket": ["launch", "grow", "boost", "rocket"], "growth": ["growth", "results", "more", "increase"],
    "hard": ["hard", "difficult", "struggle", "patience", "pain"], "laugh": ["funny", "joke", "lol", "laugh"],
    "wow": ["wow", "amazing", "mind", "unbelievable"], "think": ["think", "wonder", "why", "how"], "question": ["question", "what"],
    "warning": ["warning", "careful", "danger", "risk"], "star": ["best", "favorite", "favourite", "top"], "win": ["win", "winner", "success"],
    "music": ["music", "song", "sound", "beat"], "phone": ["phone", "app", "tiktok", "instagram"], "computer": ["software", "computer", "code", "laptop"],
    "eyes": ["look", "see", "watch", "attention"], "party": ["celebrate", "party", "launching"], "strong": ["strong", "power", "practice", "work"],
    "clap": ["thanks", "thank", "congrats"], "point": ["follow", "subscribe", "link", "check"], "hundred": ["perfect", "hundred", "100"],
    "target": ["goal", "target", "focus"], "brain": ["learn", "smart", "brain", "years"], "lightning": ["instant", "energy", "electric"],
    "gift": ["free", "gift", "bonus"], "book": ["book", "read", "study"], "coffee": ["coffee", "morning"], "world": ["world", "everyone", "people", "global"],
    "home": ["home", "house"], "sparkles": ["new", "magic", "beautiful", "clean"], "speech": ["say", "type", "talk", "tell", "captions"],
    "lock": ["private", "secure"], "key": ["key", "important"], "tools": ["tools", "build", "fix"], "scissors": ["cut", "boring", "trim"],
}
_WORD2EMOJI = {w: e for e, ws in KEYWORDS.items() for w in ws}


@lru_cache(maxsize=128)
def emoji_image(name: str) -> np.ndarray | None:
    p = EMOJI_DIR / f"{name}.png"
    if not p.exists():
        return None
    return cv2.imread(str(p), cv2.IMREAD_UNCHANGED)


def pick_emojis(words: list[dict], custom: dict | None = None, min_gap: float = 2.2) -> list[dict]:
    """[{t, end, emoji}] for kept words (output time). custom: {word_id: emoji_name}."""
    out, last = [], -99.0
    for w in words:
        name = None
        if custom:
            name = custom.get(str(w["id"])) or custom.get(w["id"])
        if not name:
            name = _WORD2EMOJI.get(re.sub(r"[^a-z0-9']", "", w["text"].lower()))
        if name and emoji_image(name) is not None and w["out_start"] - last >= min_gap:
            out.append({"t": w["out_start"], "end": w["out_start"] + 1.3, "emoji": name, "word_id": w["id"]})
            last = w["out_start"]
    return out


def draw_emoji(frame: np.ndarray, ev: dict, t: float, y_frac: float):
    img = emoji_image(ev["emoji"])
    if img is None:
        return
    H, W = frame.shape[:2]
    p = (t - ev["t"]) / 0.35
    out_fade = 1 - _ease((t - (ev["end"] - 0.25)) / 0.25)
    size = min(W, H) * 0.16 / img.shape[1]
    paste_rgba(frame, img, W * 0.5, H * y_frac, size * float(_spring(p)), max(0.0, out_fade))


def draw_overlay(frame: np.ndarray, img: np.ndarray, ov: dict, t_rel: float, dur: float):
    H, W = frame.shape[:2]
    scale = ov["size"] * W / img.shape[1]
    y = {"upper": 0.27, "center": 0.5, "lower": 0.70}[ov["position"]] * H
    pop = float(_spring(t_rel / 0.4))
    fade = 1 - _ease((t_rel - (dur - 0.3)) / 0.3)
    if img.shape[2] == 3:  # give photos a white border + shadow so they read as a pop-in card
        b = max(4, img.shape[1] // 60)
        img = cv2.copyMakeBorder(img, b, b, b, b, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    paste_rgba(frame, img, W / 2, y, scale * pop, max(0.0, fade))


# ------------------------------------------------------------------ transitions at jump cuts
def transition(kind: str, prev: np.ndarray, cur: np.ndarray, p: float) -> np.ndarray:
    """p goes 0 -> 1 across the first frames of the new segment."""
    H, W = cur.shape[:2]
    e = _ease(p)
    if kind == "zoom":
        s = 1 + 0.35 * (1 - e)
        M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, s)
        z = cv2.warpAffine(cur, M, (W, H), borderMode=cv2.BORDER_REFLECT)
        return cv2.addWeighted(prev, 1 - e, z, e, 0) if p < 0.5 else z
    if kind == "whip":
        shift = int((1 - e) * W * 0.9)
        out = np.roll(cur, shift, axis=1) if p >= 0.5 else np.roll(prev, -int(e * W * 0.9), axis=1)
        k = max(1, int(60 * (1 - abs(p - 0.5) * 2)))
        kernel = np.zeros((1, k), np.float32)
        kernel[0, :] = 1.0 / k
        return cv2.filter2D(out, -1, kernel)
    if kind == "slide":
        sft = int(e * W)  # new frame enters from the right, old one exits left
        return np.ascontiguousarray(np.concatenate([prev[:, sft:], cur[:, :sft]], axis=1)) if 0 < sft < W else (cur if sft >= W else prev)
    if kind == "spin":
        ang = (1 - e) * 90
        s = 1 + 0.4 * (1 - e)
        M = cv2.getRotationMatrix2D((W / 2, H / 2), ang, s)
        sp = cv2.warpAffine(cur, M, (W, H), borderMode=cv2.BORDER_REFLECT)
        return cv2.addWeighted(prev, max(0.0, 1 - e * 2), sp, min(1.0, e * 2), 0)
    if kind == "glitch":
        base = prev if p < 0.4 else cur
        out = base.copy()
        rng = np.random.default_rng(int(p * 1000))
        sh = int(W * 0.03 * (1 - abs(p - 0.4)))
        b, g, r = cv2.split(out)
        out = cv2.merge([np.roll(b, -sh, axis=1), g, np.roll(r, sh, axis=1)])
        for _ in range(6):
            y = int(rng.integers(0, H - 20))
            hh = int(rng.integers(8, max(9, H // 18)))
            out[y:y + hh] = np.roll(out[y:y + hh], int(rng.integers(-W // 8, W // 8)), axis=1)
        return out
    return cur


def glitch_flash(frame: np.ndarray, strength: float) -> np.ndarray:
    return transition("glitch", frame, frame, 0.4 + 0.6 * (1 - strength))


# ------------------------------------------------------------------ sound effects (synthesised once)
SR = 48000


def _write(path: Path, x: np.ndarray):
    x = np.clip(x, -1, 1)
    data = (np.stack([x, x], axis=1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


def ensure_sfx() -> dict[str, Path]:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(3)
    out = {}

    def t(sec):
        return np.arange(int(sec * SR)) / SR
    defs = {}
    # whoosh: band-moving filtered noise with swell
    tt = t(0.45)
    n = rng.standard_normal(len(tt))
    env = np.sin(np.pi * tt / tt[-1]) ** 2
    sweep = np.cumsum(np.interp(tt, [0, tt[-1]], [0.02, 0.3]))
    wh = np.convolve(n, np.ones(30) / 30, mode="same") * np.sin(sweep) * env
    defs["whoosh"] = wh / np.max(np.abs(wh)) * 0.5
    tt = t(0.12)
    defs["pop"] = np.sin(2 * np.pi * (500 + 900 * np.exp(-tt * 40)) * tt) * np.exp(-tt * 35) * 0.6
    tt = t(0.9)
    defs["ding"] = (np.sin(2 * np.pi * 1318 * tt) + 0.5 * np.sin(2 * np.pi * 2637 * tt)) * np.exp(-tt * 5) * 0.35
    tt = t(1.2)
    rs = rng.standard_normal(len(tt)) * (tt / tt[-1]) ** 2 * 0.25 + np.sin(2 * np.pi * np.cumsum(200 + 900 * tt / tt[-1]) / SR) * (tt / tt[-1]) ** 3 * 0.3
    defs["riser"] = rs
    tt = t(0.6)
    defs["impact"] = (np.sin(2 * np.pi * (45 + 80 * np.exp(-tt * 18)) * tt) * np.exp(-tt * 6) * 0.8
                      + rng.standard_normal(len(tt)) * np.exp(-tt * 30) * 0.3)
    import os
    import uuid

    for name, x in defs.items():
        p = SFX_DIR / f"{name}.wav"
        if not p.exists():
            tmp = SFX_DIR / f".{name}.{uuid.uuid4().hex[:6]}.wav"
            _write(tmp, x.astype(np.float32))
            os.replace(tmp, p)
        out[name] = p
    return out


# ------------------------------------------------------------------ music beats
def track_beats(path: str | Path) -> dict:
    """Beat + bar times of a music file (cached next to it)."""
    path = Path(path)
    cache = path.with_suffix(path.suffix + ".beats.json")
    if cache.exists():
        try:
            return json.loads(cache.read_text())
        except json.JSONDecodeError:
            pass
    try:
        import librosa

        from .media import read_audio

        sr = 22050
        y = read_audio(path, sr)[: sr * 240]  # FFmpeg decodes any format (m4a, mp3, wav...)
        tempo, frames = librosa.beat.beat_track(y=y, sr=sr)
        beats = librosa.frames_to_time(frames, sr=sr).tolist()
        tempo = float(np.atleast_1d(tempo)[0])
        dur = float(len(y) / sr)
    except Exception:
        beats, tempo, dur = [], 0.0, 0.0
    bars = beats[::4]
    res = {"tempo": tempo, "beats": [round(b, 3) for b in beats], "bars": [round(b, 3) for b in bars], "duration": dur}
    try:
        import os
        import uuid

        tmp = cache.with_name(f".{cache.name}.{uuid.uuid4().hex[:6]}")
        tmp.write_text(json.dumps(res))
        os.replace(tmp, cache)
    except OSError:
        pass
    return res
