"""Renderer: plan -> finished MP4.

Video: frames are decoded per kept segment, reframed + zoomed with one sub-pixel affine
warp (no jitter), colour-corrected with a LUT, blended for transitions, then piped to
FFmpeg which burns captions, adds the logo and fades, and encodes H.264.
Audio: FFmpeg cuts the voice to the same segments (with micro-fades so cuts never click),
mixes and ducks the music, then two-pass loudness normalises to the platform target.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import captions as cap
from . import fx
from .config import FONTS_DIR, PLATFORMS, RESOLUTIONS, WORK_AUDIO_RATE, WORK_FPS
from .media import MediaError, probe, run
from .music import ensure_track
from .planner import Plan, face_curve, montage_curves, src_time_curve, zoom_curve

Progress = Callable[[str, float], None]


# ------------------------------------------------------------------ colour
def color_lut(stats: dict, color: dict) -> np.ndarray | None:
    """Per-channel LUT: auto white balance + exposure (from measured stats) and warmth."""
    x = np.arange(256, dtype=np.float32)
    lut = np.stack([x, x, x], axis=1)  # B, G, R
    changed = False
    if color.get("auto") and stats:
        black = min(max(stats.get("black", 0), 0), 28)
        white = max(min(stats.get("white", 255), 255), 200)
        lv = np.clip((x - black) / max(1, white - black), 0, 1)
        med = (min(max(stats.get("median", 128), 1), 254) - black) / max(1, white - black)
        med = min(max(med, 0.05), 0.95)
        # gamma that pulls the mid-tones toward a healthy ~0.47, but gently
        gamma = float(np.clip(np.log(0.47) / np.log(med), 0.7, 1.35)) if abs(med - 0.47) > 0.06 else 1.0
        lv = lv ** gamma
        lut = np.stack([lv * 255] * 3, axis=1)
        if all(k in stats for k in ("mean_b", "mean_g", "mean_r")):
            m = np.array([stats["mean_b"], stats["mean_g"], stats["mean_r"]], np.float32)
            gains = np.clip(m.mean() / np.maximum(m, 1), 0.88, 1.12)
            gains = 1 + (gains - 1) * 0.75  # keep some of the scene's character
            lut = lut * gains[None, :]
        changed = True
    w = float(color.get("warmth") or 0)
    if abs(w) > 1e-3:
        lut = lut * np.array([1 - 0.08 * w, 1 + 0.01 * w, 1 + 0.08 * w], np.float32)[None, :]
        changed = True
    if not changed:
        return None
    return np.clip(lut, 0, 255).astype(np.uint8).reshape(256, 1, 3)


def _eq_filter(color: dict) -> str | None:
    b, c, s = color.get("brightness", 0), color.get("contrast", 1), color.get("saturation", 1)
    if abs(b) < 1e-3 and abs(c - 1) < 1e-3 and abs(s - 1) < 1e-3:
        return None
    return f"eq=brightness={b:.3f}:contrast={c:.3f}:saturation={s:.3f}"


# ------------------------------------------------------------------ video
class _SegmentReader:
    """Decodes one source range sequentially (frame-exact thanks to the short-GOP working file)."""

    def __init__(self, master: Path, start: float, dur: float, w: int, h: int):
        self.size = w * h * 3
        self.w, self.h = w, h
        self.proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}", "-i", str(master), "-t", f"{dur + 0.2:.3f}",
             "-an", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.idx = -1
        self.frame = None

    def get(self, i: int) -> np.ndarray:
        while self.idx < i:
            buf = self.proc.stdout.read(self.size)
            if len(buf) < self.size:
                break
            self.frame = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
            self.idx += 1
        if self.frame is None:
            self.frame = np.zeros((self.h, self.w, 3), np.uint8)
        return self.frame

    def read_all(self) -> list[np.ndarray]:
        out = []
        while True:
            buf = self.proc.stdout.read(self.size)
            if len(buf) < self.size:
                break
            out.append(np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3))
        return out or [np.zeros((self.h, self.w, 3), np.uint8)]

    def close(self):
        try:
            self.proc.stdout.close()
        finally:
            self.proc.kill()
            self.proc.wait()


def _face_boxes_at(analysis: dict, t: float) -> list:
    fb = analysis.get("face_boxes") or []
    if not fb:
        f = analysis.get("faces") or []
        if not f:
            return []
        near = min(f, key=lambda x: abs(x["t"] - t))
        return [[near["x"], near["y"], near["w"], near["h"]]] if abs(near["t"] - t) < 0.6 else []
    near = min(fb, key=lambda x: abs(x["t"] - t))
    return near["boxes"] if abs(near["t"] - t) < 0.6 else []


def _detect_box(frame: np.ndarray) -> list[float]:
    """Where the picture is inside black padding (older projects were padded with black)."""
    h, w = frame.shape[:2]
    lum = frame.max(axis=2)
    rows = np.where(lum.max(axis=1) > 24)[0]
    cols = np.where(lum.max(axis=0) > 24)[0]
    if rows.size < h * 0.1 or cols.size < w * 0.1:
        return [0.0, 0.0, 1.0, 1.0]
    return [cols[0] / w, rows[0] / h, (cols[-1] + 1) / w, (rows[-1] + 1) / h]


def video_frames(master: Path, plan: Plan, edl: dict, analysis: dict, W: int, H: int,
                 progress: Progress | None = None, extras: dict | None = None):
    extras = extras or {}
    info = probe(master)
    SW, SH = info["width"], info["height"]
    fps = WORK_FPS
    n = max(1, int(round(plan.duration * fps)))
    zoom = zoom_curve(edl, plan, fps)
    fx_, fy_ = face_curve(analysis, plan, fps)
    src_t, _ = src_time_curve(plan, fps)
    mont = montage_curves(plan, fps) if plan.montage else None
    has_face = bool(analysis.get("faces"))
    reframe = edl["reframe"]["enabled"] and edl["reframe"]["mode"] == "face" and has_face
    lut = color_lut(analysis.get("color") or {}, edl["color"])
    A = W / H
    if SW / SH > A:
        bh, bw = SH, SH * A
    else:
        bw, bh = SW, SW / A
    interp = cv2.INTER_CUBIC if edl["export"]["quality"] == "high" else cv2.INTER_LINEAR
    rot = float(edl.get("rotate") or 0.0)
    rot_zoom = 1 + abs(np.radians(rot)) * (1.0 + max(A, 1 / A) * 0.5)  # hide the corners a rotation exposes

    tr = edl["transitions"]
    kind, tdur = tr["between_cuts"], tr["duration"]
    m = max(1, int(round(tdur * fps)))
    if kind in ("zoom", "whip", "slide", "spin", "glitch"):
        m = max(m, int(0.28 * fps))
    dip_color = 255 if kind == "dip_white" else 0

    bg = edl.get("background") or {}
    # background segmentation is the slowest effect: drafts leave it to the full render
    segmenter = fx.Segmenter() if bg.get("mode") in ("blur", "color") and not extras.get("draft") else None
    blur_faces = (edl.get("privacy") or {}).get("blur_faces")
    chroma = edl.get("chroma") or {}
    pb = edl.get("progress_bar") or {}
    safe = PLATFORMS[edl["format"]["platform"]]["safe"]
    emojis = extras.get("emojis") or []
    # emojis sit just above the captions (between the chin and the text), never on the face
    emoji_y = (1 - safe["bottom"] - 0.10 - 0.11) if H > W else 0.62
    overlays = []
    for ov in edl.get("overlays") or []:
        img = (extras.get("overlay_images") or {}).get(ov["asset"])
        o = plan.src_to_out(ov["at"])
        if img is not None and o is not None:
            overlays.append((o, min(plan.duration, o + ov["duration"]), ov, img))

    prev_last = None
    white = None
    try:
        for si, seg in enumerate(plan.segments):
            k0 = int(round(seg.out_start * fps))
            k1 = min(n, int(round(seg.out_end * fps))) if si < len(plan.segments) - 1 else n
            if k1 <= k0:
                continue
            box = seg.box
            # montages only transition on bar lines, and briefly (a shot can be half a second)
            nxt = plan.segments[si + 1] if si + 1 < len(plan.segments) else None
            trans_in = not plan.montage or seg.trans
            trans_out = not plan.montage or (nxt is not None and nxt.trans)
            mm = min(m, max(1, int(0.22 * fps)), max(1, (k1 - k0) // 3)) if plan.montage else m
            if seg.kind == "freeze":
                reader = _SegmentReader(master, seg.src_start, 0.1, SW, SH)
                frames = [reader.get(0).copy()]
            elif seg.kind == "reverse":
                reader = _SegmentReader(master, seg.src_start, seg.src_dur, SW, SH)
                frames = reader.read_all()
            else:
                reader = _SegmentReader(master, seg.src_start, seg.src_dur, SW, SH)
                frames = None
            try:
                for k in range(k0, k1):
                    off = (k / fps - seg.out_start) * seg.speed
                    if seg.kind == "freeze":
                        src = frames[0]
                    elif seg.kind == "reverse":
                        src = frames[max(0, len(frames) - 1 - int(off * fps + 1e-4))]
                    else:
                        src = reader.get(max(0, int(off * fps + 1e-4)))
                    if blur_faces:
                        src = src.copy()
                        fx.blur_boxes(src, _face_boxes_at(analysis, float(src_t[k])))
                    z = float(zoom[k]) * rot_zoom
                    ww, wh = bw / z, bh / z
                    if mont is not None:
                        # cover the shot's own picture (never the fill around it), then move inside it
                        if box is None:
                            box = _detect_box(src)
                        x0, y0, x1, y1 = box[0] * SW, box[1] * SH, box[2] * SW, box[3] * SH
                        cw, ch = max(8.0, x1 - x0), max(8.0, y1 - y0)
                        shake = abs(float(mont["sx"][k])) + abs(float(mont["sy"][k]))
                        z = max(1.0, bw / cw, bh / ch) * z * (1 + 2 * shake)
                        ww, wh = bw / z, bh / z
                        cx = (x0 + x1) / 2 + float(mont["px"][k]) * max(0.0, (cw - ww) / 2)
                        cy = (y0 + y1) / 2 + float(mont["py"][k]) * max(0.0, (ch - wh) / 2)
                        cx = min(max(cx, x0 + ww / 2), x1 - ww / 2)
                        cy = min(max(cy, y0 + wh / 2), y1 - wh / 2)
                    elif reframe:
                        cx = fx_[k] * SW
                        cy = fy_[k] * SH + 0.10 * wh  # face sits ~40% from the top: natural headroom
                    elif has_face and z > 1.001:
                        tt = 1 - 1 / z
                        cx = SW / 2 + (fx_[k] * SW - SW / 2) * tt
                        cy = SH / 2 + (fy_[k] * SH - SH / 2) * tt
                    else:
                        cx, cy = SW / 2, SH / 2
                    cx = min(max(cx, ww / 2), SW - ww / 2)
                    cy = min(max(cy, wh / 2), SH - wh / 2)
                    s = W / ww
                    M = np.array([[s, 0, W / 2 - s * cx], [0, s, H / 2 - s * cy]], np.float64)
                    if mont is not None:
                        M[0, 2] += float(mont["sx"][k]) * W
                        M[1, 2] += float(mont["sy"][k]) * H
                    if abs(rot) > 1e-3:
                        R = np.vstack([cv2.getRotationMatrix2D((cx, cy), -rot, 1.0), [0, 0, 1]])
                        M = M @ R
                    out = cv2.warpAffine(src, M.astype(np.float32), (W, H), flags=interp, borderMode=cv2.BORDER_REPLICATE)
                    if lut is not None:
                        out = cv2.LUT(out, lut)
                    if chroma.get("enabled"):
                        out = fx.chroma_key(out, chroma.get("color", "#00FF00"), chroma["similarity"], chroma["replace"],
                                            bg.get("color", "#14171C"))
                    if segmenter is not None and _face_boxes_at(analysis, float(src_t[k])) and not any(
                            a <= src_t[k] <= b for a, b in plan.image_spans):
                        # only shots with a person: photos and empty b-roll keep their own background
                        out = fx.apply_background(out, segmenter.mask(out), bg["mode"], bg.get("color"), bg.get("blur", 31))
                    if mont is not None and mont["flash"][k] > 0.01:
                        if white is None:
                            white = np.full_like(out, 255)
                        f = float(min(1.0, mont["flash"][k]))
                        out = cv2.addWeighted(out, 1 - f, white, f, 0)
                    # transitions at jump cuts
                    if si > 0 and prev_last is not None and trans_in and k - k0 < mm and \
                            kind not in ("cut", "dip_black", "dip_white"):
                        p = (k - k0 + 1) / (mm + 1)
                        out = cv2.addWeighted(prev_last, 1 - p, out, p, 0) if kind == "crossfade" else \
                            fx.transition(kind, prev_last, out, p)
                    elif kind in ("dip_black", "dip_white"):
                        half = max(1, mm // 2)
                        f = 0.0
                        if si > 0 and trans_in and k - k0 < half:
                            f = 1 - (k - k0 + 1) / (half + 1)
                        if si < len(plan.segments) - 1 and trans_out and k1 - k <= half:
                            f = max(f, 1 - (k1 - k) / (half + 1))
                        if f > 0:
                            out = cv2.addWeighted(out, 1 - f, np.full_like(out, dip_color), f, 0)
                    if k == k1 - 1:
                        prev_last = out.copy()
                    # graphics on top
                    t = k / fps
                    if overlays or emojis or pb.get("enabled"):
                        out = out.copy() if not out.flags.writeable else out
                    for a, b, ov, img in overlays:
                        if a <= t < b:
                            fx.draw_overlay(out, img, ov, t - a, b - a)
                    for ev in emojis:
                        if ev["t"] <= t < ev["end"]:
                            fx.draw_emoji(out, ev, t, emoji_y)
                    if pb.get("enabled"):
                        fx.progress_bar(out, t / max(0.01, plan.duration), pb.get("color", "#FFE600"), pb["position"], safe["top"])
                    yield out
                    if progress and k % 15 == 0:
                        progress("render", k / n)
            finally:
                reader.close()
    finally:
        if segmenter is not None:
            segmenter.close()


# ------------------------------------------------------------------ audio
DEFAULT_BLEEP = {"fuck", "fucking", "fucked", "shit", "shitty", "bitch", "asshole", "bullshit", "damn", "dick",
                 "motherfucker", "cunt", "bastard", "crap", "piss"}


def bleep_ranges(plan: Plan, words_list: list[str] | None) -> list[tuple[float, float]]:
    import re as _re
    targets = {w.lower() for w in words_list} if words_list else DEFAULT_BLEEP
    out = []
    for w in plan.words:
        t = _re.sub(r"[^a-z']", "", w["text"].lower())
        if t in targets or any(t.startswith(x) and len(x) > 3 for x in targets if x in ("fuck", "shit")):
            out.append((max(0.0, w["out_start"] - 0.02), w["out_end"] + 0.02))
    return out


def sfx_events(plan: Plan, edl: dict, emojis: list[dict]) -> list[tuple[float, str, float]]:
    """(output time, sound, volume)"""
    ev = []
    kind = edl["transitions"]["between_cuts"]
    if kind in ("zoom", "whip", "slide", "spin", "glitch"):
        for s in plan.segments[1:]:
            if not plan.montage or s.trans:
                ev.append((max(0.0, s.out_start - 0.18), "whoosh", 0.5))
    for s in plan.segments:
        if s.kind == "freeze" and not plan.montage:
            ev.append((s.out_start, "impact", 0.5))
    for e in emojis:
        ev.append((e["t"], "pop", 0.45))
    if (edl.get("title") or {}).get("enabled"):
        ev.append((0.0, "impact", 0.55))
    if (edl.get("cta") or {}).get("enabled"):
        ev.append((max(0.0, plan.duration - edl["cta"]["duration"]), "ding", 0.45))
    ev.sort()
    thinned, last = [], -9.0
    for t, name, vol in ev:  # never machine-gun sounds
        if t - last >= 0.35:
            thinned.append((t, name, vol))
            last = t
    return thinned[:40]


def render_audio(master: Path, plan: Plan, edl: dict, workdir: Path, music_path: Path | None,
                 emojis: list[dict] | None = None, music_info: dict | None = None, draft: bool = False) -> Path:
    D = plan.duration
    parts, labels = [], []
    L = float(edl["cuts"].get("jcut") or 0.0)
    segs = plan.segments
    for i, s in enumerate(segs):
        if s.kind == "freeze":
            parts.append(f"aevalsrc=0:d={s.hold:.4f}:s={WORK_AUDIO_RATE}:c=stereo[s{i}]")
            labels.append(f"[s{i}]")
            continue
        a0, a1 = s.src_start, s.src_end
        if L and s.kind == "normal" and abs(s.speed - 1) < 1e-6:
            # J/L cut: shift this segment's audio window; total length is unchanged
            if i > 0 and segs[i - 1].kind == "normal":
                a0 -= L
            if i < len(segs) - 1 and segs[i + 1].kind == "normal":
                a1 -= L
            a0 = max(0.0, a0)
        d = max(0.02, (a1 - a0))
        fd = min(0.012, d / 4)
        chain = f"[0:a]atrim=start={a0:.4f}:end={a1:.4f},asetpts=PTS-STARTPTS"
        if s.kind == "reverse":
            chain += ",areverse"
        if abs(s.speed - 1) > 1e-3:
            chain += f",atempo={s.speed:.4f}"
        od = d / s.speed
        chain += f",afade=t=in:d={fd:.4f},afade=t=out:st={max(0, od - fd):.4f}:d={fd:.4f}[s{i}]"
        parts.append(chain)
        labels.append(f"[s{i}]")
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[cat]"
    au = edl["audio"]
    post = []
    vv = au["voice_volume"]
    if abs(vv - 1) > 1e-3:
        post.append(f"volume={vv:.3f}")
    if au.get("enhance"):
        # noise floor removal, rumble cut, de-ess, presence lift, firmer compression
        post.append("afftdn=nr=14:nf=-38:tn=1,highpass=f=85,deesser=i=0.35,"
                    "equalizer=f=3200:t=q:w=1.2:g=2.5,equalizer=f=250:t=q:w=1:g=-2,"
                    "acompressor=threshold=0.09:ratio=3.5:attack=6:release=180:makeup=1.8")
    else:
        post.append("highpass=f=70,acompressor=threshold=0.12:ratio=2.5:attack=8:release=200:makeup=1.4")
    bleeps = bleep_ranges(plan, au.get("bleep_words")) if au.get("bleep") else []
    if bleeps:
        cond = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in bleeps)
        post.append(f"volume=volume=0:enable='{cond}'")
    graph += f";[cat]{','.join(post)},aresample={WORK_AUDIO_RATE},aformat=channel_layouts=stereo[voice0]"
    if bleeps:
        cond = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in bleeps)
        graph += (f";aevalsrc='0.22*sin(2*PI*1000*t)*({cond})':d={D:.3f}:s={WORK_AUDIO_RATE}:c=stereo[bp]"
                  ";[voice0][bp]amix=inputs=2:normalize=0:duration=first[voice]")
    else:
        graph += ";[voice0]anull[voice]"
    inputs = ["-i", str(master)]
    idx = 1
    mus = edl["music"]
    have_music = bool(music_path and mus["enabled"] and mus["volume"] > 0)
    if have_music:
        fo = min(mus["fade_out"], D / 2)
        loop_end = None
        if mus.get("fit_to_bars", True) and music_info and music_info.get("bars"):
            bars = [b for b in music_info["bars"] if b > 2.0]
            if bars and music_info.get("duration", 0) - bars[-1] > 0.5:
                loop_end = bars[-1]  # loop on the last full bar: the seam lands on the beat
        if loop_end:
            inputs += ["-i", str(music_path)]
            n_samp = int(loop_end * WORK_AUDIO_RATE)
            src = (f"[{idx}:a]aresample={WORK_AUDIO_RATE},atrim=0:{loop_end:.3f},asetpts=PTS-STARTPTS,"
                   f"aloop=loop=-1:size={n_samp}")
        else:
            inputs += ["-stream_loop", "-1", "-i", str(music_path)]
            src = f"[{idx}:a]aresample={WORK_AUDIO_RATE}"
        idx += 1
        graph += (f";{src},atrim=0:{D:.3f},asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,"
                  f"volume={mus['volume']:.3f},afade=t=in:d={min(mus['fade_in'], D / 2, 0.03 if plan.montage else 99):.3f},"
                  f"afade=t=out:st={max(0, D - fo):.3f}:d={fo:.3f}[mus]")
        if mus["duck"]:
            graph += (";[voice]asplit=2[v1][vsc];[mus][vsc]sidechaincompress=threshold=0.02:ratio=8:"
                      "attack=40:release=450:makeup=1[duck];[v1][duck]amix=inputs=2:normalize=0:duration=first[mix0]")
        else:
            graph += ";[voice][mus]amix=inputs=2:normalize=0:duration=first[mix0]"
    else:
        graph += ";[voice]anull[mix0]"
    events = sfx_events(plan, edl, emojis or []) if au.get("sfx") else []
    if events:
        packs = fx.ensure_sfx()
        lbl = []
        for j, (t, name, vol) in enumerate(events):
            inputs += ["-i", str(packs[name])]
            ms = int(t * 1000)
            graph += f";[{idx}:a]volume={vol:.2f},adelay={ms}|{ms}[fx{j}]"
            lbl.append(f"[fx{j}]")
            idx += 1
        graph += f";[mix0]{''.join(lbl)}amix=inputs={len(lbl) + 1}:normalize=0:duration=first[mix]"
    else:
        graph += ";[mix0]anull[mix]"
    pre = workdir / "audio_pre.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[mix]",
         "-t", f"{D:.3f}", "-c:a", "pcm_s16le", str(pre)])
    out = workdir / "audio_final.wav"
    if not au["normalize"]:
        pre.replace(out)
        return out
    target = au["target_lufs"] or PLATFORMS[edl["format"]["platform"]]["lufs"]
    if draft:  # one pass is close enough for a preview; the HD render measures first
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(pre), "-af",
             f"loudnorm=I={target}:TP=-1.5:LRA=11,aresample={WORK_AUDIO_RATE}", "-c:a", "pcm_s16le", str(out)])
        pre.unlink(missing_ok=True)
        return out
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(pre), "-af",
                        f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    mm = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr, re.S)
    if mm:
        meas = json.loads(mm.group(0))
        af = (f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:"
              f"measured_LRA={meas['input_lra']}:measured_thresh={meas['input_thresh']}:"
              f"offset={meas['target_offset']}:linear=true,aresample={WORK_AUDIO_RATE}")
    else:
        af = f"loudnorm=I={target}:TP=-1.5:LRA=11,aresample={WORK_AUDIO_RATE}"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(pre), "-af", af, "-c:a", "pcm_s16le", str(out)])
    pre.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ logo
def _logo_filter(edl: dict, W: int, H: int, logo_index: int) -> tuple[str, str]:
    lg = edl["logo"]
    safe = PLATFORMS[edl["format"]["platform"]]["safe"]
    lw = int(W * lg["size"]) // 2 * 2
    mx = int(W * max(0.04, safe["left"] if "left" in lg["position"] else safe["right"]))
    my = int(H * max(0.03, safe["top"] if "top" in lg["position"] else safe["bottom"]))
    x = str(mx) if "left" in lg["position"] else f"W-w-{mx}"
    y = str(my) if "top" in lg["position"] else f"H-h-{my}"
    prep = f"[{logo_index}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={lg['opacity']:.2f}[lg]"
    return prep, f"overlay=x={x}:y={y}"


# ------------------------------------------------------------------ stabilization
def stabilized(master: Path, workdir: Path) -> Path:
    """Two-pass vidstab, cached next to the master."""
    out = master.with_name("master_stab.mp4")
    if out.exists():
        return out
    trf = workdir / "stab.trf"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(master), "-vf",
         f"vidstabdetect=shakiness=6:accuracy=12:result={trf}", "-f", "null", "-"])
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(master), "-vf",
         f"vidstabtransform=input={trf}:smoothing=18:zoom=4:optzoom=0,unsharp=5:5:0.6:3:3:0.3",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-g", str(WORK_FPS // 2), "-c:a", "copy", str(out)])
    return out


DRAFT_SHORT_SIDE = 540  # draft previews: 540x960 for vertical, 960x540 for landscape


def output_size(edl: dict) -> tuple[int, int]:
    preset = PLATFORMS[edl["format"]["platform"]]
    W, H = preset["width"], preset["height"]
    res = edl["export"].get("resolution")
    if res in RESOLUTIONS:
        f = RESOLUTIONS[res] / min(W, H)
        W, H = int(round(W * f / 2) * 2), int(round(H * f / 2) * 2)
    if edl["export"]["quality"] == "draft":
        f = min(1.0, DRAFT_SHORT_SIDE / min(W, H))
        W, H = int(W * f) // 2 * 2, int(H * f) // 2 * 2
    return W, H


# ------------------------------------------------------------------ main
def render(master: Path, plan: Plan, edl: dict, analysis: dict, out_path: Path, workdir: Path,
           logo_path: Path | None = None, progress: Progress | None = None,
           overlay_paths: dict[str, str] | None = None, draft: bool = False) -> dict:
    """draft=True: a quick preview. Same edit, smaller frame, fastest encode, one-pass loudness,
    and the two slow extras (stabilization, background segmentation) left for the full render."""
    workdir.mkdir(parents=True, exist_ok=True)
    W, H = output_size(edl)

    if progress:
        progress("audio", 0.0)
    music = ensure_track(edl["music"]["track"]) if edl["music"]["enabled"] else None
    if edl["music"]["enabled"] and edl["music"].get("asset_path"):
        music = Path(edl["music"]["asset_path"])
    music_info = fx.track_beats(music) if music is not None else None
    if music_info and music_info.get("beats"):
        loop = music_info["bars"][-1] if edl["music"].get("fit_to_bars", True) and music_info.get("bars") else music_info.get("duration") or 0
        beats = [b for b in music_info["beats"] if b < loop] if loop else music_info["beats"]
        if beats and loop:
            plan.beats = [b + k * loop for k in range(int(plan.duration // loop) + 1) for b in beats
                          if b + k * loop < plan.duration]
    emojis = []
    if (edl.get("emojis") or {}).get("enabled"):
        emojis = fx.pick_emojis(plan.words, (edl["emojis"].get("words") or None))
    # Audio renders in a background thread while the frames are drawn and encoded; the two are
    # joined at the end with a quick copy. Its FFmpeg work runs outside Python, so they overlap well.
    audio_box: dict = {}

    def _audio():
        try:
            audio_box["path"] = render_audio(master, plan, edl, workdir, music, emojis, music_info, draft)
        except BaseException as ex:  # re-raised on the main thread below
            audio_box["error"] = ex
    audio_thread = threading.Thread(target=_audio, name="cutroom-audio", daemon=True)
    audio_thread.start()

    video_src = stabilized(master, workdir) if edl.get("stabilize") and not draft else master
    overlay_images = {}
    for aid, pth in (overlay_paths or {}).items():
        img = cv2.imread(str(pth), cv2.IMREAD_UNCHANGED)
        if img is not None:
            if img.ndim == 2:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            overlay_images[aid] = img

    vf = []
    eq = _eq_filter(edl["color"])
    if eq:
        vf.append(eq)
    vf += fx.look_filters(edl)
    ass_file = None
    needs_ass = (edl["captions"]["enabled"] and edl["captions"]["burn_in"] and plan.words) or any(
        (edl.get(k) or {}).get("enabled") for k in ("title", "lower_third", "cta"))
    if needs_ass:
        fxc, fyc = face_curve(analysis, plan, WORK_FPS)
        info = probe(master)
        SW, SH = info["width"], info["height"]
        face_h = float(np.median([f["h"] for f in analysis.get("faces") or [{"h": 0.0}]]))
        A = W / H
        bh = SH if SW / SH > A else SW / A

        def face_fn(t: float):
            k = min(len(fyc) - 1, max(0, int(t * WORK_FPS)))
            if not analysis.get("faces"):
                return 0.0, 0.0
            return 0.40, face_h * SH / bh  # reframing keeps the face ~40% down the frame
        words = plan.words if edl["captions"]["enabled"] else []
        ass_file = workdir / "captions.ass"
        ass_file.write_text(cap.build_ass(edl, words, W, H, face_fn, plan.duration), encoding="utf-8")
        vf.append(f"ass={ass_file.name}:fontsdir={FONTS_DIR}")
    tr = edl["transitions"]
    D = plan.duration
    fades = []
    if tr["fade_in"]:
        fades.append(f"fade=t=in:st=0:d={min(0.35, D / 4):.3f}")
    if tr["fade_out"]:
        fades.append(f"fade=t=out:st={max(0, D - 0.45):.3f}:d={min(0.45, D / 4):.3f}")

    inputs = ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(WORK_FPS), "-i", "pipe:0"]
    use_logo = edl["logo"]["enabled"] and logo_path and Path(logo_path).exists()
    if use_logo:
        inputs += ["-i", str(logo_path)]
        prep, ov = _logo_filter(edl, W, H, 1)
        base = "[0:v]" + (",".join(vf) if vf else "null") + "[v1]"
        graph = f"{base};{prep};[v1][lg]{ov}" + ("," + ",".join(fades) if fades else "") + ",format=yuv420p[vout]"
    else:
        graph = "[0:v]" + ",".join(vf + fades + ["format=yuv420p"]) + "[vout]"
    crf, xpreset = ("20", "veryfast") if edl["export"]["quality"] == "high" else ("27", "ultrafast")
    video_only = workdir / "video_only.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[vout]", "-an",
           "-c:v", "libx264", "-preset", xpreset, "-crf", crf, "-profile:v", "high", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-t", f"{D:.3f}", str(video_only)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(workdir))
    try:
        try:
            for frame in video_frames(video_src, plan, edl, analysis, W, H, progress,
                                      {"emojis": emojis, "overlay_images": overlay_images, "draft": draft}):
                enc.stdin.write(np.ascontiguousarray(frame).tobytes())
            enc.stdin.close()
        except BrokenPipeError:
            pass
    except BaseException:
        enc.kill()  # stopped early (e.g. a newer edit replaced this one): don't leave FFmpeg running
        enc.wait()
        raise
    err = enc.stderr.read().decode(errors="replace")
    if enc.wait() != 0:
        audio_thread.join()
        raise MediaError(f"encode failed: {err[-1500:]}")
    audio_thread.join()
    if "error" in audio_box:
        raise audio_box["error"]
    audio = audio_box["path"]
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video_only), "-i", str(audio), "-map", "0:v", "-map", "1:a",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{D:.3f}", str(out_path)])
    video_only.unlink(missing_ok=True)

    stem = out_path.with_suffix("")
    if plan.words:
        Path(f"{stem}.srt").write_text(cap.build_srt(plan.words), encoding="utf-8")
        Path(f"{stem}.vtt").write_text(cap.build_vtt(plan.words), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{min(1.0, D / 2):.2f}", "-i", str(out_path),
         "-frames:v", "1", "-vf", "scale=360:-2", f"{stem}.jpg"])
    audio.unlink(missing_ok=True)
    if progress:
        progress("done", 1.0)
    return {"path": str(out_path), "duration": round(D, 3), "width": W, "height": H,
            "srt": f"{stem}.srt" if plan.words else None, "vtt": f"{stem}.vtt" if plan.words else None,
            "poster": f"{stem}.jpg", "emojis": emojis}
