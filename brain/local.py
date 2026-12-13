"""The free local brain: understands common editing requests with plain rules.

It costs nothing and runs offline, so it powers tests, demos and the app whenever no
Claude API key is set. The Claude brain handles everything open-ended.
"""
from __future__ import annotations

import re

from engine.config import CAPTION_STYLES

COLORS = {"yellow": "#FFE600", "red": "#FF3B3B", "green": "#3CFF7A", "blue": "#3BA7FF", "pink": "#FF4FA3",
          "purple": "#A970FF", "orange": "#FF8A00", "white": "#FFFFFF", "cyan": "#2EF2FF", "gold": "#FFC83D",
          "black": "#000000"}
NUM = r"(\d+(?:\.\d+)?)"


def _time(s: str) -> float:
    if ":" in s:
        m, sec = s.split(":", 1)
        return int(m) * 60 + float(sec)
    return float(s)


def _find_phrase(analysis: dict, phrase: str) -> tuple[int, int] | None:
    words = analysis.get("words", [])
    toks = [re.sub(r"[^a-z0-9']", "", t) for t in phrase.lower().split()]
    toks = [t for t in toks if t]
    if not toks:
        return None
    clean = [re.sub(r"[^a-z0-9']", "", w["text"].lower()) for w in words]
    for i in range(len(clean) - len(toks) + 1):
        if clean[i:i + len(toks)] == toks:
            return i, i + len(toks) - 1
    return None


def respond(message: str, edl: dict, analysis: dict, plan, at: float | None = None) -> dict:
    m = message.lower().strip()
    ops: list[dict] = []
    notes: list[str] = []

    def setp(path, value, note=None):
        ops.append({"op": "set", "path": path, "value": value})
        if note:
            notes.append(note)

    # ---------- captions
    if re.search(r"\b(no|remove|turn off|hide|without|disable)\b.*\b(captions?|subtitles?|text)\b", m):
        setp("captions.enabled", False, "captions off")
    else:
        for style in CAPTION_STYLES:
            if re.search(rf"\b{style}\b", m) and re.search(r"caption|subtitle|style|text|word", m):
                setp("captions.enabled", True)
                setp("captions.style", style, f"{style} captions")
        if re.search(r"\b(add|turn on|show|enable)\b.*\b(captions?|subtitles?)\b", m):
            setp("captions.enabled", True, "captions on")
        for pos, key in (("top", "upper"), ("upper", "upper"), ("middle", "middle"), ("center", "middle"),
                         ("centre", "middle"), ("bottom", "lower"), ("lower", "lower")):
            if re.search(rf"\b(captions?|subtitles?|text)\b.*\b{pos}\b|\b{pos}\b.*\b(captions?|subtitles?)\b", m):
                setp("captions.position", key, f"captions {key}")
                break
        for name, hexv in COLORS.items():
            if re.search(rf"\b{name}\b", m) and re.search(r"caption|highlight|word|text|subtitle", m):
                ov = dict(edl["captions"].get("overrides") or {})
                ov["highlight_color" if not re.search(r"\b(text|font) colou?r\b", m) else "color"] = hexv
                setp("captions.overrides", ov, f"{name} highlight")
                break
        if re.search(r"\b(bigger|larger|huge)\b.*\b(captions?|text|subtitles?)\b|\b(captions?|text)\b.*\b(bigger|larger)\b", m):
            ov = dict(edl["captions"].get("overrides") or {})
            ov["size"] = round(CAPTION_STYLES[edl["captions"]["style"]]["size"] * 1.25, 4)
            setp("captions.overrides", ov, "bigger captions")
        if re.search(r"\b(smaller|tiny)\b.*\b(captions?|text|subtitles?)\b|\b(captions?|text)\b.*\bsmaller\b", m):
            ov = dict(edl["captions"].get("overrides") or {})
            ov["size"] = round(CAPTION_STYLES[edl["captions"]["style"]]["size"] * 0.8, 4)
            setp("captions.overrides", ov, "smaller captions")

    # ---------- music
    if re.search(r"\b(no|remove|kill|turn off|without|drop)\b.*\bmusic\b|\bmusic off\b", m):
        setp("music.enabled", False, "music off")
    else:
        if re.search(r"\b(my|the uploaded|uploaded) (music|song|track|audio)\b", m):
            setp("music.enabled", True)
            setp("music.track", "custom", "your music")
        for track in ("upbeat", "chill", "cinematic", "lofi", "lo-fi", "epic", "calm", "energetic", "hype", "phonk", "trap", "house", "moody"):
            if track in m and re.search(r"music|track|song|beat|vibe", m):
                t = {"lofi": "chill", "lo-fi": "chill", "calm": "chill", "epic": "cinematic", "moody": "cinematic",
                     "energetic": "upbeat", "hype": "hype", "phonk": "hype", "trap": "hype", "house": "upbeat"}.get(track, track)
                setp("music.enabled", True)
                setp("music.track", t, f"{t} music")
                break
        if re.search(r"\b(add|put|turn on)\b.*\bmusic\b", m) and not any(o["path"] == "music.track" for o in ops if o["op"] == "set"):
            setp("music.enabled", True, "music on")
        if re.search(r"music.*\b(louder|up|higher|more)\b|\b(louder|more)\b.*music", m):
            setp("music.volume", min(0.6, edl["music"]["volume"] * 1.5), "music louder")
        if re.search(r"music.*\b(quieter|softer|lower|down|less)\b|\b(quieter|softer|lower)\b.*music", m):
            setp("music.volume", max(0.04, edl["music"]["volume"] * 0.6), "music quieter")
        if re.search(r"\b(no|stop|don'?t)\b.*\bduck", m):
            setp("music.duck", False, "no ducking")

    # ---------- length & pacing
    mt = re.search(rf"\b(?:make it|cut it to|under|max|maximum|exactly|to|keep it(?: under)?)\s*{NUM}\s*(?:s|sec|secs|seconds?)\b", m) \
        or re.search(rf"\b{NUM}\s*(?:s|sec|secs|seconds?)\s*(?:long|max|video|version|cut|edit)?\b", m) if re.search(r"second|\bsec|\d+s\b", m) else None
    if mt:
        setp("cuts.target_duration", float(mt.group(1)), f"target {mt.group(1)}s")
    elif re.search(r"\b(shorter|tighter overall|trim it down|cut it down)\b", m):
        setp("cuts.target_duration", round(max(5.0, plan.duration * 0.75), 1), "shorter")
    elif re.search(r"\b(keep everything|full length|longer|don'?t shorten)\b", m):
        setp("cuts.target_duration", None, "no length limit")
        if edl["cuts"]["drop_sentences"]:
            ops.append({"op": "restore_sentences", "ids": list(edl["cuts"]["drop_sentences"])})

    ms = re.search(rf"\b{NUM}\s*x\b|\bspeed\s*(?:to|of|at)?\s*{NUM}", m)
    if ms:
        setp("speed", float(ms.group(1) or ms.group(2)), "speed set")
    elif re.search(r"\b(faster|speed (it )?up|quicker)\b", m) and not re.search(r"cut|pace|pacing|part (where|when)|\bhere\b|\bthis\b", m):
        setp("speed", round(edl["speed"] * 1.1, 2), "faster")
    elif re.search(r"\b(slower|slow (it )?down)\b", m) and not re.search(r"part (where|when)|\bhere\b|\bthis\b", m):
        setp("speed", round(edl["speed"] / 1.1, 2), "slower")

    if re.search(r"\b(snappier|tighter|punchier pacing|cut more|more aggressive|faster pace|faster pacing|fast paced)\b", m):
        setp("cuts.remove_silences", True)
        setp("cuts.min_silence", 0.25)
        setp("cuts.padding", 0.05, "tighter cuts")
    if re.search(r"\b(keep (the )?(pauses|silences?|breaths?)|less aggressive|more breathing room|too choppy|less choppy)\b", m):
        setp("cuts.min_silence", 0.9)
        setp("cuts.padding", 0.22, "gentler cuts")
    if re.search(r"\b(don'?t|do not|no)\b.*\bcut\b.*\b(silence|pauses)\b|\bkeep all (the )?silence", m):
        setp("cuts.remove_silences", False, "silences kept")
    if re.search(r"\bkeep (the |my )?(ums?|uhs?|fillers?)\b|\bdon'?t remove (the )?(ums?|fillers?)\b", m):
        setp("cuts.remove_fillers", False, "fillers kept")
    elif re.search(r"\bremove (the |all )?(ums?|uhs?|fillers?|filler words)\b", m):
        setp("cuts.remove_fillers", True, "fillers removed")
    if re.search(r"\bretakes?\b|\brepeated\b|\bsaid (it )?twice\b", m):
        setp("cuts.remove_retakes", not re.search(r"\bkeep\b", m), "retakes")

    # ---------- format
    for pat, plat in ((r"\btik ?tok\b", "tiktok"), (r"\breels?\b|\binstagram\b", "reels"), (r"\bshorts\b", "shorts"),
                      (r"\byoutube\b(?!.*shorts)|\bhorizontal\b|\blandscape\b|16:9|\bwidescreen\b", "youtube"),
                      (r"\bsquare\b|1:1", "square"), (r"4:5|\bportrait\b|\bfeed\b", "portrait"),
                      (r"\bvertical\b|9:16", "tiktok")):
        if re.search(pat, m):
            setp("format.platform", plat, f"{plat} format")
            break

    # ---------- zooms
    if re.search(r"\b(no|remove|without|stop)\b.*\bzoom", m):
        setp("zooms.enabled", False, "zooms off")
    else:
        mz = re.search(r"zoom (?:in )?on (?:the word )?[\"']?([\w' ]+?)[\"']?(?:$|[.,!])", m)
        if mz and _find_phrase(analysis, mz.group(1)):
            i, _ = _find_phrase(analysis, mz.group(1))
            ops.append({"op": "add_zoom", "word_id": i, "scale": 1.3})
            notes.append(f"zoom on '{mz.group(1)}'")
        elif re.search(r"\bmore zooms?\b|\bpunchier\b|\bmore dynamic\b|\bmore energy\b", m):
            setp("zooms.enabled", True)
            setp("zooms.cut_scale", min(1.3, edl["zooms"]["cut_scale"] + 0.06))
            setp("zooms.emphasis_scale", min(1.45, edl["zooms"]["emphasis_scale"] + 0.08), "more zoom")
        elif re.search(r"\bless zoom|\bsubtler zoom|\bzooms? (are )?too much\b", m):
            setp("zooms.cut_scale", max(1.04, edl["zooms"]["cut_scale"] - 0.05))
            setp("zooms.emphasis_scale", max(1.08, edl["zooms"]["emphasis_scale"] - 0.08), "less zoom")
        elif re.search(r"\b(add|turn on)\b.*\bzoom", m):
            setp("zooms.enabled", True, "zooms on")

    # ---------- reframe
    if re.search(r"\b(don'?t|no|stop)\b.*\b(track|follow|reframe)", m) or "keep it centered" in m:
        setp("reframe.enabled", False, "centred framing")
    elif re.search(r"\b(follow|track) (my |the )?face\b|\breframe\b", m):
        setp("reframe.enabled", True, "face tracking")

    # ---------- colour
    col = edl["color"]
    if re.search(r"\bbrighter\b|\btoo dark\b", m):
        setp("color.brightness", round(col["brightness"] + 0.06, 3), "brighter")
    if re.search(r"\bdarker\b|\btoo bright\b", m):
        setp("color.brightness", round(col["brightness"] - 0.06, 3), "darker")
    if re.search(r"\bwarmer\b|\bwarm (look|tone)\b|\bgolden\b", m):
        setp("color.warmth", round(col["warmth"] + 0.4, 2), "warmer")
    if re.search(r"\bcooler\b|\bcolder\b|\bcool (look|tone)\b", m):
        setp("color.warmth", round(col["warmth"] - 0.4, 2), "cooler")
    if re.search(r"\b(black and white|b&w|grayscale|greyscale|monochrome)\b", m):
        setp("color.saturation", 0.0, "black and white")
    elif re.search(r"\b(more saturated|more colou?rful|vibrant|pop more)\b", m):
        setp("color.saturation", round(col["saturation"] * 1.2, 2), "more colour")
    elif re.search(r"\b(less saturated|muted|desaturat)", m):
        setp("color.saturation", round(col["saturation"] * 0.8, 2), "muted colour")
    if re.search(r"\bmore contrast\b|\bcinematic look\b|\bpunchy colou?rs?\b", m):
        setp("color.contrast", round(col["contrast"] * 1.12, 2), "more contrast")
    if re.search(r"\b(no|turn off|disable)\b.*\b(colou?r correction|auto colou?r)\b", m):
        setp("color.auto", False, "auto colour off")

    # ---------- transitions
    tr_kind = next((k for k, pat in (("zoom", r"\bzoom transitions?\b"), ("whip", r"\bwhip( pans?)?\b"),
                                       ("slide", r"\bslide transitions?\b|\bslides?\b(?=.*transition)"),
                                       ("spin", r"\bspin( transitions?)?\b"), ("glitch", r"\bglitch( transitions?)?\b"))
                    if re.search(pat, m)), None)
    if tr_kind:
        setp("transitions.between_cuts", tr_kind, f"{tr_kind} transitions")
    elif re.search(r"\bcross ?fades?\b|\bsmooth transitions?\b|\bsofter cuts\b", m):
        setp("transitions.between_cuts", "crossfade", "crossfades")
    elif re.search(r"\bdip to white\b|\bwhite flash\b|\bflash\b", m):
        setp("transitions.between_cuts", "dip_white", "white flashes")
    elif re.search(r"\bdip to black\b|\bfade to black\b", m):
        setp("transitions.between_cuts", "dip_black", "dips to black")
    elif re.search(r"\bhard cuts?\b|\bno transitions?\b|\bjump cuts? only\b", m):
        setp("transitions.between_cuts", "cut", "hard cuts")
    if re.search(r"\bno fade", m):
        setp("transitions.fade_in", False)
        setp("transitions.fade_out", False, "no fades")

    # ---------- logo
    if re.search(r"\b(remove|hide|no)\b.*\blogo\b", m):
        setp("logo.enabled", False, "logo off")
    else:
        if re.search(r"\b(add|show|put|use)\b.*\blogo\b", m):
            setp("logo.asset", "uploaded")
            setp("logo.enabled", True, "logo on")
        for pos in ("top-left", "top-right", "bottom-left", "bottom-right"):
            if pos.replace("-", " ") in m or pos in m:
                setp("logo.position", pos, f"logo {pos}")
                break
        if re.search(r"\b(bigger|larger)\b.*\blogo\b|\blogo\b.*\bbigger\b", m):
            setp("logo.size", min(0.4, edl["logo"]["size"] * 1.3), "bigger logo")
        if re.search(r"\bsmaller\b.*\blogo\b|\blogo\b.*\bsmaller\b", m):
            setp("logo.size", max(0.06, edl["logo"]["size"] * 0.75), "smaller logo")

    # ---------- audio
    if re.search(r"\b(voice|my voice|speech)\b.*\blouder\b", m):
        setp("audio.voice_volume", min(2.5, edl["audio"]["voice_volume"] * 1.25), "voice louder")

    # ---------- cutting specific content
    mr = re.search(r"(?:from|between)\s*(\d+:\d+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:s|sec)?\s*(?:to|and|-)\s*(\d+:\d+(?:\.\d+)?|\d+(?:\.\d+)?)", m)
    if mr and re.search(r"\b(cut|remove|delete|drop)\b", m):
        ops.append({"op": "remove_range", "start": _time(mr.group(1)), "end": _time(mr.group(2))})
        notes.append(f"cut {mr.group(1)}–{mr.group(2)}")
    else:
        ma = re.search(r"\bat\s*(\d+:\d+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:s|sec)?\b", m)
        if ma and re.search(r"\b(cut|remove|delete)\b", m):
            t = _time(ma.group(1))
            # cut the word spoken at that moment of the CURRENT video
            hit = next((w for w in plan.words if w["out_start"] - 0.15 <= t <= w["out_end"] + 0.15), None)
            if hit:
                ops.append({"op": "remove_words", "from_word": hit["id"], "to_word": hit["id"]})
                notes.append(f"cut '{hit['text']}'")
    mq = re.search(r"\b(?:cut|remove|delete|drop)\b(?: the part (?:where|when) i say| the (?:line|sentence|bit|word)s?)?\s*[\"'“](.+?)[\"'”]", message, re.I) \
        or re.search(r"\b(?:cut|remove|delete|drop) the part (?:where|when) i say (.+?)(?:$|[.!?])", message, re.I)
    if mq:
        hit = _find_phrase(analysis, mq.group(1))
        if hit:
            a, b = hit
            sid = analysis["words"][a].get("sentence")
            sent = analysis["sentences"][sid] if sid is not None else None
            if sent and len(sent["word_ids"]) - (b - a + 1) <= 2 and "part where" in m:
                ops.append({"op": "drop_sentences", "ids": [sid]})
            else:
                ops.append({"op": "remove_words", "from_word": a, "to_word": b})
            notes.append(f"cut \"{mq.group(1)}\"")
    msent = re.search(r"\b(cut|remove|drop|delete) the (first|last|second|third) (sentence|line)\b", m)
    if msent and analysis.get("sentences"):
        kept = [s["id"] for s in analysis["sentences"] if s["id"] not in plan.dropped_sentences and not s.get("filler_only")]
        idx = {"first": 0, "second": 1, "third": 2, "last": -1}[msent.group(2)]
        if kept and (idx < len(kept)):
            ops.append({"op": "drop_sentences", "ids": [kept[idx]]})
            notes.append(f"{msent.group(2)} sentence cut")

    # ================= V2 =================
    def at_src() -> float | None:
        if at is None:
            return None
        for sg in plan.segments:
            if sg.out_start - 1e-6 <= at <= sg.out_end + 1e-6:
                return sg.src_at(at)
        return None
    here = bool(re.search(r"\b(here|this|that|now|right there)\b", m)) and at is not None

    def phrase_src(text_after: str):
        hit = _find_phrase(analysis, text_after)
        if hit:
            w0, w1 = analysis["words"][hit[0]], analysis["words"][hit[1]]
            return w0["start"], w1["end"]
        return None
    # looks + effects
    for look, pat in (("cinematic", r"\bcinematic\b(?! music)"), ("teal_orange", r"\bteal (and )?orange\b"),
                      ("vintage", r"\bvintage|retro\b"), ("bw", r"\bblack (and|&) white\b|\bb&w\b|\bmonochrome\b"),
                      ("vibrant", r"\bvibrant\b|\bpop(ping)? colou?rs?\b"), ("moody", r"\bmoody|dark look\b"),
                      ("pastel", r"\bpastel\b"), ("warm", r"\bwarm (look|grade|colou?rs?)\b"),
                      ("cool", r"\bcool (look|grade|colou?rs?)\b")):
        if re.search(pat, m) and not re.search(r"\bmusic\b", m):
            setp("look.preset", look, f"{look.replace('_', ' ')} look")
            break
    if re.search(r"\b(no|remove|clear) (look|grade|filter)s?\b|\bnatural colou?rs?\b", m):
        setp("look.preset", "none", "natural colour")
    if re.search(r"\bvhs\b", m):
        setp("effects.vhs", not re.search(r"\bno vhs\b", m), "VHS effect")
    if re.search(r"\bfilm (look|grain|effect)\b|\bfilmic\b", m):
        setp("effects.film", True, "film look")
    elif re.search(r"\bgrain\b", m):
        setp("effects.grain", 0.0 if re.search(r"\bno grain\b", m) else 0.35, "grain")
    if re.search(r"\bvignette\b", m):
        setp("effects.vignette", 0.0 if re.search(r"\bno vignette\b", m) else 0.5, "vignette")
    # background
    if re.search(r"\b(blur|soften) (the |my )?background\b|\bbackground blur\b|\bportrait mode\b", m):
        setp("background.mode", "blur", "background blurred")
    elif re.search(r"\b(remove|replace|change) (the |my )?background\b|\bbackground (to|color|colour)\b", m):
        setp("background.mode", "color")
        for name, hexv in COLORS.items():
            if re.search(rf"\b{name}\b", m):
                setp("background.color", hexv)
                break
        notes.append("background replaced")
    elif re.search(r"\b(keep|restore|normal|original) background\b", m):
        setp("background.mode", "none", "original background")
    if re.search(r"\bgreen ?screen\b|\bchroma\b", m):
        setp("chroma.enabled", not re.search(r"\bno green ?screen\b", m), "green screen removed")
    # privacy, camera
    if re.search(r"\bblur (the |all )?faces?\b|\bhide (the |their )?faces?\b|\banonymi[sz]e\b", m):
        setp("privacy.blur_faces", True, "faces blurred")
    elif re.search(r"\b(unblur|show) (the )?faces?\b", m):
        setp("privacy.blur_faces", False, "faces visible")
    if re.search(r"\bstabili[sz]e|\bshaky|\bsteady\b", m):
        setp("stabilize", not re.search(r"\b(don'?t|no) stabili", m), "stabilized")
    mr2 = re.search(r"\b(?:rotate|tilt|level)\b.*?(-?\d+(?:\.\d+)?)\s*(?:degrees|degree|deg|°)?\s*(left|right|counter|anti)?", m)
    if mr2:
        deg = float(mr2.group(1)) * (-1 if (mr2.group(2) or "") in ("left", "counter", "anti") else 1)
        setp("rotate", deg, f"rotated {deg:g}°")
    elif re.search(r"\b(straighten|level) (it|the horizon|the video)\b|\bcrooked\b", m):
        setp("rotate", 0.0, "level")
    # graphics
    if re.search(r"\bprogress bar\b", m):
        setp("progress_bar.enabled", not re.search(r"\b(no|remove) progress\b", m), "progress bar")
    if re.search(r"\bemojis?\b", m):
        setp("emojis.enabled", not re.search(r"\b(no|remove|without) emojis?\b", m), "emojis")
    mt2 = re.search(r"\b(?:add |put )?(?:a )?title(?: card)?(?: that says| saying|:)?\s*[\"“']([^\"”']+)[\"”']", message, re.I)
    if mt2:
        setp("title.text", mt2.group(1).strip())
        setp("title.enabled", True, "title card")
    elif re.search(r"\b(no|remove) title\b", m):
        setp("title.enabled", False, "title removed")
    ml3 = re.search(r"\b(?:name tag|lower third|name)\s*(?:for|:|with)?\s*[\"“']([^\"”']+)[\"”'](?:\s*,?\s*[\"“']([^\"”']+)[\"”'])?", message, re.I)
    if ml3 and re.search(r"name tag|lower third|add (my )?name", m):
        setp("lower_third.name", ml3.group(1).strip())
        if ml3.group(2):
            setp("lower_third.subtitle", ml3.group(2).strip())
        setp("lower_third.enabled", True, "name tag")
    elif re.search(r"\b(no|remove) (name tag|lower third)\b", m):
        setp("lower_third.enabled", False, "name tag removed")
    mc = re.search(r"\b(?:cta|call to action|end card|ending)(?: that says| saying|:)?\s*[\"“']([^\"”']+)[\"”']", message, re.I)
    if mc:
        setp("cta.text", mc.group(1).strip())
        setp("cta.enabled", True, "end card")
    elif re.search(r"\b(add|put) (a |an )?(cta|call to action|end card|follow button)\b", m):
        setp("cta.enabled", True, "end card")
    elif re.search(r"\b(no|remove) (cta|call to action|end card)\b", m):
        setp("cta.enabled", False, "end card removed")
    # story + pacing
    if re.search(r"\b(hook first|start with (the )?(best|strongest)|best (part|line) first|stronger (hook|opening|start))\b", m):
        setp("cuts.hook_first", True, "strongest line first")
    for pace, pat in (("calm", r"\b(calm|calmer|relaxed|slow(er)? pac)"), ("fast", r"\b(fast[- ]paced|faster pace|more energy|energetic)\b"),
                      ("hyper", r"\b(hyper|crazy fast|tiktok pace|maximum energy)\b"), ("normal", r"\bnormal pace\b")):
        if re.search(pat, m):
            setp("cuts.pace", pace, f"{pace} pace")
            break
    if re.search(r"\bpattern interrupts?\b|\bkeep it moving\b|\bmore movement\b", m):
        setp("zooms.interrupts", 3.0, "pattern interrupts")
    if re.search(r"\bj[- ]?cuts?\b|\baudio (leads|first)\b", m):
        setp("cuts.jcut", 0.2, "J-cuts")
    elif re.search(r"\bl[- ]?cuts?\b", m):
        setp("cuts.jcut", -0.2, "L-cuts")
    if re.search(r"\b(keep|include) (the )?(bad|blurry|dark) (clips|takes)\b", m):
        setp("cuts.drop_bad_clips", False, "kept every clip")
    # time effects at a phrase or "here"
    mph = re.search(r"(?:part|bit) (?:where|when) i say [\"“']?(.+?)[\"”']?(?:$|[.!?])", message, re.I)
    span = phrase_src(mph.group(1)) if mph else None
    if span is None and here and at_src() is not None:
        span = (at_src(), at_src() + 1.5)
    if span and re.search(r"\b(speed( it)? up|faster|fast forward|ramp)\b", m):
        ops.append({"op": "set", "path": "speed_ramps",
                    "value": edl.get("speed_ramps", []) + [{"at": span[0], "duration": span[1] - span[0], "speed": 2.0}]})
        notes.append("sped up that part")
    elif span and re.search(r"\b(slow( it)? down|slow[- ]?mo|slower)\b", m):
        ops.append({"op": "set", "path": "speed_ramps",
                    "value": edl.get("speed_ramps", []) + [{"at": span[0], "duration": span[1] - span[0], "speed": 0.5}]})
        notes.append("slowed that part")
    if re.search(r"\bfreeze\b", m) and (span or here):
        t0 = span[0] if span else at_src()
        ops.append({"op": "set", "path": "freezes", "value": edl.get("freezes", []) + [{"at": t0, "duration": 0.8}]})
        notes.append("freeze frame")
    if re.search(r"\b(reverse|rewind|boomerang)\b", m) and (span or here):
        t0 = span[0] if span else at_src()
        ops.append({"op": "set", "path": "reverses", "value": edl.get("reverses", []) + [{"at": t0, "duration": 1.2}]})
        notes.append("boomerang")
    if here and re.search(r"\b(cut|remove|delete)\b", m) and not any(o["op"] in ("remove_words", "remove_range") for o in ops):
        hit = next((w for w in plan.words if w["out_start"] - 0.2 <= at <= w["out_end"] + 0.2), None)
        if hit:
            ops.append({"op": "remove_words", "from_word": hit["id"], "to_word": hit["id"]})
            notes.append(f"cut '{hit['text']}'")
    if here and re.search(r"\bzoom\b", m) and not any(o["op"] == "add_zoom" for o in ops):
        hit = min(plan.words, key=lambda w: abs(w["out_start"] - at)) if plan.words else None
        if hit:
            ops.append({"op": "add_zoom", "word_id": hit["id"], "scale": 1.3})
            notes.append("zoom there")
    # audio
    if re.search(r"\b(clean( up)?|fix|improve|enhance) (the |my )?(audio|sound|voice|mic)\b|\b(background )?noise\b|\becho\b|\bstudio (sound|quality)\b", m):
        setp("audio.enhance", not re.search(r"\b(no|turn off) (audio )?(clean|enhance)", m), "audio cleaned up")
    if re.search(r"\bbleep|\bcensor|\bswear", m):
        setp("audio.bleep", not re.search(r"\b(don'?t|no) (bleep|censor)", m), "bleeps")
    if re.search(r"\b(sound effects?|sfx|whooshes|pops)\b", m):
        setp("audio.sfx", not re.search(r"\b(no|remove|without) (sound effects?|sfx)\b", m), "sound effects")
    if re.search(r"\b(beat sync|on the beat|sync to (the )?music)\b", m):
        setp("zooms.beat_sync", True, "synced to the beat")
    # output size
    for res in ("720p", "1080p", "1440p", "4k"):
        if res in m:
            setp("export.resolution", res, res)
            break

    if re.search(r"\b(start over|reset( everything)?|back to default)\b", m):
        ops = [{"op": "reset"}]
        notes = ["reset to the default edit"]

    if re.search(r"\bdraft\b", m):
        setp("export.quality", "draft", "draft quality")
    elif re.search(r"\b(high quality|full quality|hd|final)\b", m):
        setp("export.quality", "high", "high quality")

    if not ops:
        return {"reply": "I didn't catch an edit in that. Try things like \"make it 30 seconds\", \"karaoke "
                         "captions\", \"chill music\", \"cut the part where I say ...\", \"warmer\", "
                         "\"more zooms\" or \"make it square\".", "ops": []}
    return {"reply": "Done: " + ", ".join(dict.fromkeys(notes)) + "." if notes else "Done.", "ops": ops}
