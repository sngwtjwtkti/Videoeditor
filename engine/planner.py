"""Planner: EDL + analysis -> an exact output timeline.

Everything here is pure math on data (no video touched), so it is fast and testable.
The renderer only follows what the plan says.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .config import PACES, WORK_FPS

STOPWORDS = set("""a an and are as at be but by for from has have i if in into is it its me my of on or our so
that the their them then there these they this to too was we were what when where which who will with you your
just really very can do does did not no yes get got all about also more most than out up some one now""".split())


@dataclass
class Segment:
    src_start: float
    src_end: float
    out_start: float = 0.0
    out_end: float = 0.0
    speed: float = 1.0
    kind: str = "normal"   # normal | freeze (holds src_start) | reverse (plays src range backwards)
    hold: float = 0.0      # freeze length in output seconds

    @property
    def src_dur(self) -> float:
        return self.src_end - self.src_start

    @property
    def out_len(self) -> float:
        return self.hold if self.kind == "freeze" else self.src_dur / self.speed

    def src_at(self, t_out: float) -> float:
        """Source time shown at output time t_out (inside this segment)."""
        off = (t_out - self.out_start) * self.speed
        if self.kind == "freeze":
            return self.src_start
        if self.kind == "reverse":
            return max(self.src_start, self.src_end - off)
        return min(self.src_end, self.src_start + off)


@dataclass
class Plan:
    segments: list[Segment]
    duration: float
    speed: float
    words: list[dict] = field(default_factory=list)       # kept words with out_start/out_end
    removed: list[dict] = field(default_factory=list)     # what was cut and why (for explanations / UI)
    emphasis_word_ids: list[int] = field(default_factory=list)
    dropped_sentences: list[int] = field(default_factory=list)
    hook_sentence: int | None = None
    beats: list[float] = field(default_factory=list)       # music beat times (output seconds), set by renderer
    image_spans: list[tuple[float, float]] = field(default_factory=list)  # photo clips (source seconds)

    def to_dict(self) -> dict:
        return {"duration": round(self.duration, 3), "speed": self.speed,
                "segments": [{"src_start": s.src_start, "src_end": s.src_end, "kind": s.kind, "speed": s.speed,
                              "out_start": round(s.out_start, 3), "out_end": round(s.out_end, 3)}
                             for s in self.segments],
                "removed": self.removed, "emphasis_word_ids": self.emphasis_word_ids,
                "dropped_sentences": self.dropped_sentences, "word_count": len(self.words),
                "hook_sentence": self.hook_sentence}

    def src_to_out(self, t: float) -> float | None:
        for s in self.segments:
            if s.kind == "normal" and s.src_start - 1e-6 <= t <= s.src_end + 1e-6:
                return s.out_start + (t - s.src_start) / s.speed
        return None


# ------------------------------------------------------------------ interval helpers
def _merge(iv: list[tuple[float, float]], gap: float = 0.0) -> list[tuple[float, float]]:
    iv = sorted((a, b) for a, b in iv if b > a)
    out: list[list[float]] = []
    for a, b in iv:
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _subtract(base: list[tuple[float, float]], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out = []
    cuts = _merge(cuts)
    for a, b in base:
        cur = a
        for c, d in cuts:
            if d <= cur or c >= b:
                continue
            if c > cur:
                out.append((cur, c))
            cur = max(cur, d)
        if cur < b:
            out.append((cur, b))
    return out


def _total(iv) -> float:
    return sum(b - a for a, b in iv)


# ------------------------------------------------------------------ detections
def silence_ranges(analysis: dict, threshold_db: float, min_silence: float) -> list[tuple[float, float]]:
    db = np.asarray(analysis["loudness"]["db"], dtype=np.float32)
    hop = analysis["loudness"]["hop"]
    if db.size == 0:
        return []
    floor, speech = np.percentile(db, 10), np.percentile(db, 90)
    # adapt to the recording: never below the room noise, never into the speech level
    thr = float(min(max(threshold_db, floor + 4.0), speech - 8.0))
    # light smoothing so single loud clicks don't split a pause
    k = 5
    sm = np.convolve(db, np.ones(k) / k, mode="same")
    quiet = sm < thr
    out, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * hop >= min_silence:
                out.append((start * hop, i * hop))
            start = None
    if start is not None and (len(quiet) - start) * hop >= min_silence:
        out.append((start * hop, len(quiet) * hop))
    return out


def filler_ranges(words: list[dict], keep: set[int], pad: float) -> list[tuple[float, float, int]]:
    """Cut each filler (and the hesitation around it) up to the neighbouring real words."""
    out = []
    n = len(words)
    i = 0
    while i < n:
        if not words[i].get("filler") or words[i]["id"] in keep:
            i += 1
            continue
        j = i
        while j + 1 < n and words[j + 1].get("filler") and words[j + 1]["id"] not in keep:
            j += 1
        prev_end = words[i - 1]["end"] if i > 0 else None
        next_start = words[j + 1]["start"] if j + 1 < n else None
        a = words[i]["start"] - 0.12
        b = words[j]["end"] + 0.18
        if prev_end is not None and words[i]["start"] - prev_end < 2.5:
            a = min(a, prev_end + pad)
            a = max(a, prev_end + 0.02)
        if next_start is not None and next_start - words[j]["end"] < 2.5:
            b = max(b, next_start - pad)
            b = min(b, next_start - 0.02)
        if b > a:
            for k in range(i, j + 1):
                out.append((a, b, words[k]["id"]))
        i = j + 1
    return out


def retake_sentences(sentences: list[dict], words: list[dict]) -> list[int]:
    """A sentence that is (mostly) repeated by the next one is a retake: drop the first try."""
    def toks(s):
        return [re.sub(r"[^a-z']", "", words[i]["text"].lower()) for i in s["word_ids"] if not words[i].get("filler")]

    drop = []
    for a, b in zip(sentences, sentences[1:]):
        ta, tb = toks(a), toks(b)
        if len(ta) < 3 or not tb:
            continue
        sa, sb = set(ta), set(tb)
        overlap = len(sa & sb) / max(1, len(sa))
        prefix = sum(1 for x, y in zip(ta, tb) if x == y) / len(ta)
        if overlap >= 0.7 or prefix >= 0.6:
            drop.append(a["id"])
    return drop


def sentence_scores(sentences: list[dict], words: list[dict]) -> dict[int, float]:
    """Free heuristic of how much each sentence matters (the Claude brain can override
    by setting cuts.drop_sentences explicitly)."""
    scores = {}
    last = len(sentences) - 1
    for s in sentences:
        ws = [words[i] for i in s["word_ids"] if not words[i].get("filler")]
        content = [w for w in ws if re.sub(r"[^a-z']", "", w["text"].lower()) not in STOPWORDS]
        score = len(content) * 1.0 + 0.3 * len(ws)
        score *= float(np.mean([w.get("prob", 1) for w in ws])) if ws else 0
        if s["id"] == 0:
            score += 100  # the hook
        if s["id"] == last:
            score += 50   # the ending / call to action
        if s.get("filler_only"):
            score = -1
        scores[s["id"]] = score
    return scores


def pick_emphasis(words: list[dict], kept_ids: set[int], min_gap: float = 3.0) -> list[int]:
    """One strong word per few seconds: long, meaningful, confidently heard."""
    cands = []
    for w in words:
        if w["id"] not in kept_ids or w.get("filler"):
            continue
        t = re.sub(r"[^a-z']", "", w["text"].lower())
        if t in STOPWORDS or len(t) < 4:
            continue
        score = len(t) + (3 if w["text"][-1:] in "!." else 0) + 2 * w.get("prob", 1)
        cands.append((score, w))
    chosen: list[dict] = []
    for score, w in sorted(cands, key=lambda x: -x[0]):
        if all(abs(w["start"] - c["start"]) >= min_gap for c in chosen):
            chosen.append(w)
    return sorted(c["id"] for c in chosen)


# ------------------------------------------------------------------ the plan
def hook_score(sentence: dict, words: list[dict]) -> float:
    """How well a line works as an opener: bold claims, numbers, questions, 'you', short and punchy."""
    ws = [words[i] for i in sentence["word_ids"] if not words[i].get("filler")]
    if len(ws) < 3:
        return -1
    text = " ".join(w["text"] for w in ws).lower()
    toks = [re.sub(r"[^a-z0-9']", "", w["text"].lower()) for w in ws]
    content = [t for t in toks if t and t not in STOPWORDS]
    score = len(content) * 0.8
    score += 3 * bool(re.search(r"\d", text)) + 3 * text.rstrip().endswith("?") + 2 * text.rstrip().endswith("!")
    score += 2 * sum(t in ("you", "your") for t in toks)
    score += 3 * bool(re.search(r"\b(never|always|secret|mistake|stop|nobody|everyone|most people|biggest|best|worst|"
                                 r"how to|why|truth|actually|hard|easy|free|money|million)\b", text))
    if len(ws) > 22:
        score -= (len(ws) - 22) * 0.5
    return score


def build_plan(edl: dict, analysis: dict) -> Plan:
    import copy as _copy
    edl = _copy.deepcopy(edl)
    if edl["cuts"].get("pace"):
        ms, pad_, cut_s, emph_s, intr = PACES[edl["cuts"]["pace"]]
        edl["cuts"]["min_silence"], edl["cuts"]["padding"] = ms, pad_
        edl["zooms"]["cut_scale"], edl["zooms"]["emphasis_scale"] = cut_s, emph_s
        if not edl["zooms"].get("interrupts"):
            edl["zooms"]["interrupts"] = intr
    cuts = edl["cuts"]
    words = analysis.get("words", [])
    sentences = analysis.get("sentences", [])
    dur = float(analysis["duration"])
    pad = cuts["padding"]
    speed = float(edl.get("speed", 1.0))
    keep_words = set(cuts.get("keep_words") or [])

    start = min(max(0.0, cuts["trim_start"]), dur)
    end = min(cuts["trim_end"] or dur, dur)
    base = [(start, end)] if end > start else [(0.0, dur)]

    removals: list[tuple[float, float]] = []
    removed_info: list[dict] = []

    if cuts["remove_silences"]:
        for a, b in silence_ranges(analysis, cuts["silence_threshold_db"], cuts["min_silence"]):
            a2 = a + pad if a > 0.01 else a          # keep a little breath after speech
            b2 = b - pad if b < dur - 0.01 else b    # and before the next word
            if b2 - a2 > 0.05:
                removals.append((a2, b2))
                removed_info.append({"reason": "silence", "start": round(a2, 3), "end": round(b2, 3)})

    if cuts["remove_fillers"]:
        for a, b, wid in filler_ranges(words, keep_words, pad / 2):
            removals.append((a, b))
            removed_info.append({"reason": "filler", "word": words[wid]["text"], "word_id": wid,
                                 "start": round(a, 3), "end": round(b, 3)})

    dropped = set(cuts.get("drop_sentences") or [])
    if cuts["remove_fillers"]:
        dropped |= {s["id"] for s in sentences if s.get("filler_only")}
    if cuts["remove_retakes"]:
        dropped |= set(retake_sentences(sentences, words))

    def sentence_range(sid: int) -> tuple[float, float]:
        s = sentences[sid]
        nxt = sentences[sid + 1]["start"] if sid + 1 < len(sentences) else s["end"] + 0.3
        return (s["start"] - 0.05, min(nxt - 0.02, s["end"] + 0.3))

    for sid in sorted(dropped):
        if 0 <= sid < len(sentences):
            a, b = sentence_range(sid)
            removals.append((a, b))
            removed_info.append({"reason": "sentence", "sentence_id": sid, "text": sentences[sid]["text"],
                                 "start": round(a, 3), "end": round(b, 3)})

    for a, b in cuts["removed_ranges"]:
        removals.append((a, b))
        removed_info.append({"reason": "manual", "start": a, "end": b})

    if cuts.get("drop_bad_clips", True):
        spans = analysis.get("clips") or []
        if len(spans) > 1:  # never empty a single-clip project
            for sp in spans:
                if sp.get("bad"):
                    removals.append((sp["start"], sp["end"]))
                    removed_info.append({"reason": "bad_clip", "clip": sp["index"], "why": sp.get("bad"),
                                         "start": sp["start"], "end": sp["end"]})

    kept_force = [(a, b) for a, b in cuts["kept_ranges"]]
    # photos and speech-free b-roll have no words to keep: never let silence removal delete them
    for sp in analysis.get("clips") or []:
        if not sp.get("bad") and (sp.get("kind") == "image" or sp.get("speech", 1.0) < 0.05):
            kept_force.append((sp["start"] + 0.02, sp["end"] - 0.02))
    removals = _subtract(_merge(removals), kept_force)
    keep = _subtract(base, removals)

    # target length: drop the weakest sentences until it fits
    target = cuts.get("target_duration")
    if target and sentences:
        scores = sentence_scores(sentences, words)
        order = sorted((sid for sid in scores if sid not in dropped), key=lambda s: scores[s])
        protected = {0, len(sentences) - 1}
        for sid in order:
            if _total(keep) / speed <= target:
                break
            if sid in protected and len(order) > 2:
                continue
            a, b = sentence_range(sid)
            dropped.add(sid)
            removed_info.append({"reason": "length", "sentence_id": sid, "text": sentences[sid]["text"],
                                 "start": round(a, 3), "end": round(b, 3)})
            keep = _subtract(keep, [(a, b)])
        # refill: bring back dropped sentences (best first) that still fit under the target
        for sid in sorted((s for s in dropped if s not in set(cuts.get("drop_sentences") or [])
                           and not sentences[s].get("filler_only")), key=lambda s: -scores.get(s, 0)):
            a, b = sentence_range(sid)
            trial = _subtract(_merge(keep + [(a, b)]), removals)
            if _total(trial) / speed <= target:
                keep = trial
                dropped.discard(sid)
                removed_info = [r for r in removed_info if not (r["reason"] == "length" and r.get("sentence_id") == sid)]
        if _total(keep) / speed > target:  # still long: cut the tail
            excess = _total(keep) - target * speed
            while excess > 0.01 and keep:
                a, b = keep[-1]
                if b - a <= excess:
                    keep.pop()
                    excess -= b - a
                else:
                    keep[-1] = (a, b - excess)
                    excess = 0

    # tidy: join segments separated by tiny gaps, drop slivers
    keep = _merge(keep, gap=0.06)
    keep = [(a, b) for a, b in keep if b - a >= 0.25] or [(start, end)]

    # hook first: move the strongest line (if it isn't already the opener) to the very start
    hook_sid = None
    if cuts.get("hook_first") and len(sentences) > 2:
        cands = [x for x in sentences if x["id"] not in dropped and not x.get("filler_only")]
        if cands:
            best = max(cands, key=lambda x: hook_score(x, words))
            first_kept = min(cands, key=lambda x: x["start"])
            if best["id"] != first_kept["id"] and hook_score(best, words) > hook_score(first_kept, words):
                a, b = best["start"] - 0.05, best["end"] + 0.12
                hook_parts = [(max(x, a), min(y, b)) for x, y in keep if min(y, b) - max(x, a) > 0.05]
                if hook_parts:
                    keep = hook_parts + _subtract(keep, [(a, b)])
                    keep = [(x, y) for x, y in keep if y - x >= 0.2]
                    hook_sid = best["id"]

    # build segments, then apply speed ramps, freezes and reverses (all in source time)
    raw = [Segment(round(a, 3), round(b, 3), speed=speed) for a, b in keep]
    for r in edl.get("speed_ramps") or []:
        ra, rb = r["at"], r["at"] + r["duration"]
        nxt = []
        for sg in raw:
            if sg.kind != "normal" or rb <= sg.src_start or ra >= sg.src_end:
                nxt.append(sg)
                continue
            for x, y, sp in ((sg.src_start, max(sg.src_start, ra), sg.speed),
                             (max(sg.src_start, ra), min(sg.src_end, rb), sg.speed * r["speed"]),
                             (min(sg.src_end, rb), sg.src_end, sg.speed)):
                if y - x > 0.02:
                    nxt.append(Segment(round(x, 3), round(y, 3), speed=sp))
        raw = nxt
    for kind, events in (("freeze", edl.get("freezes") or []), ("reverse", edl.get("reverses") or [])):
        for ev in events:
            at = ev["at"] if kind == "freeze" else ev["at"] + ev["duration"]
            for i, sg in enumerate(raw):
                if sg.kind == "normal" and sg.src_start <= at <= sg.src_end:
                    head = Segment(sg.src_start, round(at, 3), speed=sg.speed)
                    tail = Segment(round(at, 3), sg.src_end, speed=sg.speed)
                    if kind == "freeze":
                        mid = Segment(round(at, 3), round(at, 3), kind="freeze", hold=ev["duration"])
                    else:
                        mid = Segment(round(max(sg.src_start, ev["at"]), 3), round(at, 3), speed=sg.speed, kind="reverse")
                    raw[i:i + 1] = [x for x in (head, mid, tail) if x.kind != "normal" or x.src_dur > 0.02]
                    break
    segs, t = [], 0.0
    for sg in raw:
        sg.out_start = t
        t += sg.out_len
        sg.out_end = t
        segs.append(sg)
    plan = Plan(segments=segs, duration=t, speed=speed, removed=removed_info,
                dropped_sentences=sorted(dropped), hook_sentence=hook_sid)
    plan.image_spans = [(c["start"], c["end"]) for c in analysis.get("clips") or [] if c.get("kind") == "image"]

    # words that survive, placed on the output timeline
    filler_cut_ids = {r["word_id"] for r in removed_info if r["reason"] == "filler"}
    kept_ids = set()
    for w in words:
        if w["id"] in filler_cut_ids:
            continue
        # the segment this word overlaps most (speech-to-text timings can spill into pauses)
        best, seg = 0.0, None
        for s in segs:
            if s.kind != "normal":
                continue
            ov = min(w["end"], s.src_end) - max(w["start"], s.src_start)
            if ov > best:
                best, seg = ov, s
        if seg is None or best < min(0.04, (w["end"] - w["start"]) * 0.5):
            continue
        a = max(w["start"], seg.src_start)
        b = min(w["end"], seg.src_end)
        if b <= a:
            b = a + 0.05
        nw = dict(w)
        prev = plan.words[-1]["text"] if plan.words else "."
        if prev[-1:] in ".!?" and nw["text"][:1].islower():
            nw["text"] = nw["text"][:1].upper() + nw["text"][1:]  # sentence start after a cut filler
        nw["out_start"] = round(seg.out_start + (a - seg.src_start) / seg.speed, 3)
        nw["out_end"] = round(seg.out_start + (b - seg.src_start) / seg.speed, 3)
        nw["segment"] = segs.index(seg)
        plan.words.append(nw)
        kept_ids.add(w["id"])

    plan.words.sort(key=lambda w: w["out_start"])
    z = edl["zooms"]
    if z["enabled"] and z["emphasis"]:
        ids = z["emphasis_words"] if z.get("emphasis_words") is not None else pick_emphasis(words, kept_ids)
        plan.emphasis_word_ids = [i for i in ids if i in kept_ids]
    return plan


# ------------------------------------------------------------------ per-frame curves
def _ease(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def src_time_curve(plan: Plan, fps: int = WORK_FPS) -> tuple[np.ndarray, np.ndarray]:
    """For every output frame: which source second it shows, and which segment it belongs to."""
    n = max(1, int(round(plan.duration * fps)))
    src_t = np.full(n, plan.segments[-1].src_end if plan.segments else 0.0)
    seg_i = np.full(n, max(0, len(plan.segments) - 1), dtype=np.int32)
    for si, s in enumerate(plan.segments):
        i0, i1 = int(round(s.out_start * fps)), int(round(s.out_end * fps))
        for k in range(i0, min(i1, n)):
            src_t[k] = s.src_at(k / fps)
            seg_i[k] = si
    return src_t, seg_i


def _snap(t: float, beats: list[float], tol: float = 0.25) -> float:
    if not beats:
        return t
    b = min(beats, key=lambda x: abs(x - t))
    return b if abs(b - t) <= tol else t


def zoom_curve(edl: dict, plan: Plan, fps: int = WORK_FPS) -> np.ndarray:
    import copy as _copy
    edl = _copy.deepcopy(edl)
    if edl["cuts"].get("pace"):
        _, _, cut_s, emph_s, intr = PACES[edl["cuts"]["pace"]]
        edl["zooms"]["cut_scale"], edl["zooms"]["emphasis_scale"] = cut_s, emph_s
        if not edl["zooms"].get("interrupts"):
            edl["zooms"]["interrupts"] = intr
    n = max(1, int(round(plan.duration * fps)))
    t = np.arange(n) / fps
    zc = np.ones(n, dtype=np.float32)
    z = edl["zooms"]
    src_t, seg_i = src_time_curve(plan, fps)
    # Ken Burns: photos slowly push in, whatever else is going on
    for a, b in plan.image_spans:
        m = (src_t >= a) & (src_t <= b)
        if m.any():
            zc[m] *= 1 + 0.12 * np.clip((src_t[m] - a) / max(0.1, b - a), 0, 1)
    if not z["enabled"]:
        return zc
    if z["on_cuts"] and len(plan.segments) > 1:
        for i, s in enumerate(plan.segments):
            if i % 2 == 1:
                zc[(t >= s.out_start) & (t < s.out_end)] *= z["cut_scale"]
    beats = plan.beats if z.get("beat_sync", True) else []
    words = {w["id"]: w for w in plan.words}
    pushes = []
    for wid in plan.emphasis_word_ids:
        w = words.get(wid)
        if w:
            peak = _snap(w["out_start"], beats)
            pushes.append((peak - 0.25, peak, max(peak, w["out_end"]) + 0.45, z["emphasis_scale"], w["segment"]))
    for m in z["manual"]:
        o = plan.src_to_out(m["at"])
        if o is not None:
            si = next(i for i, s in enumerate(plan.segments) if s.out_start - 1e-6 <= o <= s.out_end + 1e-6)
            pushes.append((o - 0.2, o, o + m["duration"], m["scale"], si))
    # pattern interrupts: if the frame hasn't changed for a while, give it a small push
    if z.get("interrupts", 0) > 0:
        gap = z["interrupts"]
        events = sorted([s.out_start for s in plan.segments] + [p[1] for p in pushes])
        last = 0.0
        for ev in events + [plan.duration]:
            while ev - last > gap * 1.4:
                at = _snap(last + gap, beats)
                si = int(seg_i[min(n - 1, int(at * fps))])
                pushes.append((at - 0.2, at, at + 1.1, 1.0 + (z["cut_scale"] - 1.0) * 0.8 + 0.04, si))
                last = at
            last = max(last, ev)
    boosts = np.ones(n, dtype=np.float32)
    for a, peak, hold_end, scale, si in pushes:
        seg = plan.segments[si]
        up = _ease((t - a) / max(0.01, peak - a))
        down = 1 - _ease((t - hold_end) / 0.35)
        shape = np.minimum(up, down)
        shape[(t < seg.out_start) | (t >= seg.out_end)] = 0  # pushes never cross a cut
        target = np.maximum(scale, zc)
        boosts = np.maximum(boosts, 1 + shape * (target / zc - 1))
    return zc * boosts


def face_curve(analysis: dict, plan: Plan, fps: int = WORK_FPS) -> tuple[np.ndarray, np.ndarray]:
    """Smoothed face centre (0-1) for every output frame, following source time."""
    n = max(1, int(round(plan.duration * fps)))
    faces = analysis.get("faces") or []
    if not faces:
        return np.full(n, 0.5, np.float32), np.full(n, 0.42, np.float32)
    ft = np.array([f["t"] for f in faces])
    fx = np.array([f["x"] for f in faces])
    fy = np.array([f["y"] for f in faces])
    grid = np.arange(0, analysis["duration"] + 0.1, 0.1)
    gx, gy = np.interp(grid, ft, fx), np.interp(grid, ft, fy)
    k = np.exp(-0.5 * (np.arange(-12, 13) / 5.0) ** 2)
    k /= k.sum()
    gx = np.convolve(np.pad(gx, 12, mode="edge"), k, mode="valid")
    gy = np.convolve(np.pad(gy, 12, mode="edge"), k, mode="valid")
    src_t, _ = src_time_curve(plan, fps)
    return np.interp(src_t, grid, gx).astype(np.float32), np.interp(src_t, grid, gy).astype(np.float32)
