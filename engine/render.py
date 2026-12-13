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
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import captions as cap
from .config import FONTS_DIR, PLATFORMS, WORK_AUDIO_RATE, WORK_FPS
from .media import MediaError, probe, run
from .music import ensure_track
from .planner import Plan, face_curve, zoom_curve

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
    def __init__(self, master: Path, start: float, dur: float, w: int, h: int):
        self.size = w * h * 3
        self.w, self.h = w, h
        self.proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(master), "-t", f"{dur + 0.2:.3f}",
             "-an", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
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

    def close(self):
        try:
            self.proc.stdout.close()
        finally:
            self.proc.kill()
            self.proc.wait()


def video_frames(master: Path, plan: Plan, edl: dict, analysis: dict, W: int, H: int,
                 progress: Progress | None = None):
    info = probe(master)
    SW, SH = info["width"], info["height"]
    fps = WORK_FPS
    n = max(1, int(round(plan.duration * fps)))
    zoom = zoom_curve(edl, plan, fps)
    fx, fy = face_curve(analysis, plan, fps)
    has_face = bool(analysis.get("faces"))
    reframe = edl["reframe"]["enabled"] and edl["reframe"]["mode"] == "face" and has_face
    lut = color_lut(analysis.get("color") or {}, edl["color"])
    A = W / H
    if SW / SH > A:
        bh, bw = SH, SH * A
    else:
        bw, bh = SW, SW / A
    interp = cv2.INTER_CUBIC if edl["export"]["quality"] == "high" else cv2.INTER_LINEAR

    tr = edl["transitions"]
    kind, tdur = tr["between_cuts"], tr["duration"]
    m = max(1, int(round(tdur * fps)))
    dip_color = 255 if kind == "dip_white" else 0

    prev_last = None
    k = 0
    for si, seg in enumerate(plan.segments):
        k0 = int(round(seg.out_start * fps))
        k1 = min(n, int(round(seg.out_end * fps))) if si < len(plan.segments) - 1 else n
        reader = _SegmentReader(master, seg.src_start, seg.src_dur, SW, SH)
        try:
            for k in range(k0, k1):
                off = (k / fps - seg.out_start) * plan.speed
                src = reader.get(max(0, int(off * fps + 1e-4)))
                z = float(zoom[k])
                ww, wh = bw / z, bh / z
                if reframe:
                    cx = fx[k] * SW
                    cy = fy[k] * SH + 0.10 * wh  # face sits ~40% from the top: natural headroom
                elif has_face and z > 1.001:
                    t = 1 - 1 / z  # zooms lean toward the face even without reframing
                    cx = SW / 2 + (fx[k] * SW - SW / 2) * t
                    cy = SH / 2 + (fy[k] * SH - SH / 2) * t
                else:
                    cx, cy = SW / 2, SH / 2
                cx = min(max(cx, ww / 2), SW - ww / 2)
                cy = min(max(cy, wh / 2), SH - wh / 2)
                s = W / ww
                M = np.array([[s, 0, W / 2 - s * cx], [0, s, H / 2 - s * cy]], np.float32)
                out = cv2.warpAffine(src, M, (W, H), flags=interp, borderMode=cv2.BORDER_REPLICATE)
                if lut is not None:
                    out = cv2.LUT(out, lut)
                # transitions at jump cuts
                if kind == "crossfade" and si > 0 and prev_last is not None and k - k0 < m:
                    a = (k - k0 + 1) / (m + 1)
                    out = cv2.addWeighted(prev_last, 1 - a, out, a, 0)
                elif kind in ("dip_black", "dip_white"):
                    half = max(1, m // 2)
                    f = 0.0
                    if si > 0 and k - k0 < half:
                        f = 1 - (k - k0 + 1) / (half + 1)
                    if si < len(plan.segments) - 1 and k1 - k <= half:
                        f = max(f, 1 - (k1 - k) / (half + 1))
                    if f > 0:
                        out = cv2.addWeighted(out, 1 - f, np.full_like(out, dip_color), f, 0)
                if k == k1 - 1:
                    prev_last = out
                yield out
                if progress and k % 15 == 0:
                    progress("render", k / n)
        finally:
            reader.close()


# ------------------------------------------------------------------ audio
def render_audio(master: Path, plan: Plan, edl: dict, workdir: Path, music_path: Path | None) -> Path:
    D = plan.duration
    parts, labels = [], []
    for i, s in enumerate(plan.segments):
        d = s.src_dur
        fd = min(0.012, d / 4)
        parts.append(f"[0:a]atrim=start={s.src_start:.4f}:end={s.src_end:.4f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d={fd:.4f},afade=t=out:st={max(0, d - fd):.4f}:d={fd:.4f}[s{i}]")
        labels.append(f"[s{i}]")
    chain = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[cat]"
    voice = "[cat]"
    post = []
    if abs(plan.speed - 1) > 1e-3:
        post.append(f"atempo={plan.speed:.4f}")
    vv = edl["audio"]["voice_volume"]
    if abs(vv - 1) > 1e-3:
        post.append(f"volume={vv:.3f}")
    # gentle voice polish: rumble cut + light compression so speech sits forward
    post.append("highpass=f=70,acompressor=threshold=0.12:ratio=2.5:attack=8:release=200:makeup=1.4")
    chain += f";{voice}{','.join(post)},aresample={WORK_AUDIO_RATE},aformat=channel_layouts=stereo[voice]"
    inputs = ["-i", str(master)]
    mus = edl["music"]
    if music_path and mus["enabled"] and mus["volume"] > 0:
        inputs += ["-stream_loop", "-1", "-i", str(music_path)]
        fo = min(mus["fade_out"], D / 2)
        chain += (f";[1:a]atrim=0:{D:.3f},asetpts=PTS-STARTPTS,aresample={WORK_AUDIO_RATE},"
                  f"aformat=channel_layouts=stereo,volume={mus['volume']:.3f},"
                  f"afade=t=in:d={min(mus['fade_in'], D / 2):.3f},afade=t=out:st={max(0, D - fo):.3f}:d={fo:.3f}[mus]")
        if mus["duck"]:
            chain += (";[voice]asplit=2[v1][vsc];[mus][vsc]sidechaincompress=threshold=0.02:ratio=8:"
                      "attack=40:release=450:makeup=1[duck];[v1][duck]amix=inputs=2:normalize=0:duration=first[mix]")
        else:
            chain += ";[voice][mus]amix=inputs=2:normalize=0:duration=first[mix]"
    else:
        chain += ";[voice]anull[mix]"
    pre = workdir / "audio_pre.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", chain, "-map", "[mix]",
         "-t", f"{D:.3f}", "-c:a", "pcm_s16le", str(pre)])
    out = workdir / "audio_final.wav"
    if not edl["audio"]["normalize"]:
        pre.replace(out)
        return out
    target = edl["audio"]["target_lufs"] or PLATFORMS[edl["format"]["platform"]]["lufs"]
    # pass 1: measure
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(pre), "-af",
                        f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr, re.S)
    if m:
        meas = json.loads(m.group(0))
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


# ------------------------------------------------------------------ main
def render(master: Path, plan: Plan, edl: dict, analysis: dict, out_path: Path, workdir: Path,
           logo_path: Path | None = None, progress: Progress | None = None) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    preset = PLATFORMS[edl["format"]["platform"]]
    W, H = preset["width"], preset["height"]
    if edl["export"]["quality"] == "draft":
        W, H = W // 2 // 2 * 2, H // 2 // 2 * 2

    if progress:
        progress("audio", 0.0)
    music = ensure_track(edl["music"]["track"]) if edl["music"]["enabled"] else None
    if edl["music"]["enabled"] and edl["music"].get("asset_path"):
        music = Path(edl["music"]["asset_path"])
    audio = render_audio(master, plan, edl, workdir, music)

    vf = []
    eq = _eq_filter(edl["color"])
    if eq:
        vf.append(eq)
    ass_file = None
    if edl["captions"]["enabled"] and edl["captions"]["burn_in"] and plan.words:
        ass_file = workdir / "captions.ass"
        ass_file.write_text(cap.build_ass(edl, plan.words, W, H), encoding="utf-8")
        vf.append(f"ass={ass_file.name}:fontsdir={FONTS_DIR}")
    tr = edl["transitions"]
    D = plan.duration
    fades = []
    if tr["fade_in"]:
        fades.append(f"fade=t=in:st=0:d={min(0.35, D / 4):.3f}")
    if tr["fade_out"]:
        fades.append(f"fade=t=out:st={max(0, D - 0.45):.3f}:d={min(0.45, D / 4):.3f}")

    inputs = ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(WORK_FPS), "-i", "pipe:0",
              "-i", str(audio)]
    use_logo = edl["logo"]["enabled"] and logo_path and Path(logo_path).exists()
    if use_logo:
        inputs += ["-i", str(logo_path)]
        prep, ov = _logo_filter(edl, W, H, 2)
        base = "[0:v]" + (",".join(vf) if vf else "null") + "[v1]"
        graph = f"{base};{prep};[v1][lg]{ov}" + ("," + ",".join(fades) if fades else "") + ",format=yuv420p[vout]"
    else:
        graph = "[0:v]" + ",".join(vf + fades + ["format=yuv420p"]) + "[vout]"
    crf, xpreset = ("20", "veryfast") if edl["export"]["quality"] == "high" else ("27", "ultrafast")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[vout]", "-map", "1:a",
           "-c:v", "libx264", "-preset", xpreset, "-crf", crf, "-profile:v", "high", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{D:.3f}", str(out_path)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(workdir))
    try:
        for frame in video_frames(master, plan, edl, analysis, W, H, progress):
            enc.stdin.write(frame.tobytes())
        enc.stdin.close()
    except BrokenPipeError:
        pass
    err = enc.stderr.read().decode(errors="replace")
    if enc.wait() != 0:
        raise MediaError(f"encode failed: {err[-1500:]}")

    # sidecar files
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
            "poster": f"{stem}.jpg"}
