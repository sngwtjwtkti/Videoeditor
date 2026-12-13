"""Edit operations: the small vocabulary every brain (Claude, the free local one, the API,
the manual timeline) uses to change an EDL. Each op is validated and applied safely."""
from __future__ import annotations

import copy
from typing import Any

from engine.edl import diff, normalize, set_path
from engine.planner import Plan

OPS_DOC = """
set {path, value}                 set any EDL field, e.g. {"op":"set","path":"captions.style","value":"karaoke"}
remove_words {from_word, to_word} cut a span of words (inclusive word ids)
restore_words {from_word, to_word} undo a cut on those words (also keeps fillers there)
drop_sentences {ids}              remove whole sentences
restore_sentences {ids}           bring sentences back
remove_range {start, end}         cut OUTPUT-video seconds (what the user sees now)
keep_range {start, end}           force-keep SOURCE seconds
add_zoom {word_id, scale?, duration?}  push in on a word
clear_zooms {}                    remove manual zooms and auto emphasis picks
set_emphasis_words {ids}          exact words to push in on
reset {}                          back to the default edit
""".strip()


class OpError(ValueError):
    pass


def _words_range(analysis: dict, a: int, b: int) -> tuple[float, float]:
    words = analysis.get("words", [])
    if not words:
        raise OpError("no words")
    a, b = max(0, min(a, b)), min(len(words) - 1, max(a, b))
    return words[a]["start"] - 0.03, words[b]["end"] + 0.05


def out_to_src(plan: Plan, t: float) -> float:
    for s in plan.segments:
        if s.out_start - 1e-6 <= t <= s.out_end + 1e-6:
            return s.src_start + (t - s.out_start) * plan.speed
    return plan.segments[-1].src_end if plan.segments and t > 0 else 0.0


def apply_ops(edl: dict, ops: list[dict], analysis: dict, plan: Plan | None = None) -> tuple[dict, list[str]]:
    """Apply ops in order. Returns (new_edl, errors). Bad ops are skipped, never fatal."""
    from engine.edl import DEFAULT_EDL

    e = normalize(copy.deepcopy(edl))
    errors: list[str] = []
    for op in ops or []:
        try:
            kind = op.get("op")
            c = e["cuts"]
            if kind == "set":
                e = set_path(e, str(op["path"]), op.get("value"))
            elif kind == "remove_words":
                a, b = _words_range(analysis, int(op["from_word"]), int(op["to_word"]))
                c["removed_ranges"].append([a, b])
            elif kind == "restore_words":
                a, b = _words_range(analysis, int(op["from_word"]), int(op["to_word"]))
                c["kept_ranges"].append([a, b])
                c["keep_words"] = sorted(set(c["keep_words"]) | set(range(min(op["from_word"], op["to_word"]),
                                                                           max(op["from_word"], op["to_word"]) + 1)))
                c["removed_ranges"] = [r for r in c["removed_ranges"] if r[1] <= a or r[0] >= b]
            elif kind == "drop_sentences":
                c["drop_sentences"] = sorted(set(c["drop_sentences"]) | {int(i) for i in op["ids"]})
            elif kind == "restore_sentences":
                ids = {int(i) for i in op["ids"]}
                c["drop_sentences"] = [i for i in c["drop_sentences"] if i not in ids]
                if c["target_duration"]:
                    c["target_duration"] = None  # the length target would just drop them again
            elif kind == "remove_range":
                if plan is None:
                    raise OpError("remove_range needs the current plan")
                a, b = sorted((float(op["start"]), float(op["end"])))
                c["removed_ranges"].append([round(out_to_src(plan, a), 3), round(out_to_src(plan, b), 3)])
            elif kind == "keep_range":
                c["kept_ranges"].append([float(op["start"]), float(op["end"])])
            elif kind == "add_zoom":
                w = analysis["words"][int(op["word_id"])]
                e["zooms"]["enabled"] = True
                e["zooms"]["manual"].append({"at": w["start"], "duration": float(op.get("duration", 1.2)),
                                             "scale": float(op.get("scale", 1.3))})
            elif kind == "clear_zooms":
                e["zooms"]["manual"] = []
                e["zooms"]["emphasis_words"] = []
            elif kind == "set_emphasis_words":
                e["zooms"]["enabled"] = True
                e["zooms"]["emphasis"] = True
                e["zooms"]["emphasis_words"] = [int(i) for i in op["ids"]]
            elif kind == "reset":
                fmt = e["format"]
                e = normalize(copy.deepcopy(DEFAULT_EDL))
                e["format"] = fmt
            else:
                raise OpError(f"unknown op {kind!r}")
            e = normalize(e)
        except (KeyError, IndexError, TypeError, ValueError, OpError) as ex:
            errors.append(f"{op}: {ex}")
    return e, errors


# ------------------------------------------------------------------ explanations
_LABELS = {
    "captions.style": "Caption style", "captions.enabled": "Captions", "captions.position": "Caption position",
    "music.enabled": "Music", "music.track": "Music track", "music.volume": "Music volume", "music.duck": "Ducking",
    "speed": "Speed", "format.platform": "Format", "cuts.target_duration": "Target length",
    "cuts.remove_silences": "Silence removal", "cuts.remove_fillers": "Filler removal",
    "cuts.min_silence": "Shortest pause cut", "cuts.padding": "Breathing room",
    "cuts.remove_retakes": "Retake removal", "transitions.between_cuts": "Transitions",
    "zooms.enabled": "Zooms", "zooms.cut_scale": "Jump-cut zoom", "zooms.emphasis_scale": "Emphasis zoom",
    "reframe.enabled": "Face tracking", "color.brightness": "Brightness", "color.contrast": "Contrast",
    "color.saturation": "Saturation", "color.warmth": "Warmth", "color.auto": "Auto colour",
    "logo.enabled": "Logo", "logo.position": "Logo position", "logo.size": "Logo size",
    "audio.voice_volume": "Voice volume", "export.quality": "Quality",
}


def _fmt(v: Any) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if v is None:
        return "none"
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".")
    if isinstance(v, list):
        return f"{len(v)} item(s)"
    return str(v)


def explain(old: dict, new: dict, old_plan: Plan | None = None, new_plan: Plan | None = None) -> str:
    lines = []
    for path, a, b in diff(old, new):
        if path in ("cuts.removed_ranges", "cuts.kept_ranges", "cuts.drop_sentences", "cuts.keep_words",
                    "zooms.manual", "zooms.emphasis_words"):
            continue
        if path == "logo.asset":
            continue
        label = _LABELS.get(path) or (("Caption " + path.split(".")[-1].replace("_", " "))
                                      if path.startswith("captions.overrides.") else path)
        lines.append(f"{label}: {_fmt(a)} → {_fmt(b)}")
    oc, nc = old["cuts"], new["cuts"]
    if len(nc["drop_sentences"]) != len(oc["drop_sentences"]):
        lines.append(f"Sentences removed: {len(oc['drop_sentences'])} → {len(nc['drop_sentences'])}")
    if len(nc["removed_ranges"]) > len(oc["removed_ranges"]):
        lines.append(f"Cut {len(nc['removed_ranges']) - len(oc['removed_ranges'])} more part(s)")
    if len(nc["kept_ranges"]) > len(oc["kept_ranges"]):
        lines.append("Brought back part(s) that were cut")
    if new["zooms"]["manual"] != old["zooms"]["manual"]:
        lines.append(f"Manual zooms: {len(old['zooms']['manual'])} → {len(new['zooms']['manual'])}")
    if new["zooms"].get("emphasis_words") != old["zooms"].get("emphasis_words"):
        lines.append("Changed which words get a zoom")
    if old_plan and new_plan and abs(old_plan.duration - new_plan.duration) > 0.05:
        lines.append(f"Length: {old_plan.duration:.1f}s → {new_plan.duration:.1f}s")
    return "\n".join(lines) if lines else "No changes."
