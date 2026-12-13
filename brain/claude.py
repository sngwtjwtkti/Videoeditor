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
- The transcript (first block) lists word ids with SOURCE seconds (positions in the raw upload). The current-edit block
  tells you which sentences are dropped and where each kept sentence starts in the edited video (OUTPUT seconds).
  Use remove_words/restore_words/drop_sentences by id. Use remove_range with OUTPUT seconds only when the user points
  at a moment ("at 0:12"). Freezes/speed ramps/reverses/overlays/manual zooms take SOURCE seconds.
- For "zoom on <word>", use add_zoom with that word's id. For emphasis choices, set_emphasis_words.
- If the request is a question or unclear, answer in `reply` and send no changes.
- `reply` is one or two short, friendly sentences saying what you changed. No jargon.

Operations:
{OPS_DOC}

Allowed values:
- format.platform: {list(PLATFORMS)}
- captions.style: {list(CAPTION_STYLES)}; captions.position: lower|middle|upper;
  captions.overrides keys: color, highlight_color, stroke_color, size (fraction, default ~0.05), uppercase, words_per_group, font
- music.track: {[t['id'] for t in list_tracks()]} (upbeat=house 124bpm, hype=phonk 140bpm, chill=lo-fi 84bpm,
  cinematic=epic 92bpm); music.volume 0-1 (default 0.22)
- montage (beat-cut edit for photos/b-roll/no-speech footage): mode auto|on|off (auto = on when there is no speech),
  beats_per_shot 0(auto from pace)|1|2|4|8, hook bool (1-beat teaser of later shots before the drop),
  order [clip index, ...] (shot order; strongest first), hook_clips [clip index, ...], target_duration seconds or null,
  motion bool (camera moves), impact bool (flash+shake on the drop), flash bool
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


# Sonnet 5.5 list prices, USD per million tokens (input, 5-min cache write, cache read, output)
PRICES = {"input": 2.0, "cache_write": 2.5, "cache_read": 0.2, "output": 10.0}

DIRECTOR = """You are now making the FIRST edit of a raw video, like a great short-form editor would before the
creator says anything. Watch the transcript like a viewer with a 2-second attention span and decide:

1. Content: drop sentences that are weak, repeated (retakes), off-topic, or throat-clearing ("so today I want to...")
   when a stronger opening exists. Never drop the core message or the ending/call to action. Prefer drop_sentences.
2. Hook: if a later line is a far better opener (a bold claim, a number, a question, a surprise), set cuts.hook_first.
3. Style that fits the content and energy: captions.style (pop for talking-head energy, karaoke for storytelling,
   bold for hype, minimal/boxed for calm or informational), music.track (upbeat/chill/cinematic) and volume,
   look.preset (subtle; none is fine), cuts.pace, transitions (mostly "cut" for talking heads; at most one fancy type).
4. Emphasis: set_emphasis_words to the 3-8 words that carry the meaning (punch-in zooms land there).
5. Emojis only if the tone is casual; pick them by setting emojis.enabled and emojis.words {word_id: emoji_name}
   using ONLY these names: fire money idea video camera love time done no stop rocket growth hard laugh wow think
   question warning star win music phone computer eyes party strong clap point hundred target brain lightning gift
   book coffee world home sparkles speech lock key tools scissors.
6. A title card only if the opening doesn't already state the topic (3-5 punchy words). An end card (cta) only if
   the speaker doesn't already end with a call to action.
7. NO SPEECH (photos, b-roll, silent clips): this is a beat-cut montage, not a slideshow. Keep montage.mode auto
   (or on), pick music.track for the vibe (hype or upbeat for viral/energetic, chill for cozy, cinematic for travel/
   epic) and cuts.pace (hyper = a cut every beat, fast = every 2 beats, calm = every bar). Set montage.order with the
   most striking clip first (it lands on the drop) and the best closer last; set montage.hook_clips to 2-4 clips for
   the teaser. Add a title of 2-5 specific words that makes people stay (never "Wait for it" or other cliches) and
   usually no cta. Leave transitions as "cut", captions off, music.volume at default.
Keep it tasteful: fewer, better effects. In `reply`, tell the creator in 1-2 sentences what you did and why."""


def _transcript_block(analysis: dict) -> str:
    """Stable per video (source times), so it can be prompt-cached across every message."""
    lines = [f"Raw video: {analysis.get('duration', 0):.1f}s, {len(analysis.get('words', []))} words, "
             f"{'a face is visible' if analysis.get('faces') else 'no face detected'}, "
             f"{len(analysis.get('clips') or [1])} clip(s)."]
    for c in analysis.get("clips") or []:
        lines.append(f"clip {c['index']}: {c.get('kind', 'video')} {c['start']:.1f}-{c['end']:.1f}s"
                     + (f" BAD ({c['bad']})" if c.get("bad") else ""))
    lines.append("Transcript by sentence (word_id:text@source_second; * = filler word):")
    for s in analysis.get("sentences", []):
        ws = []
        for wid in s["word_ids"]:
            w = analysis["words"][wid]
            ws.append(f"{wid}:{w['text']}{'*' if w.get('filler') else ''}@{w['start']:.1f}")
        lines.append(f"[S{s['id']}] " + " ".join(ws))
    return "\n".join(lines)


def _state_block(edl: dict, plan) -> str:
    """What the current edit keeps (changes every message, so it is not cached)."""
    kept_ids = {w["id"] for w in plan.words}
    starts = {}
    for w in plan.words:
        starts.setdefault(w.get("sentence"), w["out_start"])
    lean = {k: v for k, v in edl.items() if k != "version"}
    mont = getattr(plan, "montage", None)
    mline = (f"This edit is a beat-cut montage at {mont['tempo']:.0f} bpm, {mont['beats_per_shot']} beat(s) per shot, "
             f"clip order {mont.get('clips')}.\n") if mont else ""
    return mline + (f"CURRENT EDIT: {plan.duration:.1f}s long, {len(plan.segments)} segments. "
            f"Dropped sentences: {plan.dropped_sentences or 'none'}. Hook sentence moved first: {plan.hook_sentence}.\n"
            f"Sentence start times in the edited video (output seconds): "
            + ", ".join(f"S{k}@{v:.1f}" for k, v in sorted(starts.items(), key=lambda x: x[1]) if k is not None)
            + f"\nKept word count: {len(kept_ids)}.\nCurrent EDL: {json.dumps(lean, separators=(',', ':'))}")


def _cost(usage) -> float:
    g = lambda k: getattr(usage, k, 0) or 0  # noqa: E731
    return round((g("input_tokens") * PRICES["input"] + g("cache_creation_input_tokens") * PRICES["cache_write"]
                  + g("cache_read_input_tokens") * PRICES["cache_read"] + g("output_tokens") * PRICES["output"]) / 1e6, 5)


def _call(analysis: dict, dynamic: str, task_system: str | None = None) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    system = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}]
    if task_system:
        system.append({"type": "text", "text": task_system})
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": _transcript_block(analysis), "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": dynamic}]}]
    system.append({"type": "text", "text": "Always answer by calling the edit_video tool exactly once (use an empty "
                   "changes list if nothing should change). Never answer in plain text."})
    # this model rejects forced tool_choice ("tool"/"any"), so let it choose and instruct it to use the tool
    resp = client.messages.create(model=MODEL, max_tokens=2000, system=system, tools=[TOOL],
                                  tool_choice={"type": "auto"}, messages=msgs)
    u = resp.usage
    usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
             "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0, "cost_usd": _cost(u)}
    for block in resp.content:
        if block.type == "tool_use":
            data = block.input or {}
            return {"reply": data.get("reply") or "Done.", "ops": data.get("changes") or [], "usage": usage}
    text = " ".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    return {"reply": text or "Sorry, I couldn't work that out. Try rephrasing?", "ops": [], "usage": usage}


def respond(message: str, edl: dict, analysis: dict, plan, history: list[dict] | None = None,
            at: float | None = None) -> dict:
    recent = [f"{h['role']}: {h['content'][:300]}" for h in (history or [])[-6:]
              if h.get("role") in ("user", "assistant") and h.get("content")]
    where = f"\nThe user's player is paused at output second {at:.1f} (\"this\"/\"here\" means that moment)." if at is not None else ""
    dynamic = (_state_block(edl, plan) + where
               + ("\n\nRecent chat:\n" + "\n".join(recent) if recent else "")
               + f"\n\nUser request: {message}")
    return _call(analysis, dynamic)


def direct(edl: dict, analysis: dict, plan) -> dict:
    """Claude makes the first edit itself (before the user says anything)."""
    # director brief goes in the uncached part so the cached prefix (tools + system + transcript) is the same
    # one every later chat message reads
    return _call(analysis, DIRECTOR + "\n\n" + _state_block(edl, plan) + "\n\nMake the first edit now.")
