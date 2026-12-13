"""Music beds.

V1 ships with three placeholder beds that are synthesised locally (no licensing questions,
no downloads). A licensed royalty-free library (Pixabay, then Epidemic Sound's partner API)
plugs in later by dropping files into assets/music or adding uploaded tracks to a project.
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

from .config import MUSIC_DIR

SR = 44100
MOODS = {
    "upbeat": {"bpm": 118, "chords": [[57, 61, 64], [54, 57, 61], [50, 54, 57], [52, 56, 59]], "kick": "four",
               "hats": True, "bass": True, "label": "Upbeat pop"},
    "chill": {"bpm": 84, "chords": [[50, 53, 57, 60], [55, 58, 62, 65], [48, 52, 55, 59], [53, 57, 60, 64]],
              "kick": "half", "hats": True, "bass": True, "label": "Chill lo-fi"},
    "cinematic": {"bpm": 70, "chords": [[45, 52, 57, 60], [41, 48, 53, 57], [43, 50, 55, 59], [40, 47, 52, 56]],
                  "kick": "none", "hats": False, "bass": True, "label": "Cinematic pads"},
}


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _env(n: int, attack: float, release: float) -> np.ndarray:
    a = max(1, int(attack * SR))
    r = max(1, int(release * SR))
    e = np.ones(n, np.float32)
    e[:a] = np.linspace(0, 1, a)
    e[-r:] *= np.linspace(1, 0, r)
    return e


def synth(mood: str, bars: int = 16) -> np.ndarray:
    cfg = MOODS[mood]
    beat = 60.0 / cfg["bpm"]
    bar_n = int(round(4 * beat * SR))
    total = bar_n * bars
    out = np.zeros((total, 2), np.float32)
    rng = np.random.default_rng(7)
    for b in range(bars):
        chord = cfg["chords"][b % len(cfg["chords"])]
        s = b * bar_n
        t = np.arange(bar_n) / SR
        pad = np.zeros(bar_n, np.float32)
        for note in chord:
            f = _hz(note)
            for h, amp in ((1, 1.0), (2, 0.35), (3, 0.15)):
                pad += amp * np.sin(2 * np.pi * f * h * t + h).astype(np.float32)
        pad *= _env(bar_n, 0.25, 0.3) * 0.06
        wob = 1 + 0.15 * np.sin(2 * np.pi * 0.25 * t)
        out[s:s + bar_n, 0] += pad * wob
        out[s:s + bar_n, 1] += pad / wob
        if cfg["bass"]:
            f = _hz(chord[0] - 12)
            for beat_i in range(4 if cfg["kick"] != "none" else 1):
                n = int(beat * SR * (1 if cfg["kick"] != "none" else 4))
                o = s + int(beat_i * beat * SR)
                tt = np.arange(n) / SR
                note = np.sin(2 * np.pi * f * tt) * _env(n, 0.01, 0.2) * 0.16
                out[o:o + n, :] += note[:, None]
        if cfg["kick"] != "none":
            hits = range(4) if cfg["kick"] == "four" else (0, 2)
            for k in hits:
                n = int(0.35 * SR)
                o = s + int(k * beat * SR)
                tt = np.arange(n) / SR
                freq = 50 + 90 * np.exp(-tt * 30)
                kick = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-tt * 9) * 0.5
                out[o:o + n, :] += kick[:, None]
        if cfg["hats"]:
            step = beat / 2
            for k in range(8):
                n = int(0.05 * SR)
                o = s + int(k * step * SR)
                noise = rng.standard_normal(n).astype(np.float32)
                noise = np.diff(noise, prepend=0)  # brighter
                hat = noise * np.exp(-np.arange(n) / SR * 80) * (0.05 if k % 2 else 0.03)
                out[o:o + n, 0] += hat * 0.9
                out[o:o + n, 1] += hat
    peak = np.max(np.abs(out)) or 1
    return out / peak * 0.8


def ensure_track(name: str) -> Path:
    """Path to a music bed, generating the placeholder file the first time it's needed."""
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    for ext in (".m4a", ".mp3", ".wav"):
        p = MUSIC_DIR / f"{name}{ext}"
        if p.exists():
            return p
    if name not in MOODS:
        name = "upbeat"
        return ensure_track(name)
    import os
    import uuid

    tag = uuid.uuid4().hex[:8]  # several renders may create the same bed at once: build privately, then swap in
    wav = MUSIC_DIR / f".{name}.{tag}.wav"
    tmp = MUSIC_DIR / f".{name}.{tag}.m4a"
    data = (synth(name) * 32767).astype(np.int16)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())
    out = MUSIC_DIR / f"{name}.m4a"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "160k", str(tmp)],
                   check=True)
    wav.unlink(missing_ok=True)
    os.replace(tmp, out)
    return out


def list_tracks() -> list[dict]:
    names = {p.stem for p in MUSIC_DIR.glob("*") if p.suffix in (".m4a", ".mp3", ".wav")} if MUSIC_DIR.exists() else set()
    names |= set(MOODS)
    return [{"id": n, "label": MOODS.get(n, {}).get("label", n.replace("_", " ").title())} for n in sorted(names)]
