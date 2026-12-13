"""The Claude brain: reads the transcript, the current edit and the user's message, and
answers with edit operations through a single tool call. Used when ANTHROPIC_API_KEY is set."""
from __future__ import annotations

import json
import os

from engine.config import CAPTION_STYLES, PLATFORMS, TRANSITIONS
from engine.music import list_tracks

from .ops import OPS_DOC

MODEL = os.environ.get("CUTROOM_CLAUDE_MODEL", "claude-sonnet-5-5")

SYSTEM = f"""You are Cutroom's video editor. The user talks to you in plain language and you edit their
video by calling the `edit_video` tool exactly once. You never touch pixels yourself: you change the
Edit Decision List (EDL), and the engine re-renders.

How to edit well:
- Make the change the user asked for, nothing else. Keep their earlier choices unless they conflict.
- Hooks matter: the first sentence should grab attention. Ending on a clear line or call to action matters.
- When asked to shorten, prefer dropping weaker sentences (drop_sentences) over speeding up.
- Word ids, sentence ids and times come from the transcript below. "out" times are positions in the video the
  user is watching now; use remove_range with OUTPUT seconds when they point at a moment ("at 0:12").
- For "zoom on <word>", use add_zoom with that word's id. For emphasis choices, set_emphasis_words.
- If the request is a question or unclear, answer in `reply` and send no changes.
- `reply` is one or two short, friendly sentences saying what you changed. No jargon.

Operations:
{OPS_DOC}

Allowed values:
- format.platform: {list(PLATFORMS)}
- captions.style: {list(CAPTION_STYLES)}; captions.position: lower|middle|upper;
  captions.overrides keys: color, highlight_color, stroke_color, size (fraction, default ~0.05), uppercase, words_per_group, font
- music.track: {[t['id'] for t in list_tracks()]}; music.volume 0-1 (default 0.22)
- transitions.between_cuts: {TRANSITIONS}
- speed 0.5-2.0; cuts.target_duration seconds or null; cuts.min_silence 0.15-5; cuts.padding 0-0.6
- color: brightness -0.5..0.5, contrast 0.5..2, saturation 0..3, warmth -1..1, auto true/false
- zooms: enabled, on_cuts, cut_scale 1-1.6, emphasis, emphasis_scale 1-1.8
- logo: enabled, position top-left|top-right|bottom-left|bottom-right, size 0.04-0.5, opacity
- look.preset: none|cinematic|warm|cool|vintage|bw|vibrant|moody|teal_orange|pastel; look.intensity 0-1.5
- effects: grain 0-1, vignette 0-1, vhs bool, film bool
- background.mode none|blur|color (+ background.color hex); chroma.enabled (green screen); privacy.blur_faces
- stabilize bool; rotate degrees (-20..20)
- progress_bar.enabled; emojis.enabled (+ emojis.words {{word_id: emoji_name}})
- title {{enabled, text, duration}}; lower_third {{enabled, name, subtitle, at (source s), duration}}; cta {{enabled, text}}
- cuts.hook_first bool; cuts.pace calm|normal|fast|hyper; cuts.jcut seconds (-0.5..0.5); cuts.drop_bad_clips
- speed_ramps [{{at (source s), duration, speed}}]; freezes [{{at, duration}}]; reverses [{{at, duration}}] (set the whole list)
- zooms.interrupts seconds (0=off), zooms.beat_sync; captions.avoid_faces
- audio.enhance (noise clean-up), audio.bleep (+ audio.bleep_words), audio.sfx; music.fit_to_bars
- export.resolution 720p|1080p|1440p|4k
"""

TOOL = {
    "name": "edit_video",
    "description": "Apply edits to the user's video and reply to them.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reply": {"type": "string", "description": "Short message to the user about what changed."},
            "changes": {"type": "array", "description": "Edit operations, applied in order.",
                        "items": {"type": "object", "properties": {"op": {"type": "string"}},
                                  "required": ["op"], "additionalProperties": True}},
        },
        "required": ["reply", "changes"],
    },
}


def _context(edl: dict, analysis: dict, plan) -> str:
    kept = {w["id"]: w for w in plan.words}
    lines = []
    for s in analysis.get("sentences", []):
        status = "DROPPED" if s["id"] in plan.dropped_sentences else "kept"
        ws = []
        for wid in s["word_ids"]:
            w = analysis["words"][wid]
            k = kept.get(wid)
            tag = f"@{k['out_start']:.1f}" if k else "(cut)"
            ws.append(f"{wid}:{w['text']}{tag}")
        lines.append(f"[S{s['id']} {status}] " + " ".join(ws))
    lean = {k: v for k, v in edl.items() if k != "version"}
    return (f"Current video length: {plan.duration:.1f}s, {len(plan.segments)} jump cuts.\n"
            f"Transcript (word_id:text@output_second; (cut) = not in the video):\n" + "\n".join(lines) +
            f"\n\nCurrent EDL:\n{json.dumps(lean, separators=(',', ':'))}")


def respond(message: str, edl: dict, analysis: dict, plan, history: list[dict] | None = None,
            at: float | None = None) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    msgs = []
    for h in (history or [])[-6:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            msgs.append({"role": h["role"], "content": h["content"]})
    # keep the conversation alternating and ending with the user
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    clean = []
    for mm in msgs:
        if clean and clean[-1]["role"] == mm["role"]:
            clean[-1]["content"] += "\n" + mm["content"]
        else:
            clean.append(dict(mm))
    if clean and clean[-1]["role"] == "user":
        clean.append({"role": "assistant", "content": "Okay."})
    where = f"\nThe user's player is paused at output second {at:.1f} (\"this\"/\"here\" means that moment).\n" if at is not None else ""
    clean.append({"role": "user", "content": f"{_context(edl, analysis, plan)}{where}\n\nUser request: {message}"})
    resp = client.messages.create(model=MODEL, max_tokens=1500, system=SYSTEM, tools=[TOOL],
                                  tool_choice={"type": "tool", "name": "edit_video"}, messages=clean)
    for block in resp.content:
        if block.type == "tool_use":
            data = block.input or {}
            return {"reply": data.get("reply") or "Done.", "ops": data.get("changes") or [],
                    "usage": {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}}
    return {"reply": "Sorry, I couldn't work that out. Try rephrasing?", "ops": []}
