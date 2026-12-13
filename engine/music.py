"""Music beds.

Four built-in beds are produced in code (no licensing questions, no downloads): drums with
real transients, sidechain pumping, detuned supersaw chords, plucks, 808s, risers, impacts
and reverb, mastered with a soft clipper. Each one opens with a one-bar build and drops on
bar 2, so a montage can tease in the build and land its first real cut on the drop.

Every bed is written with an exact beat map next to it (`<file>.beats.json`), so cuts land
on the beat without any beat detection. A licensed library or the user's own upload plugs in
through assets/music or a project's uploaded track (those get their beats detected).
"""
from __future__ import annotations

import json
import os
import subprocess
import uuid
import wave
from pathlib import Path

import numpy as np

from .config import MUSIC_DIR

SR = 44100
VERSION = "v2"  # bump when the sound changes, so cached files from an older build are never reused
INTRO_BARS = 1  # the build before the drop

MOODS = {
    "upbeat": {"bpm": 124, "bars": 32, "label": "Upbeat house"},
    "hype": {"bpm": 140, "bars": 32, "label": "Hype phonk"},
    "chill": {"bpm": 84, "bars": 24, "label": "Chill lo-fi"},
    "cinematic": {"bpm": 92, "bars": 24, "label": "Cinematic epic"},
}


# ------------------------------------------------------------------ beat map (exact, no detection)
def beat_map(name: str) -> dict:
    """Beats, bars and the drop of a built-in bed, computed from its tempo."""
    cfg = MOODS.get(name) or MOODS["upbeat"]
    beat = 60.0 / cfg["bpm"]
    bars = cfg["bars"]
    return {"tempo": float(cfg["bpm"]), "beats": [round(k * beat, 4) for k in range(bars * 4)],
            "bars": [round(k * 4 * beat, 4) for k in range(bars + 1)],
            "duration": round(bars * 4 * beat + 2.5, 4), "drop": round(INTRO_BARS * 4 * beat, 4),
            "intro_beats": INTRO_BARS * 4}


# ------------------------------------------------------------------ DSP helpers
def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _t(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.float32) / SR


def _n(sec: float) -> int:
    return max(1, int(sec * SR))


def _filter(x: np.ndarray, gain_fn) -> np.ndarray:
    n = x.shape[0]
    size = 1 << (n + 4096 - 1).bit_length()
    X = np.fft.rfft(x, n=size, axis=0)
    g = gain_fn(np.fft.rfftfreq(size, 1 / SR)).astype(np.float32)
    if x.ndim == 2:
        g = g[:, None]
    return np.fft.irfft(X * g, n=size, axis=0)[:n].astype(np.float32)


def _lp(x: np.ndarray, fc: float, order: int = 2) -> np.ndarray:
    return _filter(x, lambda f: 1 / np.sqrt(1 + (f / fc) ** (2 * order)))


def _hp(x: np.ndarray, fc: float, order: int = 2) -> np.ndarray:
    return _filter(x, lambda f: (f / fc) ** order / np.sqrt(1 + (f / fc) ** (2 * order)))


def _bp(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return _hp(_lp(x, hi), lo)


def _env(n: int, attack: float = 0.003, decay: float = 8.0, release: float = 0.01) -> np.ndarray:
    t = _t(n)
    e = np.exp(-t * decay)
    a = min(n, _n(attack))
    e[:a] *= np.linspace(0, 1, a)
    r = min(n, _n(release))
    e[-r:] *= np.linspace(1, 0, r)
    return e


def _saw(freq: float, n: int, phase: float = 0.0) -> np.ndarray:
    """Band-limited saw (PolyBLEP): bright without the hash of a naive one."""
    dt = freq / SR
    ph = (phase + dt * np.arange(n)) % 1.0
    s = 2 * ph - 1
    m = ph < dt
    x = ph[m] / dt
    s[m] -= x + x - x * x - 1
    m = ph > 1 - dt
    x = (ph[m] - 1) / dt
    s[m] -= x * x + x + x + 1
    return s.astype(np.float32)


def _place(buf: np.ndarray, sig: np.ndarray, t: float, gain: float = 1.0, pan: float = 0.0) -> None:
    i = int(round(t * SR))
    if i < 0 or i >= len(buf):
        return
    n = min(len(sig), len(buf) - i)
    if sig.ndim == 1:
        a = (pan + 1) * np.pi / 4
        buf[i:i + n, 0] += sig[:n] * gain * np.cos(a) * 1.4142
        buf[i:i + n, 1] += sig[:n] * gain * np.sin(a) * 1.4142
    else:
        buf[i:i + n] += sig[:n] * gain


class _Mix:
    """Three buses: dry, pumped (ducks under every kick) and a reverb send."""

    def __init__(self, n: int):
        self.dry = np.zeros((n, 2), np.float32)
        self.pump = np.zeros((n, 2), np.float32)
        self.send = np.zeros((n, 2), np.float32)
        self.kicks: list[float] = []

    def add(self, sig, t, gain=1.0, pan=0.0, bus="dry", send=0.0):
        _place(getattr(self, bus), sig, t, gain, pan)
        if send:
            _place(self.send, sig, t, gain * send, pan)


# ------------------------------------------------------------------ instruments
class _Kit:
    def __init__(self, seed: int = 11):
        self.rng = np.random.default_rng(seed)

    def noise(self, n: int) -> np.ndarray:
        return self.rng.standard_normal(n).astype(np.float32)

    def kick(self, low: float = 47, length: float = 0.42, drive: float = 2.2) -> np.ndarray:
        t = _t(_n(length))
        f = low + 115 * np.exp(-t * 30) + 60 * np.exp(-t * 220)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * (3.2 / length))
        click = _hp(self.noise(len(t)), 1800) * np.exp(-t * 700) * 0.35
        k = np.tanh(drive * (body + click)) / np.tanh(drive)
        k[-_n(0.01):] *= np.linspace(1, 0, _n(0.01))
        return k.astype(np.float32)

    def clap(self, length: float = 0.35) -> np.ndarray:
        n = _n(length)
        t = _t(n)
        nz = _bp(self.noise(n), 900, 5200)
        env = np.zeros(n, np.float32)
        for d in (0.0, 0.009, 0.019):  # three hands, slightly apart
            i = _n(d) if d else 0
            env[i:] = np.maximum(env[i:], np.exp(-t[: n - i] * 140))
        env = np.maximum(env, 0.55 * np.exp(-np.maximum(t - 0.024, 0) * 16) * (t > 0.024))
        return (nz * env * 1.6).astype(np.float32)

    def snare(self, tone: float = 185, length: float = 0.3, snap: float = 1.0) -> np.ndarray:
        n = _n(length)
        t = _t(n)
        body = np.sin(2 * np.pi * tone * t) * np.exp(-t * 28)
        wires = _bp(self.noise(n), 1500, 9000) * np.exp(-t * 18) * snap
        return np.tanh(1.6 * (0.7 * body + 0.9 * wires)).astype(np.float32)

    def hat(self, open_: bool = False) -> np.ndarray:
        n = _n(0.32 if open_ else 0.05)
        t = _t(n)
        nz = _hp(self.noise(n), 7500, 3)
        return (nz * np.exp(-t * (11 if open_ else 95))).astype(np.float32)

    def tom(self, f0: float = 110, length: float = 0.6) -> np.ndarray:
        t = _t(_n(length))
        f = f0 * (0.62 + 0.38 * np.exp(-t * 9))
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 5)
        skin = _lp(self.noise(len(t)), 2500) * np.exp(-t * 40) * 0.4
        return np.tanh(1.8 * (body + skin)).astype(np.float32)

    def crash(self, length: float = 2.2) -> np.ndarray:
        t = _t(_n(length))
        return (_hp(self.noise(len(t)), 4500, 2) * np.exp(-t * 2.4) * 0.8).astype(np.float32)

    def boom(self, length: float = 2.0) -> np.ndarray:
        """The hit on the drop: a sub drop plus a wide crash."""
        t = _t(_n(length))
        f = 34 + 70 * np.exp(-t * 6)
        sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 2.2)
        thump = _lp(self.noise(len(t)), 400) * np.exp(-t * 30) * 0.6
        return np.tanh(2.0 * (sub + thump)).astype(np.float32)

    def riser(self, length: float) -> np.ndarray:
        """White noise opening up and a pitch sweep climbing, over `length` seconds."""
        n = _n(length)
        out = np.zeros(n, np.float32)
        chunks = 24
        size = n // chunks + 1
        hop = size // 2
        win = np.hanning(size * 2).astype(np.float32)
        nz = self.noise(n + size * 2)
        for c in range(chunks * 2 + 2):
            i = c * hop
            if i >= n:
                break
            fc = 300 * 2 ** (6.0 * min(1.0, i / n))
            seg = _lp(nz[i:i + size * 2], fc) * win
            m = min(len(seg), n - i)
            out[i:i + m] += seg[:m] * 0.5
        t = _t(n)
        x = t / max(1e-3, length)
        sweep = np.sin(2 * np.pi * np.cumsum(180 * 2 ** (2.6 * x)) / SR) * 0.25
        return ((out + sweep) * x ** 2.2).astype(np.float32)

    def crackle(self, n: int) -> np.ndarray:
        spikes = np.zeros(n, np.float32)
        idx = self.rng.integers(0, n, size=int(n / SR * 28))
        spikes[idx] = self.rng.uniform(-1, 1, size=len(idx)) ** 3
        hiss = _lp(self.noise(n), 5000) * 0.012
        return (_bp(spikes, 800, 7000) * 0.5 + hiss).astype(np.float32)


def _supersaw(notes, length: float, voices: int = 5, spread: float = 0.16, rng=None,
              attack: float = 0.02, release: float = 0.08) -> np.ndarray:
    n = _n(length)
    out = np.zeros((n, 2), np.float32)
    rng = rng or np.random.default_rng(5)
    for note in notes:
        for v in range(voices):
            det = (v - (voices - 1) / 2) / max(1, (voices - 1) / 2) * spread
            s = _saw(_hz(note + det), n, float(rng.random()))
            pan = (v / max(1, voices - 1)) * 1.6 - 0.8
            a = (pan + 1) * np.pi / 4
            out[:, 0] += s * np.cos(a)
            out[:, 1] += s * np.sin(a)
    out /= max(1, len(notes) * voices) ** 0.5 * 2.2
    out *= _env(n, attack, 0.0, release)[:, None]
    return out


def _pluck(note: float, length: float = 0.35, bright: float = 1.0) -> np.ndarray:
    t = _t(_n(length))
    f = _hz(note)
    s = np.zeros(len(t), np.float32)
    for h in range(1, 11):
        if f * h > 15000:
            break
        s += np.sin(2 * np.pi * f * h * t + h * 0.7) / h * np.exp(-t * (7 + h * 5 / bright))
    return (s * _env(len(t), 0.002, 0.0, 0.03) * 0.8).astype(np.float32)


def _ep(note: float, length: float) -> np.ndarray:
    """Electric piano: two-operator FM with a soft bell on the attack."""
    t = _t(_n(length))
    f = _hz(note)
    index = 1.4 * np.exp(-t * 3.5) + 0.15
    s = np.sin(2 * np.pi * f * t + index * np.sin(2 * np.pi * f * t))
    s += 0.18 * np.sin(2 * np.pi * f * 4 * t) * np.exp(-t * 9)
    s *= 1 + 0.08 * np.sin(2 * np.pi * 4.5 * t)
    return (s * _env(len(t), 0.004, 1.6, 0.12) * 0.5).astype(np.float32)


def _bass_saw(note: float, length: float, cutoff: float = 1100) -> np.ndarray:
    n = _n(length)
    s = _saw(_hz(note), n) * 0.6 + np.sin(2 * np.pi * _hz(note) * _t(n)) * 0.6
    return (_lp(s, cutoff) * _env(n, 0.003, 4.0, 0.03)).astype(np.float32)


def _sub(note: float, length: float) -> np.ndarray:
    t = _t(_n(length))
    s = np.sin(2 * np.pi * _hz(note) * t) + 0.12 * np.sin(4 * np.pi * _hz(note) * t)
    return (s * _env(len(t), 0.02, 0.6, 0.12) * 0.8).astype(np.float32)


def _808(note: float, length: float, glide_from: float | None = None) -> np.ndarray:
    t = _t(_n(length))
    f = np.full(len(t), _hz(note), np.float32)
    if glide_from is not None:
        f = _hz(note) + (_hz(glide_from) - _hz(note)) * np.exp(-t * 14)
    ph = 2 * np.pi * np.cumsum(f) / SR
    s = np.sin(ph) + 0.2 * np.sin(2 * ph)
    s = np.tanh(2.6 * s) / np.tanh(2.6)
    return (s * _env(len(t), 0.004, 1.1, 0.04) * 0.75).astype(np.float32)


def _cowbell(note: float, length: float = 0.28) -> np.ndarray:
    t = _t(_n(length))
    f1 = _hz(note)
    s = np.zeros(len(t), np.float32)
    for f in (f1, f1 * 1.48):
        for h, a in ((1, 1.0), (3, 0.33), (5, 0.18)):
            s += a * np.sin(2 * np.pi * f * h * t)
    s = _bp(s, 500, 4500)
    env = np.exp(-t * 26) * 0.7 + np.exp(-t * 7) * 0.3
    return (np.tanh(1.5 * s * env) * 0.6).astype(np.float32)


def _sidechain(n: int, kicks: list[float], depth: float = 0.7, release: float = 0.21) -> np.ndarray:
    g = np.ones(n, np.float32)
    L = _n(release)
    shape = (1 - depth * (1 - np.linspace(0, 1, L)) ** 2).astype(np.float32)
    a = _n(0.004)
    shape[:a] = np.linspace(1, shape[a], a)  # 4 ms attack: no click
    for t in kicks:
        i = int(t * SR)
        if 0 <= i < n:
            m = min(L, n - i)
            g[i:i + m] = np.minimum(g[i:i + m], shape[:m])
    return g


def _reverb(x: np.ndarray, decay: float = 1.8, damp: float = 6500, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n_ir = _n(decay)
    t = _t(n_ir)
    ir = rng.standard_normal((n_ir, 2)).astype(np.float32) * np.exp(-t * 6.9 / decay)[:, None]
    ir = _lp(ir, damp)
    ir[: _n(0.018)] = 0  # pre-delay keeps the dry hit clear
    ir /= np.sqrt((ir ** 2).sum(axis=0, keepdims=True)) + 1e-9
    size = 1 << (len(x) + n_ir - 1).bit_length()
    out = np.fft.irfft(np.fft.rfft(x, n=size, axis=0) * np.fft.rfft(ir, n=size, axis=0), n=size, axis=0)
    return out[: len(x)].astype(np.float32)


def _master(m: _Mix, depth: float = 0.7, wet: float = 0.35, lowpass: float | None = None,
            decay: float = 1.8, drive: float = 1.4) -> np.ndarray:
    out = m.dry + m.pump * _sidechain(len(m.dry), m.kicks, depth)[:, None] + _reverb(m.send, decay) * wet
    if lowpass:
        out = _lp(out, lowpass)
    out = _hp(out, 28)
    out /= np.max(np.abs(out)) or 1.0
    out = np.tanh(drive * out) / np.tanh(drive)  # glue + loudness, peaks rounded off
    return (out / (np.max(np.abs(out)) or 1.0) * 0.89).astype(np.float32)


# ------------------------------------------------------------------ arrangements
def _build(m: _Mix, kit: _Kit, t0: float, bar: float, beat: float, snare_gain: float = 0.5,
           riser_gain: float = 0.5) -> None:
    """One-bar build into the drop: a riser and a snare roll that speeds up."""
    m.add(kit.riser(bar), t0, riser_gain, send=0.3)
    hits = [k * beat / 2 for k in range(4)] + [2 * beat + k * beat / 4 for k in range(4)] + \
           [3 * beat + k * beat / 8 for k in range(8)]
    for i, h in enumerate(hits):
        m.add(kit.snare(length=0.16), t0 + h, snare_gain * (0.25 + 0.75 * i / len(hits)), send=0.25)


def _drop_hit(m: _Mix, kit: _Kit, t: float, gain: float = 0.9) -> None:
    m.add(kit.boom(), t, gain)
    m.add(kit.crash(), t, 0.35 * gain, send=0.4)


def _song_upbeat(cfg: dict) -> np.ndarray:
    beat = 60 / cfg["bpm"]
    bar = 4 * beat
    N = cfg["bars"]
    m = _Mix(_n(N * bar + 2.5))
    kit = _Kit(11)
    rng = np.random.default_rng(5)
    chords = [[57, 60, 64], [57, 60, 65], [55, 60, 64], [55, 59, 62]]  # Am  F  C  G
    roots = [45, 41, 48, 43]
    arp = [0, 1, 2, 1, 0, 2, 1, 2]
    kick, clap, ch, oh = kit.kick(), kit.clap(), kit.hat(), kit.hat(True)
    plucks = {}

    def pluck(note):
        if note not in plucks:
            plucks[note] = _pluck(note, 0.3)
        return plucks[note]
    for b in range(N):
        t0 = b * bar
        chord, root = chords[b % 4], roots[b % 4]
        pad = _supersaw(chord, bar * 1.02, rng=rng)
        if b < INTRO_BARS:
            m.add(_lp(pad, 650), t0, 0.55, send=0.4)
            for k in range(8):
                m.add(_lp(pluck(chord[arp[k]] + 12), 1200), t0 + k * beat / 2, 0.25, send=0.4)
            _build(m, kit, t0, bar, beat)
            continue
        if (b - INTRO_BARS) % 8 == 0:
            _drop_hit(m, kit, t0)
        fill = (b - INTRO_BARS) % 8 == 7
        m.add(_lp(pad, 5200), t0, 0.38, bus="pump", send=0.25)
        bass = _bass_saw(root, beat * 0.42)
        for k in range(4):
            tb = t0 + k * beat
            if not (fill and k == 3):
                m.add(kick, tb, 0.95)
                m.kicks.append(tb)
            if k in (1, 3):
                m.add(clap, tb, 0.42, send=0.3)
            m.add(oh, tb + beat / 2, 0.14, pan=0.25)
            for s in (1, 3):
                m.add(ch, tb + s * beat / 4, 0.09 + 0.03 * (s == 3), pan=-0.2)
            m.add(bass, tb + beat / 2, 0.5, bus="pump")
        if fill:
            for s in range(4):
                m.add(kit.snare(length=0.14), t0 + 3 * beat + s * beat / 4, 0.25 + 0.08 * s, send=0.3)
        lift = 1.0 if b >= INTRO_BARS + 8 else 0.75
        for k in range(16):
            note = chord[arp[k % 8]] + 12 + (12 if k % 8 == 6 and b >= INTRO_BARS + 8 else 0)
            m.add(pluck(note), t0 + k * beat / 4, 0.2 * lift, pan=0.3 * (1 if k % 2 else -1), bus="pump", send=0.35)
    return _master(m, depth=0.72, wet=0.32)


def _song_hype(cfg: dict) -> np.ndarray:
    beat = 60 / cfg["bpm"]
    bar = 4 * beat
    st = beat / 4
    N = cfg["bars"]
    m = _Mix(_n(N * bar + 2.5))
    kit = _Kit(23)
    rng = np.random.default_rng(9)
    chords = [[61, 64, 68], [57, 61, 64], [64, 68, 71], [59, 63, 66]]  # C#m  A  E  B
    roots = [37, 33, 40, 35]
    motif = [([0, 3, 6, 8, 11, 14], [73, 76, 73, 80, 78, 76]),
             ([0, 3, 6, 8, 10, 12, 14], [73, 76, 78, 80, 83, 80, 78])]
    kick, clap, ch = kit.kick(low=44, length=0.35, drive=3.0), kit.clap(0.4), kit.hat()
    bells = {nt: _cowbell(nt) for _, ns in motif for nt in ns}
    for b in range(N):
        t0 = b * bar
        chord, root = chords[b % 4], roots[b % 4]
        steps, notes = motif[b % 2]
        pad = _supersaw([c - 12 for c in chord], bar * 1.02, rng=rng, spread=0.12)
        if b < INTRO_BARS:
            for s, nt in zip(steps, notes):
                m.add(_lp(bells[nt], 1100), t0 + s * st, 0.5, send=0.4)
            m.add(_lp(pad, 500), t0, 0.5)
            _build(m, kit, t0, bar, beat, snare_gain=0.45)
            continue
        if (b - INTRO_BARS) % 8 == 0:
            _drop_hit(m, kit, t0, 1.0)
        m.add(_lp(pad, 1800), t0, 0.28, bus="pump", send=0.2)
        for s, nt in zip(steps, notes):
            m.add(bells[nt], t0 + s * st, 0.42, pan=0.15, send=0.22)
        kicks = [0, 7, 10] + ([14] if b % 2 else [])
        for i, s in enumerate(kicks):
            tk = t0 + s * st
            m.add(kick, tk, 0.9)
            m.kicks.append(tk)
            nxt = kicks[i + 1] if i + 1 < len(kicks) else 16
            glide = root + 12 if (s == 10 and b % 2 == 0) else None
            m.add(_808(root, (nxt - s) * st + 0.05, glide), tk, 0.85)
        m.add(clap, t0 + 2 * beat, 0.55, send=0.35)
        m.add(kit.snare(tone=200, length=0.22), t0 + 2 * beat, 0.3)
        for s in range(0, 16, 2):
            if b % 2 and s >= 12:
                continue
            m.add(ch, t0 + s * st, 0.12 if s % 4 else 0.16, pan=-0.25)
        if b % 2:  # triplet hat roll into the next bar
            for k in range(6):
                m.add(ch, t0 + 3 * beat + k * beat / 6, 0.09 + 0.012 * k, pan=-0.25)
    return _master(m, depth=0.45, wet=0.28, drive=1.7)


def _song_chill(cfg: dict) -> np.ndarray:
    beat = 60 / cfg["bpm"]
    bar = 4 * beat
    N = cfg["bars"]
    total = _n(N * bar + 2.5)
    m = _Mix(total)
    kit = _Kit(31)
    chords = [[53, 57, 60, 64], [53, 59, 62, 64], [52, 55, 59, 62], [55, 59, 60, 64]]  # Dm9 G13 Cmaj9 Am9
    roots = [38, 43, 36, 45]
    swing = beat * 0.09
    kick = kit.kick(low=50, length=0.32, drive=1.5)
    snare = _lp(kit.snare(tone=210, length=0.25, snap=0.8), 5200)
    hat = _lp(kit.hat(), 9000)
    m.add(kit.crackle(total), 0.0, 0.8)
    keys = {}
    for b in range(N):
        t0 = b * bar
        chord, root = chords[b % 4], roots[b % 4]
        for at, ln in ((0.0, 1.6), (1.75, 1.0), (3.0, 1.2)):
            for j, nt in enumerate(chord):
                key = (nt, ln)
                if key not in keys:
                    keys[key] = _ep(nt, ln * beat + 0.3)
                sig = _lp(keys[key], 700) if b < INTRO_BARS else keys[key]
                m.add(sig, t0 + at * beat + j * 0.012, 0.28, pan=(j - 1.5) * 0.2, send=0.3)
        if b < INTRO_BARS:
            m.add(kit.riser(bar), t0, 0.18, send=0.3)
            continue
        for at in ([0, 2.5] + ([3.75] if b % 2 else [])):
            m.add(kick, t0 + at * beat, 0.8 if at != 3.75 else 0.45)
            m.kicks.append(t0 + at * beat)
        for at in (1, 3):
            m.add(snare, t0 + at * beat, 0.45, send=0.25)
        for k in range(8):
            m.add(hat, t0 + k * beat / 2 + (swing if k % 2 else 0), 0.08 if k % 2 else 0.11, pan=0.2)
        m.add(_sub(root, 2 * beat), t0, 0.55)
        m.add(_sub(root + 7, 1.4 * beat), t0 + 2.5 * beat, 0.4)
    return _master(m, depth=0.25, wet=0.38, lowpass=6500, decay=2.2, drive=1.2)


def _song_cinematic(cfg: dict) -> np.ndarray:
    beat = 60 / cfg["bpm"]
    bar = 4 * beat
    st = beat / 4
    N = cfg["bars"]
    m = _Mix(_n(N * bar + 2.5))
    kit = _Kit(41)
    rng = np.random.default_rng(13)
    chords = [[50, 57, 62, 65], [46, 53, 58, 62], [45, 53, 57, 60], [48, 55, 60, 64]]  # Dm Bb F C
    roots = [38, 34, 41, 36]
    toms = {f: kit.tom(f) for f in (82, 92, 98, 110)}
    big_kick, big_clap = kit.kick(low=42, length=0.6, drive=2.6), kit.clap(0.5)
    for b in range(N):
        t0 = b * bar
        chord, root = chords[b % 4], roots[b % 4]
        strings = _lp(_supersaw(chord, bar * 1.05, voices=6, spread=0.12, rng=rng, attack=0.35, release=0.3), 1800)
        if b < INTRO_BARS:
            swell = strings * np.linspace(0.1, 1, len(strings), dtype=np.float32)[:, None] ** 2
            m.add(swell, t0, 0.6, send=0.5)
            for k in range(16):
                m.add(kit.tom(95 + k * 2), t0 + k * st, 0.12 + 0.45 * k / 15, send=0.3)
            m.add(kit.riser(bar), t0, 0.45, send=0.35)
            continue
        high = _lp(_supersaw([c + 12 for c in chord[1:]], bar * 1.05, voices=4, spread=0.08, rng=rng,
                             attack=0.5, release=0.3), 3200)
        if (b - INTRO_BARS) % 4 == 0:
            _drop_hit(m, kit, t0, 1.0)
        m.add(strings, t0, 0.42, send=0.5)
        m.add(high, t0, 0.22 if b >= INTRO_BARS + 4 else 0.12, send=0.6)
        pulse = _bass_saw(root + 12, beat * 0.3, cutoff=1400)
        for k in range(8):
            accent = 1.0 if k % 4 == 0 else (0.75 if k % 2 == 0 else 0.55)
            m.add(pulse, t0 + k * beat / 2, 0.38 * accent)
        for s, f in ((0, 82), (3, 98), (6, 82), (10, 110), (12, 92), (14, 82)):
            m.add(toms[f], t0 + s * st, 0.55 if s in (0, 10) else 0.4, send=0.35)
        m.add(big_kick, t0, 0.8)
        m.add(big_clap, t0 + 2 * beat, 0.45, send=0.7)
        m.add(_sub(root, bar), t0, 0.35)
    return _master(m, depth=0.0, wet=0.5, decay=2.8, drive=1.5)


_SONGS = {"upbeat": _song_upbeat, "hype": _song_hype, "chill": _song_chill, "cinematic": _song_cinematic}


def synth(mood: str) -> np.ndarray:
    """Render a built-in bed to stereo float32 at 44.1 kHz."""
    mood = mood if mood in MOODS else "upbeat"
    return _SONGS[mood](MOODS[mood])


# ------------------------------------------------------------------ files
def _bed_path(name: str) -> Path:
    return MUSIC_DIR / f"{name}.{VERSION}.m4a"


def ensure_track(name: str) -> Path:
    """Path to a music bed. Built-in beds are generated the first time they're needed, together
    with their exact beat map; any other name is a file someone put in assets/music."""
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    if name in MOODS:
        out = _bed_path(name)
        if out.exists():
            return out
        tag = uuid.uuid4().hex[:8]  # several renders may create the same bed at once: build privately, then swap in
        wav = MUSIC_DIR / f".{name}.{tag}.wav"
        tmp = MUSIC_DIR / f".{name}.{tag}.m4a"
        data = (np.clip(synth(name), -1, 1) * 32767).astype(np.int16)
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(data.tobytes())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "192k", str(tmp)],
                       check=True)
        wav.unlink(missing_ok=True)
        side = out.with_suffix(out.suffix + ".beats.json")
        stmp = MUSIC_DIR / f".{name}.{tag}.json"
        stmp.write_text(json.dumps(beat_map(name)))
        os.replace(stmp, side)
        os.replace(tmp, out)
        return out
    for ext in (".m4a", ".mp3", ".wav"):
        p = MUSIC_DIR / f"{name}{ext}"
        if p.exists():
            return p
    return ensure_track("upbeat")


def list_tracks() -> list[dict]:
    names = set(MOODS)
    if MUSIC_DIR.exists():  # files someone added (not our generated beds or their caches)
        names |= {p.stem for p in MUSIC_DIR.glob("*") if p.suffix in (".m4a", ".mp3", ".wav")
                  and not p.name.startswith(".") and "." not in p.stem}
    order = list(MOODS) + sorted(names - set(MOODS))
    return [{"id": n, "label": MOODS.get(n, {}).get("label", n.replace("_", " ").title())} for n in order]
