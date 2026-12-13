"""Fast tests: no video decoding, no network, no paid API calls.
Run: python -m pytest -q"""
from __future__ import annotations

import copy
import types

import pytest

from brain import chat, local
from brain.ops import apply_ops, explain
from engine.analyze import group_sentences, mark_fillers
from engine.captions import build_ass, build_srt
from engine.edl import new_edl, normalize, set_path
from engine.planner import build_plan, zoom_curve


def _words(text_times):
    return [{"id": i, "text": t, "start": a, "end": b, "prob": 0.95} for i, (t, a, b) in enumerate(text_times)]


@pytest.fixture
def analysis():
    words = _words([
        ("Hey", 0.0, 0.2), ("everyone,", 0.2, 0.7), ("so", 1.0, 1.2), ("today", 1.2, 1.6), ("I", 1.6, 1.7),
        ("show", 1.7, 2.0), ("you", 2.0, 2.2), ("something.", 2.2, 3.0),
        ("Um,", 5.0, 5.3), ("uh,", 5.5, 5.7), ("most", 7.1, 7.4), ("people", 7.4, 7.8), ("think", 7.8, 8.1),
        ("editing", 8.1, 8.5), ("is", 8.5, 8.7), ("hard.", 8.7, 9.2),
        ("So", 11.0, 11.2), ("like,", 11.2, 11.5), ("you", 11.7, 11.8), ("know,", 11.8, 12.1),
        ("now", 13.0, 13.3), ("you", 13.3, 13.4), ("just", 13.4, 13.6), ("type.", 13.6, 14.0),
        ("Follow", 15.0, 15.3), ("for", 15.3, 15.4), ("more.", 15.4, 15.9),
    ])
    mark_fillers(words)
    sents = group_sentences(words)
    hop = 0.02
    n = int(16.5 / hop)
    db = []
    for i in range(n):
        t = i * hop
        speaking = any(w["start"] <= t <= w["end"] for w in words)
        db.append(-18.0 if speaking else -60.0)
    return {"duration": 16.5, "width": 1920, "height": 1080, "words": words, "sentences": sents,
            "loudness": {"hop": hop, "db": db}, "faces": [{"t": 0, "x": 0.6, "y": 0.4, "w": 0.1, "h": 0.15},
                                                          {"t": 16, "x": 0.62, "y": 0.41, "w": 0.1, "h": 0.15}],
            "color": {"black": 5, "median": 90, "white": 230, "mean_b": 60, "mean_g": 80, "mean_r": 110}}


def test_fillers_marked(analysis):
    flagged = [w["text"] for w in analysis["words"] if w["filler"]]
    assert flagged == ["Um,", "uh,", "So", "like,", "you", "know,"]
    # "so" that opens a real sentence is kept
    assert not analysis["words"][2]["filler"]


def test_plan_cuts_silence_and_fillers(analysis):
    plan = build_plan(new_edl(), analysis)
    assert plan.duration < 12
    kept = [w["text"] for w in plan.words]
    assert "Um," not in kept and "like," not in kept
    assert "most" in kept or "Most" in kept
    assert kept[kept.index("Most") if "Most" in kept else kept.index("most")] == "Most"  # capitalised after cut
    # timeline is continuous and ordered
    for a, b in zip(plan.segments, plan.segments[1:]):
        assert abs(a.out_end - b.out_start) < 1e-6
        assert b.src_start > a.src_end


def test_target_duration(analysis):
    plan = build_plan(new_edl(cuts={"target_duration": 5}), analysis)
    assert plan.duration <= 5.01
    assert 0 not in plan.dropped_sentences  # the hook survives


def test_speed(analysis):
    p1 = build_plan(new_edl(), analysis)
    p2 = build_plan(new_edl(speed=1.25), analysis)
    assert abs(p2.duration - p1.duration / 1.25) < 0.05


def test_normalize_clamps_garbage():
    e = normalize({"speed": 99, "captions": {"style": "nope"}, "format": {"platform": "myspace"},
                   "music": {"volume": -3}, "cuts": {"removed_ranges": [[5, 1], ["x", 2], [1, 2]]}})
    assert e["speed"] == 2.0 and e["captions"]["style"] == "pop" and e["format"]["platform"] == "tiktok"
    assert e["music"]["volume"] == 0.0 and e["cuts"]["removed_ranges"] == [[1.0, 2.0]]
    with pytest.raises(KeyError):
        set_path(e, "not.a.field", 1)


def test_ops_and_explain(analysis):
    e = new_edl()
    plan = build_plan(e, analysis)
    e2, errs = apply_ops(e, [{"op": "set", "path": "captions.style", "value": "karaoke"},
                             {"op": "remove_words", "from_word": 12, "to_word": 13},
                             {"op": "drop_sentences", "ids": [3]},
                             {"op": "add_zoom", "word_id": 21},
                             {"op": "remove_range", "start": 0.0, "end": 0.4},
                             {"op": "bogus"}], analysis, plan)
    assert len(errs) == 1 and "bogus" in errs[0]
    assert e2["captions"]["style"] == "karaoke" and 3 in e2["cuts"]["drop_sentences"]
    words = [w["text"] for w in build_plan(e2, analysis).words]
    assert "think" not in words and "editing" not in words
    assert "Caption style: pop → karaoke" in explain(e, e2)


@pytest.mark.parametrize("msg,path,value", [
    ("make it 30 seconds", "cuts.target_duration", 30.0),
    ("bold captions please", "captions.style", "bold"),
    ("no music", "music.enabled", False),
    ("make it square", "format.platform", "square"),
    ("horizontal for youtube", "format.platform", "youtube"),
    ("smooth transitions", "transitions.between_cuts", "crossfade"),
    ("keep the ums", "cuts.remove_fillers", False),
    ("1.5x", "speed", 1.5),
])
def test_local_brain(analysis, msg, path, value):
    e = new_edl()
    out = local.respond(msg, e, analysis, build_plan(e, analysis))
    e2, errs = apply_ops(e, out["ops"], analysis)
    cur = e2
    for p in path.split("."):
        cur = cur[p]
    assert cur == value and not errs


def test_local_brain_cut_phrase(analysis):
    e = new_edl()
    r = chat('cut the part where I say "just type"', e, analysis)
    words = [w["text"] for w in build_plan(r["edl"], analysis).words]
    assert "just" not in words and r["changed"]


def test_claude_brain_with_fake_client(analysis, monkeypatch):
    """The Claude path, with the API replaced by a fake (no network, no cost)."""
    import brain.claude as cb

    captured = {}

    class FakeMessages:
        def create(self, **kw):
            captured.update(kw)
            block = types.SimpleNamespace(type="tool_use", input={
                "reply": "Switched to karaoke captions and dropped the second sentence.",
                "changes": [{"op": "set", "path": "captions.style", "value": "karaoke"},
                            {"op": "drop_sentences", "ids": [1]}]})
            return types.SimpleNamespace(content=[block], usage=types.SimpleNamespace(input_tokens=1234, output_tokens=56, cache_read_input_tokens=0, cache_creation_input_tokens=0))

    fake = types.SimpleNamespace(Anthropic=lambda: types.SimpleNamespace(messages=FakeMessages()))
    monkeypatch.setitem(__import__("sys").modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("CUTROOM_BRAIN", raising=False)
    r = chat("karaoke and lose the second sentence", new_edl(), analysis,
             history=[{"role": "assistant", "content": "hi"}, {"role": "user", "content": "x"}])
    assert r["brain"] == "claude" and r["edl"]["captions"]["style"] == "karaoke"
    assert 1 in r["edl"]["cuts"]["drop_sentences"] and r["usage"]["input_tokens"] == 1234
    assert captured["tool_choice"]["name"] == "edit_video"
    msgs = captured["messages"]
    assert len(msgs) == 1 and msgs[0]["role"] == "user"
    blocks = msgs[0]["content"]
    assert "12:think" in blocks[0]["text"] and blocks[0]["cache_control"]["type"] == "ephemeral"  # cached transcript
    assert "karaoke and lose the second sentence" in blocks[1]["text"]
    assert captured["system"][0]["cache_control"]["type"] == "ephemeral"


def test_claude_failure_falls_back(analysis, monkeypatch):
    class Boom:
        def __init__(self):
            raise ConnectionError("offline")

    monkeypatch.setitem(__import__("sys").modules, "anthropic", types.SimpleNamespace(Anthropic=Boom))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("CUTROOM_BRAIN", raising=False)
    r = chat("no music", new_edl(), analysis)
    assert r["brain"] == "local" and r["edl"]["music"]["enabled"] is False


def test_captions_files(analysis):
    for style in ("pop", "karaoke", "bold", "boxed", "minimal"):
        e = new_edl(captions={"style": style})
        plan = build_plan(e, analysis)
        ass = build_ass(e, plan.words, 1080, 1920)
        assert "[Events]" in ass and ass.count("Dialogue:") >= 3
    srt = build_srt(build_plan(new_edl(), analysis).words)
    assert srt.startswith("1\n00:00:00,000 -->")


def test_zoom_curve(analysis):
    e = new_edl()
    plan = build_plan(e, analysis)
    z = zoom_curve(e, plan)
    assert z.min() >= 1.0 and z.max() <= 1.8 and len(z) == round(plan.duration * 30)
    off = zoom_curve(new_edl(zooms={"enabled": False}), plan)
    assert (off == 1).all()
