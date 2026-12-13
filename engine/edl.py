"""The Edit Decision List (EDL): the one recipe format that powers everything.

Chat edits, the manual timeline, the API and the MCP server all read and write this
same JSON. The renderer turns it into a video. Times in `cuts` are SOURCE seconds
(positions in the uploaded clip), so edits never destroy the original footage.
"""
from __future__ import annotations

import copy
from typing import Any

from .config import CAPTION_STYLES, LOOKS, PACES, PLATFORMS, RESOLUTIONS, TRANSITIONS

EDL_VERSION = 1

DEFAULT_EDL: dict[str, Any] = {
    "version": EDL_VERSION,
    "format": {"platform": "tiktok"},  # width/height come from the platform preset
    "cuts": {
        "trim_start": 0.0,            # drop everything before this source second
        "trim_end": None,             # drop everything after this source second
        "remove_silences": True,
        "silence_threshold_db": -38.0,  # quieter than this counts as silence
        "min_silence": 0.45,          # only cut pauses at least this long (seconds)
        "padding": 0.10,              # breathing room kept around speech
        "remove_fillers": True,       # um, uh, "you know", ...
        "remove_retakes": False,
        "target_duration": None,      # e.g. 30 -> keep the best sentences that fit
        "removed_ranges": [],         # [[start, end], ...] source seconds, always cut
        "kept_ranges": [],            # [[start, end], ...] source seconds, never cut
        "drop_sentences": [],         # sentence ids to remove (from analysis)
        "keep_words": [],             # word ids never removed as filler
        "hook_first": False,          # move the strongest line to the start
        "pace": None,                 # calm | normal | fast | hyper (sets pauses + zoom energy)
        "drop_bad_clips": True,       # skip blurry / black / silent pocket clips
        "jcut": 0.0,                  # seconds; >0 audio leads the picture (J-cut), <0 lags (L-cut)
    },
    "speed_ramps": [],                # [{"at": src_s, "duration": s, "speed": 2.0}]
    "freezes": [],                    # [{"at": src_s, "duration": 1.0}]
    "reverses": [],                   # [{"at": src_s, "duration": 1.5}] plays forward then backward
    "look": {"preset": "none", "intensity": 1.0},
    "effects": {"grain": 0.0, "vignette": 0.0, "vhs": False, "film": False},
    "background": {"mode": "none", "color": "#14171C", "blur": 31},  # none | blur | color
    "privacy": {"blur_faces": False},
    "chroma": {"enabled": False, "color": "#00FF00", "similarity": 0.35, "replace": "blur"},
    "stabilize": False,
    "rotate": 0.0,                    # degrees, + = clockwise
    "progress_bar": {"enabled": False, "color": "#FFE600", "position": "top"},
    "emojis": {"enabled": False, "words": None},   # None = pick automatically
    "overlays": [],                   # [{"asset": id, "at": src_s, "duration": 3, "position": "upper", "size": 0.5}]
    "title": {"enabled": False, "text": "", "duration": 2.5},
    "lower_third": {"enabled": False, "name": "", "subtitle": "", "at": 0.8, "duration": 4.0},
    "cta": {"enabled": False, "text": "Follow for more", "duration": 2.6},
    "speed": 1.0,
    # Montage: photos and footage without talking are cut to the music's beat instead of being
    # kept whole. auto = on when nobody talks (photos, b-roll); on / off force it.
    "montage": {
        "mode": "auto",               # auto | on | off
        "beats_per_shot": 0,          # 1 | 2 | 4; 0 = from the pace (hyper 1, fast/normal 2, calm 4)
        "hook": True,                 # tease the best shots, one per beat, over the build-up
        "order": None,                # clip indexes in the order to show them; None = upload order
        "hook_clips": None,           # clip indexes to flash in the hook; None = picked automatically
        "target_duration": None,      # seconds; None = every clip once, ending on a bar line
        "motion": True,               # push-ins, pull-outs and pans on every shot
        "impact": True,               # punch-zoom on each cut and a bounce on the beat
        "flash": True,                # white flash and shake on the drop
    },
    "reframe": {"enabled": True, "mode": "face"},   # face | center
    "zooms": {
        "enabled": True,
        "on_cuts": True,              # alternate punch-in on every jump cut
        "cut_scale": 1.12,
        "emphasis": True,             # push in on emphasised words
        "emphasis_scale": 1.22,
        "emphasis_words": None,       # list of word ids; None = pick automatically
        "manual": [],                 # [{"at": src_s, "duration": s, "scale": 1.3}]
        "interrupts": 0.0,            # add a small push if nothing changed for N seconds (0 = off)
        "beat_sync": True,            # snap pushes to the music's beat
    },
    "captions": {
        "enabled": True,
        "style": "pop",
        "position": "lower",          # lower | middle | upper
        "burn_in": True,
        "avoid_faces": True,          # move captions if they would cover the face
        "overrides": {},              # any CAPTION_STYLES key, e.g. {"highlight_color": "#FF3366"}
    },
    "music": {
        "enabled": True,
        "track": "upbeat",
        "volume": 0.22,               # level under the voice (0-1)
        "duck": True,
        "fade_in": 0.8,
        "fade_out": 1.5,
        "fit_to_bars": True,          # loop/cut the music on bar lines so the edit is invisible
    },
    "audio": {"normalize": True, "target_lufs": None, "voice_volume": 1.0,  # None = platform default
              "enhance": False,       # noise + echo clean-up, presence boost
              "bleep": False, "bleep_words": None,  # None = built-in swear list
              "sfx": False},          # auto sound effects on zooms, transitions, emojis, titles
    "color": {"auto": True, "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "warmth": 0.0},
    "transitions": {"between_cuts": "cut", "duration": 0.18, "fade_in": True, "fade_out": True},
    "logo": {"enabled": False, "asset": None, "position": "top-right", "size": 0.18, "opacity": 0.9},
    "export": {"quality": "high", "resolution": None},  # draft | high; 720p | 1080p | 1440p | 4k
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "overrides":
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _clamp(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _ranges(v) -> list[list[float]]:
    out = []
    for r in v or []:
        try:
            a, b = float(r[0]), float(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        if b > a:
            out.append([round(a, 3), round(b, 3)])
    return out


def new_edl(**overrides) -> dict:
    return normalize(_merge(DEFAULT_EDL, overrides))


def normalize(edl: dict | None) -> dict:
    """Fill defaults and clamp every value into a safe range. Never raises on bad input."""
    e = _merge(DEFAULT_EDL, edl or {})
    e["version"] = EDL_VERSION
    if e["format"].get("platform") not in PLATFORMS:
        e["format"]["platform"] = "tiktok"

    c = e["cuts"]
    c["trim_start"] = _clamp(c.get("trim_start"), 0, 1e6, 0.0)
    c["trim_end"] = None if c.get("trim_end") in (None, "", 0) else _clamp(c["trim_end"], 0, 1e6, None)
    c["remove_silences"] = bool(c.get("remove_silences"))
    c["silence_threshold_db"] = _clamp(c.get("silence_threshold_db"), -70, -15, -38.0)
    c["min_silence"] = _clamp(c.get("min_silence"), 0.15, 5.0, 0.45)
    c["padding"] = _clamp(c.get("padding"), 0.0, 0.6, 0.10)
    c["remove_fillers"] = bool(c.get("remove_fillers"))
    c["remove_retakes"] = bool(c.get("remove_retakes"))
    c["target_duration"] = None if not c.get("target_duration") else _clamp(c["target_duration"], 3, 3600, None)
    c["removed_ranges"] = _ranges(c.get("removed_ranges"))
    c["kept_ranges"] = _ranges(c.get("kept_ranges"))
    c["drop_sentences"] = sorted({int(x) for x in c.get("drop_sentences") or [] if str(x).lstrip("-").isdigit()})
    c["keep_words"] = sorted({int(x) for x in c.get("keep_words") or [] if str(x).lstrip("-").isdigit()})

    e["speed"] = _clamp(e.get("speed"), 0.5, 2.0, 1.0)

    r = e["reframe"]
    r["enabled"] = bool(r.get("enabled"))
    r["mode"] = r.get("mode") if r.get("mode") in ("face", "center") else "face"

    z = e["zooms"]
    for k in ("enabled", "on_cuts", "emphasis"):
        z[k] = bool(z.get(k))
    z["cut_scale"] = _clamp(z.get("cut_scale"), 1.0, 1.6, 1.12)
    z["emphasis_scale"] = _clamp(z.get("emphasis_scale"), 1.0, 1.8, 1.22)
    if z.get("emphasis_words") is not None:
        z["emphasis_words"] = sorted({int(x) for x in z["emphasis_words"] if str(x).lstrip("-").isdigit()})
    man = []
    for m in z.get("manual") or []:
        try:
            man.append({"at": float(m["at"]), "duration": _clamp(m.get("duration", 1.2), 0.2, 10, 1.2),
                        "scale": _clamp(m.get("scale", 1.25), 1.0, 2.0, 1.25)})
        except (KeyError, TypeError, ValueError):
            pass
    z["manual"] = man

    cap = e["captions"]
    cap["enabled"] = bool(cap.get("enabled"))
    if cap.get("style") not in CAPTION_STYLES:
        cap["style"] = "pop"
    if cap.get("position") not in ("lower", "middle", "upper"):
        cap["position"] = "lower"
    cap["burn_in"] = bool(cap.get("burn_in", True))
    cap["overrides"] = {k: v for k, v in (cap.get("overrides") or {}).items()
                        if k in CAPTION_STYLES["pop"] or k in ("box_color", "box_opacity")}

    m = e["music"]
    m["enabled"] = bool(m.get("enabled"))
    m["volume"] = _clamp(m.get("volume"), 0.0, 1.0, 0.22)
    m["duck"] = bool(m.get("duck"))
    m["fade_in"] = _clamp(m.get("fade_in"), 0, 10, 0.8)
    m["fade_out"] = _clamp(m.get("fade_out"), 0, 10, 1.5)
    m["track"] = str(m.get("track") or "upbeat")

    a = e["audio"]
    a["normalize"] = bool(a.get("normalize"))
    a["target_lufs"] = None if a.get("target_lufs") is None else _clamp(a["target_lufs"], -30, -8, -14)
    a["voice_volume"] = _clamp(a.get("voice_volume"), 0.0, 3.0, 1.0)

    col = e["color"]
    col["auto"] = bool(col.get("auto"))
    col["brightness"] = _clamp(col.get("brightness"), -0.5, 0.5, 0.0)
    col["contrast"] = _clamp(col.get("contrast"), 0.5, 2.0, 1.0)
    col["saturation"] = _clamp(col.get("saturation"), 0.0, 3.0, 1.0)
    col["warmth"] = _clamp(col.get("warmth"), -1.0, 1.0, 0.0)

    t = e["transitions"]
    if t.get("between_cuts") not in TRANSITIONS:
        t["between_cuts"] = "cut"
    t["duration"] = _clamp(t.get("duration"), 0.05, 1.0, 0.18)
    t["fade_in"] = bool(t.get("fade_in"))
    t["fade_out"] = bool(t.get("fade_out"))

    lg = e["logo"]
    lg["enabled"] = bool(lg.get("enabled")) and bool(lg.get("asset"))
    if lg.get("position") not in ("top-left", "top-right", "bottom-left", "bottom-right"):
        lg["position"] = "top-right"
    lg["size"] = _clamp(lg.get("size"), 0.04, 0.5, 0.14)
    lg["opacity"] = _clamp(lg.get("opacity"), 0.05, 1.0, 0.9)

    if e["export"].get("quality") not in ("draft", "high"):
        e["export"]["quality"] = "high"
    if e["export"].get("resolution") not in RESOLUTIONS:
        e["export"]["resolution"] = None

    c["hook_first"] = bool(c.get("hook_first"))
    c["pace"] = c.get("pace") if c.get("pace") in PACES else None
    c["drop_bad_clips"] = bool(c.get("drop_bad_clips", True))
    c["jcut"] = _clamp(c.get("jcut"), -0.5, 0.5, 0.0)

    def _events(items, need_speed=False):
        out = []
        for it in items or []:
            try:
                ev = {"at": float(it["at"]), "duration": _clamp(it.get("duration", 1.0), 0.1, 30, 1.0)}
                if need_speed:
                    ev["speed"] = _clamp(it.get("speed", 2.0), 0.25, 8.0, 2.0)
                out.append(ev)
            except (KeyError, TypeError, ValueError):
                pass
        return sorted(out, key=lambda x: x["at"])
    e["speed_ramps"] = _events(e.get("speed_ramps"), need_speed=True)
    e["freezes"] = _events(e.get("freezes"))
    e["reverses"] = [dict(r, duration=min(r["duration"], 6.0)) for r in _events(e.get("reverses"))]

    lk = e["look"]
    lk["preset"] = lk.get("preset") if lk.get("preset") in LOOKS else "none"
    lk["intensity"] = _clamp(lk.get("intensity"), 0.0, 1.5, 1.0)
    fx = e["effects"]
    fx["grain"] = _clamp(fx.get("grain"), 0.0, 1.0, 0.0)
    fx["vignette"] = _clamp(fx.get("vignette"), 0.0, 1.0, 0.0)
    fx["vhs"] = bool(fx.get("vhs"))
    fx["film"] = bool(fx.get("film"))
    bg = e["background"]
    bg["mode"] = bg.get("mode") if bg.get("mode") in ("none", "blur", "color") else "none"
    bg["blur"] = int(_clamp(bg.get("blur"), 5, 99, 31)) // 2 * 2 + 1
    e["privacy"]["blur_faces"] = bool(e["privacy"].get("blur_faces"))
    ch = e["chroma"]
    ch["enabled"] = bool(ch.get("enabled"))
    ch["similarity"] = _clamp(ch.get("similarity"), 0.05, 0.9, 0.35)
    ch["replace"] = ch.get("replace") if ch.get("replace") in ("blur", "color") else "blur"
    e["stabilize"] = bool(e.get("stabilize"))
    e["rotate"] = _clamp(e.get("rotate"), -20, 20, 0.0)
    mt = e["montage"]
    mode = {True: "on", False: "off"}.get(mt.get("mode"), mt.get("mode")) if isinstance(mt.get("mode"), bool) else mt.get("mode")
    mt["mode"] = mode if mode in ("auto", "on", "off") else "auto"
    try:
        bps = int(mt.get("beats_per_shot") or 0)
    except (TypeError, ValueError):
        bps = 0
    mt["beats_per_shot"] = bps if bps in (0, 1, 2, 4, 8) else 0
    for k in ("hook", "motion", "impact", "flash"):
        mt[k] = bool(mt.get(k))
    for k in ("order", "hook_clips"):
        v = mt.get(k)
        mt[k] = [int(x) for x in v if str(x).lstrip("-").isdigit()][:200] if isinstance(v, list) else None
    mt["target_duration"] = None if not mt.get("target_duration") else _clamp(mt["target_duration"], 3, 600, None)
    pb = e["progress_bar"]
    pb["enabled"] = bool(pb.get("enabled"))
    pb["position"] = pb.get("position") if pb.get("position") in ("top", "bottom") else "top"
    em = e["emojis"]
    em["enabled"] = bool(em.get("enabled"))
    if em.get("words") is not None and not isinstance(em["words"], dict):
        em["words"] = None
    ovs = []
    for o in e.get("overlays") or []:
        try:
            ovs.append({"asset": str(o["asset"]), "at": float(o["at"]),
                        "duration": _clamp(o.get("duration", 3.0), 0.3, 60, 3.0),
                        "position": o.get("position") if o.get("position") in ("upper", "center", "lower") else "upper",
                        "size": _clamp(o.get("size", 0.5), 0.1, 1.0, 0.5)})
        except (KeyError, TypeError, ValueError):
            pass
    e["overlays"] = ovs
    for k in ("title", "lower_third", "cta"):
        e[k]["enabled"] = bool(e[k].get("enabled"))
        e[k]["duration"] = _clamp(e[k].get("duration"), 0.5, 15, DEFAULT_EDL[k]["duration"])
    e["lower_third"]["at"] = _clamp(e["lower_third"].get("at"), 0, 1e6, 0.8)
    z["interrupts"] = _clamp(z.get("interrupts"), 0.0, 20.0, 0.0)
    z["beat_sync"] = bool(z.get("beat_sync", True))
    cap["avoid_faces"] = bool(cap.get("avoid_faces", True))
    m["fit_to_bars"] = bool(m.get("fit_to_bars", True))
    a["enhance"] = bool(a.get("enhance"))
    a["bleep"] = bool(a.get("bleep"))
    a["sfx"] = bool(a.get("sfx"))
    if a.get("bleep_words") is not None and not isinstance(a["bleep_words"], list):
        a["bleep_words"] = None
    return e


def get_path(edl: dict, path: str):
    cur = edl
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            raise KeyError(path)
        cur = cur[p]
    return cur


def set_path(edl: dict, path: str, value) -> dict:
    """Set a dotted path (e.g. 'captions.style') and return a normalized copy."""
    e = copy.deepcopy(edl)
    parts = path.split(".")
    cur = e
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            raise KeyError(path)
        cur = cur[p]
    if parts[-1] not in cur and parts[-2:-1] != ["overrides"]:
        raise KeyError(path)
    cur[parts[-1]] = value
    return normalize(e)


def diff(old: dict, new: dict, prefix: str = "") -> list[tuple[str, Any, Any]]:
    """List of (path, old, new) for every leaf that changed."""
    out = []
    keys = set(old or {}) | set(new or {})
    for k in sorted(keys):
        a, b = (old or {}).get(k), (new or {}).get(k)
        p = f"{prefix}{k}"
        if isinstance(a, dict) and isinstance(b, dict):
            out += diff(a, b, p + ".")
        elif a != b:
            out.append((p, a, b))
    return out
