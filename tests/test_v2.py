"""V2 features: timing (ramps/freeze/reverse/hook/pace), local brain phrases, exports logic, MCP."""
from __future__ import annotations

import os

from brain import chat
from engine import exports
from engine.edl import new_edl, normalize
from engine.planner import build_plan, src_time_curve, zoom_curve

from test_core import analysis  # noqa: F401  (shared fixture)


def test_v2_edl_defaults_and_clamps():
    e = normalize({"rotate": 99, "look": {"preset": "nope"}, "speed_ramps": [{"at": 1, "duration": 2, "speed": 50}],
                   "transitions": {"between_cuts": "spin"}, "export": {"resolution": "8k"}})
    assert e["rotate"] == 20 and e["look"]["preset"] == "none" and e["speed_ramps"][0]["speed"] == 8.0
    assert e["transitions"]["between_cuts"] == "spin" and e["export"]["resolution"] is None


def test_freeze_reverse_ramp_timeline(analysis):  # noqa: F811
    base = build_plan(new_edl(), analysis)
    e = new_edl(freezes=[{"at": 8.0, "duration": 1.0}], reverses=[{"at": 13.2, "duration": 0.5}],
                speed_ramps=[{"at": 1.0, "duration": 1.0, "speed": 2.0}])
    p = build_plan(e, analysis)
    kinds = [s.kind for s in p.segments]
    assert "freeze" in kinds and "reverse" in kinds
    assert any(abs(s.speed - 2.0) < 1e-6 for s in p.segments)
    # freeze adds 1s, reverse adds 0.5s, the 2x ramp removes ~0.5s
    assert abs(p.duration - (base.duration + 1.0 + 0.5 - 0.5)) < 0.15
    src_t, seg_i = src_time_curve(p)
    assert len(src_t) == round(p.duration * 30)
    for a, b in zip(p.segments, p.segments[1:]):
        assert abs(a.out_end - b.out_start) < 1e-6


def test_hook_first_moves_a_line(analysis):  # noqa: F811
    from engine.planner import hook_score

    p = build_plan(new_edl(cuts={"hook_first": True}), analysis)
    cands = [s for s in analysis["sentences"] if s["id"] not in p.dropped_sentences and not s.get("filler_only")]
    best = max(cands, key=lambda s: hook_score(s, analysis["words"]))
    if best["id"] == cands[0]["id"]:
        assert p.hook_sentence is None  # already opens with its strongest line: leave it
    else:
        assert p.hook_sentence == best["id"] and p.words[0]["sentence"] == best["id"]
    # make a later line clearly stronger: it must move to the front
    a2 = dict(analysis)
    a2["words"] = [dict(w) for w in analysis["words"]]
    target = next(w["sentence"] for w in a2["words"] if w["text"] == "type.")
    for w in a2["words"]:
        if w.get("sentence") == target:
            w["text"] = {"now": "Nobody", "you": "makes", "just": "1000000", "type.": "secret?"}.get(w["text"], w["text"])
    p2 = build_plan(new_edl(cuts={"hook_first": True}), a2)
    assert p2.hook_sentence == target and p2.words[0]["sentence"] == target


def test_pace_changes_energy(analysis):  # noqa: F811
    calm = build_plan(new_edl(cuts={"pace": "calm"}), analysis)
    hyper = build_plan(new_edl(cuts={"pace": "hyper"}), analysis)
    assert hyper.duration < calm.duration
    assert zoom_curve(new_edl(cuts={"pace": "hyper"}), hyper).max() > zoom_curve(new_edl(cuts={"pace": "calm"}), calm).max()


def test_local_brain_v2_phrases(analysis):  # noqa: F811
    os.environ["CUTROOM_BRAIN"] = "local"
    e = new_edl()
    checks = [("cinematic look", ("look", "preset"), "cinematic"), ("blur my background", ("background", "mode"), "blur"),
              ("add emojis", ("emojis", "enabled"), True), ("add a title \"Hi there\"", ("title", "text"), "Hi there"),
              ("rotate 2 degrees left", ("rotate",), -2.0), ("clean up the audio", ("audio", "enhance"), True),
              ("glitch transitions", ("transitions", "between_cuts"), "glitch"), ("make it hyper", ("cuts", "pace"), "hyper")]
    for msg, path, want in checks:
        r = chat(msg, e, analysis)
        cur = r["edl"]
        for k in path:
            cur = cur[k]
        assert cur == want, (msg, cur)
    r = chat("freeze here", e, analysis, at=1.0)
    assert r["edl"]["freezes"] and r["changed"]


def test_exports_logic(analysis):  # noqa: F811
    p = build_plan(new_edl(), analysis)
    m = exports.metadata(p, analysis, "youtube")
    assert m["title"] and m["hashtags"] and isinstance(m["chapters"], list)
    names = [n for n, _ in exports.variations(new_edl())]
    assert len(names) == 3
    st = exports.style_of(new_edl(captions={"style": "bold"}))
    assert exports.apply_style(new_edl(), st)["captions"]["style"] == "bold"
    assert exports.brand_to_style({"caption_style": "karaoke", "cta_text": "Hi"})["cta"]["text"] == "Hi"


def test_mcp_protocol(tmp_path, monkeypatch):
    monkeypatch.setenv("CUTROOM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CUTROOM_ACCESS_KEY", "k")
    import importlib

    import engine.config
    importlib.reload(engine.config)
    import server.store
    importlib.reload(server.store)
    import server.app
    importlib.reload(server.app)
    from fastapi.testclient import TestClient

    c = TestClient(server.app.app)
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    c.headers["authorization"] = "Bearer k"
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).json()
    assert r["result"]["serverInfo"]["name"] == "cutroom"
    tools = c.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]
    assert {t["name"] for t in tools} >= {"edit_video", "get_project", "create_project_from_url"}
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                             "params": {"name": "list_projects", "arguments": {}}}).json()
    assert r["result"]["isError"] is False and r["result"]["structuredContent"] == {"projects": []}
    assert c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
