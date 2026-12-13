"""Reading files and converting every upload into one standard working format."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np

from .config import WORK_AUDIO_RATE, WORK_FPS

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mts", ".hevc"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}


class MediaError(RuntimeError):
    pass


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, **kw)
    if p.returncode != 0:
        tail = (p.stderr or b"").decode(errors="replace")[-1500:]
        raise MediaError(f"{Path(cmd[0]).name} failed: {tail}")
    return p


def probe(path: str | Path) -> dict:
    p = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    info = json.loads(p.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
              and s.get("disposition", {}).get("attached_pic", 0) == 0), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(info.get("format", {}).get("duration") or 0)
    out = {"duration": dur, "has_video": v is not None, "has_audio": a is not None}
    if v:
        w, h = int(v.get("width", 0)), int(v.get("height", 0))
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
        rot = int(v.get("tags", {}).get("rotate", rot) or 0)
        if abs(rot) % 180 == 90:
            w, h = h, w
        num, den = (v.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den or 0) else 0
        rnum, rden = (v.get("r_frame_rate") or "0/1").split("/")
        rfps = float(rnum) / float(rden) if float(rden or 0) else 0
        out.update({"width": w, "height": h, "fps": round(fps, 3), "codec": v.get("codec_name"),
                    "variable_frame_rate": bool(fps and rfps and abs(fps - rfps) > 0.5),
                    "pix_fmt": v.get("pix_fmt"), "color_transfer": v.get("color_transfer")})
    return out


def kind_of(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    info = probe(path)
    return "video" if info["has_video"] else ("audio" if info["has_audio"] else "unknown")


def ingest_clip(src: str | Path, dst: str | Path, still_seconds: float = 4.0) -> dict:
    """Convert any video/photo into the working format: H.264, constant 30fps,
    short keyframe interval (fast, exact seeking), stereo 48 kHz AAC, SDR."""
    src, dst = Path(src), Path(dst)
    kind = kind_of(src)
    common_v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                "-g", str(WORK_FPS // 2), "-keyint_min", str(WORK_FPS // 2), "-sc_threshold", "0"]
    common_a = ["-c:a", "aac", "-b:a", "192k", "-ar", str(WORK_AUDIO_RATE), "-ac", "2"]
    # even dimensions, max 2160 on the long side, tone-map HDR down to SDR Rec.709
    vf = (f"scale='if(gt(iw,ih),min(3840,iw),-2)':'if(gt(iw,ih),-2,min(3840,ih))',"
          f"scale=trunc(iw/2)*2:trunc(ih/2)*2,fps={WORK_FPS},format=yuv420p")
    if kind == "image":
        run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(WORK_FPS), "-i", str(src),
             "-f", "lavfi", "-i", f"anullsrc=r={WORK_AUDIO_RATE}:cl=stereo", "-t", str(still_seconds),
             "-vf", vf, *common_v, *common_a, "-shortest", str(dst)])
    elif kind == "video":
        info = probe(src)
        if info.get("color_transfer") in ("smpte2084", "arib-std-b67"):
            vf = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                  "zscale=t=bt709:m=bt709:r=tv," + vf)
        inputs = ["-i", str(src)]
        maps = ["-map", "0:v:0"]
        if info["has_audio"]:
            maps += ["-map", "0:a:0"]
        else:
            inputs += ["-f", "lavfi", "-i", f"anullsrc=r={WORK_AUDIO_RATE}:cl=stereo"]
            maps += ["-map", "1:a:0", "-shortest"]
        run(["ffmpeg", "-y", "-loglevel", "error", *inputs, *maps, "-vf", vf, "-fps_mode", "cfr",
             *common_v, *common_a, "-movflags", "+faststart", str(dst)])
    else:
        raise MediaError(f"Not a video or image: {src.name}")
    return probe(dst)


PROXY_SHORT_SIDE = 720


def make_proxy(master: str | Path, dst: str | Path, short_side: int = PROXY_SHORT_SIDE) -> Path:
    """A small working copy for draft previews: short side 720 px, same short keyframe interval,
    so it seeks frame-exactly and decodes about 3x faster than a 1080p master. Audio is copied."""
    master, dst = Path(master), Path(dst)
    info = probe(master)
    w, h = info.get("width") or 0, info.get("height") or 0
    if min(w, h) <= short_side:  # already small: the master is its own proxy
        shutil.copyfile(master, dst)
        return dst
    vf = (f"scale='if(gt(iw,ih),-2,{short_side})':'if(gt(iw,ih),{short_side},-2)':flags=bilinear,"
          f"scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p")
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(master), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-g", str(WORK_FPS // 2), "-keyint_min", str(WORK_FPS // 2), "-sc_threshold", "0",
         "-c:a", "copy", "-movflags", "+faststart", str(tmp)])
    tmp.replace(dst)  # never leave a half-written proxy behind for another job to pick up
    return dst


def content_box(w: float, h: float, W: float, H: float) -> list[float]:
    """Where a w x h clip sits inside a W x H master frame (fitted, centred), as 0-1 fractions."""
    if not (w and h and W and H):
        return [0.0, 0.0, 1.0, 1.0]
    f = min(W / w, H / h)
    cw, ch = w * f / W, h * f / H
    return [round((1 - cw) / 2, 4), round((1 - ch) / 2, 4), round((1 + cw) / 2, 4), round((1 + ch) / 2, 4)]


def concat_clips(paths: list[Path], dst: Path) -> list[dict]:
    """Join working-format clips into one master source. Returns each clip's span, with `box`:
    where the clip's own picture sits in the master frame (the rest is a blurred fill)."""
    if len(paths) == 1:
        shutil.copyfile(paths[0], dst)
        return [{"index": 0, "start": 0.0, "end": probe(dst)["duration"], "box": [0.0, 0.0, 1.0, 1.0]}]
    # clips may differ in size: fit each into the largest frame over a blurred, darkened copy of
    # itself (never black bars), then concat
    infos = [probe(p) for p in paths]
    W = max(i["width"] for i in infos)
    H = max(i["height"] for i in infos)
    W, H = W - W % 2, H - H % 2
    bw, bh = max(2, (W // 8) // 2 * 2), max(2, (H // 8) // 2 * 2)
    args, filt, spans, t = [], [], [], 0.0
    for i, (p, info) in enumerate(zip(paths, infos)):
        args += ["-i", str(p)]
        box = content_box(info["width"], info["height"], W, H)
        if box == [0.0, 0.0, 1.0, 1.0] or (info["width"] == W and info["height"] == H):
            filt.append(f"[{i}:v]scale={W}:{H},setsar=1,fps={WORK_FPS}[v{i}]")
        else:
            filt.append(f"[{i}:v]split=2[f{i}][b{i}];"
                        f"[b{i}]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
                        f"gblur=sigma=6,eq=brightness=-0.10:saturation=1.15,scale={W}:{H}[bb{i}];"
                        f"[f{i}]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[ff{i}];"
                        f"[bb{i}][ff{i}]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={WORK_FPS}[v{i}]")
        filt.append(f"[{i}:a]aresample={WORK_AUDIO_RATE},aformat=channel_layouts=stereo[a{i}]")
        spans.append({"index": i, "start": round(t, 3), "end": round(t + info["duration"], 3), "box": box})
        t += info["duration"]
    filt.append("".join(f"[v{i}][a{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=1:a=1[v][a]")
    run(["ffmpeg", "-y", "-loglevel", "error", *args, "-filter_complex", ";".join(filt),
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
         "-pix_fmt", "yuv420p", "-g", str(WORK_FPS // 2), "-c:a", "aac", "-b:a", "192k", str(dst)])
    return spans


def read_audio(path: str | Path, rate: int = 16000) -> np.ndarray:
    """Decode audio to mono float32 with FFmpeg (no extra decoder libraries)."""
    p = run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"])
    return np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768.0


def iter_frames(path: str | Path, fps: float, width: int):
    """Yield (time, BGR uint8 frame) sampled at `fps`, scaled to `width`."""
    info = probe(path)
    h = int(round(info["height"] * width / info["width"] / 2) * 2)
    proc = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", str(path), "-vf",
                             f"fps={fps},scale={width}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                            stdout=subprocess.PIPE)
    size = width * h * 3
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield i / fps, np.frombuffer(buf, np.uint8).reshape(h, width, 3)
            i += 1
    finally:
        proc.stdout.close()
        proc.wait()
