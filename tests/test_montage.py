"""Beat-cut montage for photos / no-speech footage, the music beat maps, and the blur-fill box math."""
from __future__ import annotations

from engine.edl import new_edl, normalize
from engine.media import content_box
from engine.music import MOODS, beat_map
from engine.planner import build_plan, montage_curves, montage_on

from test_core import analysis  # noqa: F401  (shared fixture)


def photos(n=6, W=1080, H=1920):
    clips = [{"index": i, "start": i * 3.0, "end": (i + 1) * 3.0, "kind": "image",
              "box": [0, 0.2, 1, 0.8] if i % 2 else [0, 0, 1, 1]} for i in range(n)]
    return {"duration": n * 3.0, "width": W, "height": H, "fps": 30, "words": [], "sentences": [], "faces": [],
            "clips": clips, "loudness": {"hop": 0.05, "db": [-20.0] * int(n * 3 / 0.05)}}


def test_montage_edl_normalize():
    e = normalize({"montage": {"mode": True, "beats_per_shot": 3, "order": ["2", 0], "target_duration": 1}})
    m = e["montage"]
    assert m["mode"] == "on" and m["beats_per_shot"] == 0 and m["order"] == [2, 0] and m["target_duration"] == 3
    assert normalize({"montage": {"mode": "weird"}})["montage"]["mode"] == "auto"


def test_beat_maps_are_exact():
    for name in MOODS:
        bm = beat_map(name)
        beat = 60.0 / bm["tempo"]
        diffs = [b - a for a, b in zip(bm["beats"], bm["beats"][1:])]
        assert max(abs(d - beat) for d in diffs) < 1e-3
        assert abs(bm["drop"] - 4 * beat) < 1e-3  # one bar of build before the drop


def test_photos_make_a_beat_cut_montage():
    a = photos()
    assert montage_on(new_edl(), a)
    e = new_edl(music={"track": "upbeat"})
    p = build_plan(e, a)
    assert p.montage and p.montage["tempo"] == 124
    beat = 60 / 124
    # every cut lands on a beat, and the edit ends on a bar line
    for s in p.segments:
        assert abs(round(s.out_start / beat) * beat - s.out_start) < 0.02
    assert abs(round(p.duration / (4 * beat)) * 4 * beat - p.duration) < 0.03
    # every photo is used and the drop shot flashes
    assert {s.clip for s in p.segments} >= set(range(6))
    assert max(s.flash for s in p.segments) >= 0.8
    c = montage_curves(p)
    assert c["zoom"].min() >= 1.0 and c["flash"].max() > 0.5


def test_montage_respects_order_and_off():
    a = photos()
    p = build_plan(new_edl(montage={"order": [3, 1], "hook": False}), a)
    assert [s.clip for s in p.segments][:2] == [3, 1]
    assert build_plan(new_edl(montage={"mode": "off"}), a).montage is None


def test_talking_head_stays_a_normal_edit(analysis):  # noqa: F811
    assert not montage_on(new_edl(), analysis)
    assert build_plan(new_edl(), analysis).montage is None


def test_content_box():
    assert content_box(1080, 1920, 1080, 1920) == [0, 0, 1, 1]
    x0, y0, x1, y1 = content_box(1920, 1080, 1080, 1920)
    assert x0 == 0 and x1 == 1 and abs((y1 - y0) - (1080 * 1080 / 1920) / 1920) < 0.01
