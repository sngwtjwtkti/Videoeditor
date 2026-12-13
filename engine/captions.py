"""Captions: kept words -> styled, animated ASS subtitles (burned in by FFmpeg/libass),
plus SRT and VTT files for closed captions."""
from __future__ import annotations

from .config import CAPTION_STYLES, PLATFORMS


def _ass_color(hex_color: str, alpha: float = 0.0) -> str:
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        r, g, b = 255, 255, 255
    a = int(round(max(0.0, min(1.0, alpha)) * 255))
    return f"&H{a:02X}{b:02X}{g:02X}{r:02X}"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def style_for(edl: dict) -> dict:
    st = dict(CAPTION_STYLES[edl["captions"]["style"]])
    st.update(edl["captions"].get("overrides") or {})
    return st


def group_words(words: list[dict], per_group: int, max_dur: float = 2.6) -> list[list[dict]]:
    groups, cur = [], []
    for i, w in enumerate(words):
        if cur:
            gap = w["out_start"] - cur[-1]["out_end"]
            too_long = w["out_end"] - cur[0]["out_start"] > max_dur
            new_seg = w.get("segment") != cur[-1].get("segment") and gap > 0.25
            if len(cur) >= per_group or gap > 0.6 or too_long or new_seg:
                groups.append(cur)
                cur = []
        cur.append(w)
        if w["text"][-1:] in ".!?" or (w["text"][-1:] in ",;:" and len(cur) >= 2):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _word_text(w: dict, upper: bool) -> str:
    t = w["text"].strip()
    if upper:
        t = t.upper()
    return _esc(t)


def build_ass(edl: dict, words: list[dict], width: int, height: int, face_fn=None, duration: float | None = None) -> str:
    st = style_for(edl)
    safe = PLATFORMS[edl["format"]["platform"]]["safe"]
    base = min(width, height) * 1.25
    size = max(18, int(round(st["size"] * base)))
    outline = round(st.get("stroke", 0) * base, 1)
    shadow = round(st.get("shadow", 0) * base, 1)
    pos = edl["captions"]["position"]
    if pos == "lower":
        align, margin_v = 2, int(height * (safe["bottom"] + 0.10))
    elif pos == "middle":
        align, margin_v = 5, 0
    else:
        align, margin_v = 8, int(height * (safe["top"] + 0.06))
    margin_l = int(width * max(safe["left"], 0.05))
    margin_r = int(width * max(safe["right"], 0.05))

    primary = _ass_color(st["color"])
    highlight = _ass_color(st["highlight_color"])
    accent = st["highlight_color"] if st["highlight_color"].upper() not in ("#FFFFFF", "#FFF") else "#FFE600"
    outline_c = _ass_color(st.get("stroke_color", "#000000"))
    back = _ass_color("#000000", 0.45)
    border_style = 1
    if st.get("box"):
        border_style = 3
        outline_c = _ass_color(st.get("box_color", "#000000"), 1 - float(st.get("box_opacity", 0.65)))
        back = outline_c
        outline = round(size * 0.22, 1)
        shadow = 0
    secondary = primary
    if st["animate"] == "karaoke":
        # karaoke: text starts in Secondary, fills with Primary as each word is spoken
        primary, secondary = highlight, _ass_color(st["color"])

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{st['font']},{size},{primary},{secondary},{outline_c},{back},0,0,0,0,100,100,{round(size*0.02,1)},0,{border_style},{outline},{shadow},{align},{margin_l},{margin_r},{margin_v},1
Style: Title,Anton,{int(base*0.14)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,{round(base*0.008,1)},{round(base*0.006,1)},5,{margin_l},{margin_r},0,1
Style: L3Name,Montserrat ExtraBold,{int(base*0.062)},&H00FFFFFF,&H00FFFFFF,{_ass_color(accent)},&H00000000,0,0,0,0,100,100,0,0,3,{round(base*0.014,1)},0,1,{int(width*0.07)},{margin_r},{int(height*(safe['bottom'] + 0.27))},1
Style: L3Sub,Montserrat SemiBold,{int(base*0.042)},&H00222222,&H00222222,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,3,{round(base*0.010,1)},0,1,{int(width*0.07)},{margin_r},{int(height*(safe['bottom'] + 0.27)) - int(base*0.085)},1
Style: CTA,Montserrat ExtraBold,{int(base*0.075)},&H00111111,&H00111111,{_ass_color(accent)},&H00000000,0,0,0,0,100,100,0,0,3,{round(base*0.02,1)},0,5,{margin_l},{margin_r},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    upper = bool(st.get("uppercase"))
    groups = group_words(words, int(st["words_per_group"]))
    cap_top = 1 - (margin_v / height) - 2.3 * size / height  # where a 2-line lower caption starts
    moved = 0
    for gi, g in enumerate(groups):
        g_start = g[0]["out_start"]
        g_end = g[-1]["out_end"]
        nxt = groups[gi + 1][0]["out_start"] if gi + 1 < len(groups) else g_end + 0.6
        g_end = max(g_end, min(nxt, g_end + 0.35))  # linger briefly, never overlap the next group
        anim = st["animate"]
        place = ""
        if face_fn and pos == "lower" and edl["captions"].get("avoid_faces", True):
            fy, fh = face_fn((g_start + g_end) / 2)
            if fy + fh * 0.75 > cap_top:  # the chin would be under the captions: move them up
                place = "{\\an8}"
                moved += 1
        upper_mv = int(height * (safe["top"] + 0.08))
        if anim == "pop":
            for wi, w in enumerate(g):
                a = w["out_start"] if wi else g_start
                b = g[wi + 1]["out_start"] if wi + 1 < len(g) else g_end
                if b <= a:
                    continue
                parts = []
                for wj, w2 in enumerate(g):
                    txt = _word_text(w2, upper)
                    if wj == wi:
                        parts.append("{\\c" + highlight + "&\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}"
                                     + txt + "{\\c" + primary + "&\\fscx100\\fscy100}")
                    else:
                        parts.append(txt)
                intro = "{\\fad(40,0)}" if wi == 0 else ""
                lines.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Cap,,0,0,{upper_mv if place else 0},,{place}{intro}" + " ".join(parts))
        elif anim == "karaoke":
            parts = []
            t = g_start
            for w in g:
                lead = max(0, int(round((w["out_start"] - t) * 100)))
                dur = max(1, int(round((w["out_end"] - w["out_start"]) * 100)))
                if lead:
                    parts.append("{\\k" + str(lead) + "}")
                parts.append("{\\kf" + str(dur) + "}" + _word_text(w, upper) + " ")
                t = w["out_end"]
            lines.append(f"Dialogue: 0,{_ts(g_start)},{_ts(g_end)},Cap,,0,0,{upper_mv if place else 0},,{place}{{\\fad(60,60)}}" + "".join(parts).strip())
        else:
            pop = "{\\fscx108\\fscy108\\t(0,100,\\fscx100\\fscy100)}" if st["font"] == "Anton" else "{\\fad(60,40)}"
            text = " ".join(_word_text(w, upper) for w in g)
            lines.append(f"Dialogue: 0,{_ts(g_start)},{_ts(g_end)},Cap,,0,0,{upper_mv if place else 0},,{place}{pop}{text}")
    D = duration or (words[-1]["out_end"] + 0.5 if words else 5.0)
    ti = edl.get("title") or {}
    if ti.get("enabled") and ti.get("text"):
        d = min(ti["duration"], D)
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(d)},Title,,0,0,0,,{{\\fad(120,200)\\fscx120\\fscy120\\t(0,260,\\fscx100\\fscy100)}}"
                     + _esc(ti["text"].upper()))
    l3 = edl.get("lower_third") or {}
    if l3.get("enabled") and (l3.get("name") or l3.get("subtitle")):
        a = l3["at"]
        if ti.get("enabled") and ti.get("text"):
            a = max(a, ti["duration"] + 0.2)  # never on top of the title card
        b = min(D, a + l3["duration"])
        if l3.get("name"):
            lines.append(f"Dialogue: 3,{_ts(a)},{_ts(b)},L3Name,,0,0,0,,{{\\fad(150,200)\\fscx85\\fscy85\\t(0,220,\\fscx100\\fscy100)}}" + _esc(l3["name"]))
        if l3.get("subtitle"):
            lines.append(f"Dialogue: 3,{_ts(a + 0.12)},{_ts(b)},L3Sub,,0,0,0,,{{\\fad(150,200)}}" + _esc(l3["subtitle"]))
    cta = edl.get("cta") or {}
    if cta.get("enabled") and cta.get("text"):
        a = max(0.0, D - cta["duration"])
        lines.append(f"Dialogue: 4,{_ts(a)},{_ts(D)},CTA,,0,0,0,,{{\\pos({width // 2},{int(height * 0.40)})\\fscx40\\fscy40"
                     f"\\t(0,220,\\fscx108\\fscy108)\\t(220,320,\\fscx100\\fscy100)\\fad(0,150)}}" + _esc(cta["text"]))
    return header + "\n".join(lines) + "\n"


def _sub_ts(t: float, sep: str) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def build_srt(words: list[dict]) -> str:
    out = []
    for i, (g, a, b) in enumerate(_cues(words), 1):
        text = " ".join(w["text"].strip() for w in g)
        out.append(f"{i}\n{_sub_ts(a, ',')} --> {_sub_ts(b, ',')}\n{text}\n")
    return "\n".join(out)


def _cues(words: list[dict]):
    groups = group_words(words, 7, max_dur=4.0)
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0]["out_start"] if i + 1 < len(groups) else 1e9
        yield g, g[0]["out_start"], min(g[-1]["out_end"] + 0.2, nxt)


def build_vtt(words: list[dict]) -> str:
    out = ["WEBVTT\n"]
    for g, a, b in _cues(words):
        text = " ".join(w["text"].strip() for w in g)
        out.append(f"{_sub_ts(a, '.')} --> {_sub_ts(b, '.')}\n{text}\n")
    return "\n".join(out)
