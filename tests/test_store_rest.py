"""SupabaseStore against an in-memory fake of Supabase's REST API (PostgREST).
No network: checks every query the store sends is well-formed and round-trips."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import httpx
import pytest

from server.store import SupabaseStore


class FakePostgrest:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {"projects": [], "assets": [], "versions": [], "messages": [],
                                              "app_config": [{"key": "access_key", "value": "k"}]}
        self.auth_seen = []

    @staticmethod
    def _filters(params):
        out = []
        for k, v in params.multi_items():
            if k in ("select", "order", "limit"):
                continue
            assert v.startswith("eq."), (k, v)
            out.append((k, v[3:]))
        return out

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth_seen.append((request.headers.get("apikey"), request.headers.get("authorization")))
        if "/rpc/" in request.url.path:
            body = json.loads(request.content)
            v = next(r for r in self.tables["versions"] if r["id"] == body["p_version"])
            v.setdefault("exports", {})[body["p_key"]] = body["p_value"]
            return httpx.Response(200, json=v["exports"])
        table = request.url.path.rsplit("/", 1)[-1]
        rows = self.tables[table]
        flt = self._filters(request.url.params)
        match = [r for r in rows if all(str(r.get(k)) == v for k, v in flt)]
        if request.method == "GET":
            order = request.url.params.get("order")
            if order:
                col, _, d = order.partition(".")
                match.sort(key=lambda r: r.get(col) or 0, reverse=d == "desc")
            if request.url.params.get("limit"):
                match = match[: int(request.url.params["limit"])]
            return httpx.Response(200, json=match)
        if request.method == "POST":
            row = json.loads(request.content)
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
            if table == "projects":
                row.setdefault("progress", 0)
                row.setdefault("current_version_id", None)
            if table == "versions":
                row.setdefault("status", "queued")
                row.setdefault("progress", 0)
            rows.append(row)
            return httpx.Response(201, json=[row])
        if request.method == "PATCH":
            for r in match:
                r.update(json.loads(request.content))
            return httpx.Response(200, json=match)
        if request.method == "DELETE":
            self.tables[table] = [r for r in rows if r not in match]
            return httpx.Response(204)
        return httpx.Response(405)


@pytest.fixture
def store(tmp_path):
    fake = FakePostgrest()
    s = SupabaseStore("https://example.supabase.co", "sb_secret_test", root=tmp_path)
    s.http = httpx.Client(base_url="https://example.supabase.co/rest/v1", transport=httpx.MockTransport(fake.handler),
                          headers=dict(s.http.headers))
    s.fake = fake
    return s


def test_full_round_trip(store, tmp_path):
    p = store.create_project("My clip")
    assert store.get_project(p["id"])["title"] == "My clip"
    src = tmp_path / "in.mp4"
    src.write_bytes(b"x")
    a = store.add_asset(p["id"], "clip", src, "in.mp4")
    assert store.local_asset(p["id"], a).read_bytes() == b"x"
    logo1 = tmp_path / "l1.png"
    logo1.write_bytes(b"1")
    logo2 = tmp_path / "l2.png"
    logo2.write_bytes(b"2")
    store.add_asset(p["id"], "logo", logo1, "l1.png")
    store.add_asset(p["id"], "logo", logo2, "l2.png")
    assert [x["filename"] for x in store.assets(p["id"], "logo")] == ["l2.png"]  # replaced, not stacked
    v1 = store.add_version(p["id"], {"speed": 1}, "first", "system")
    v2 = store.add_version(p["id"], {"speed": 1.2}, "second", "chat")
    assert (v1["number"], v2["number"]) == (1, 2)
    assert store.get_project(p["id"])["current_version_id"] == v2["id"]
    assert [r["number"] for r in store.recent_versions(p["id"])] == [2, 1]
    store.update_version(p["id"], v2["id"], status="done")
    assert [v["status"] for v in store.versions(p["id"])] == ["queued", "done"]
    store.add_message(p["id"], "user", "hi")
    store.add_message(p["id"], "assistant", "hello", v2["id"], "local")
    assert [m["role"] for m in store.messages(p["id"])] == ["user", "assistant"]
    out = tmp_path / "projects" / p["id"] / "engine" / "renders" / "v2.mp4"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"video")
    store.publish_render(p["id"], v2["id"], {"video_path": out, "poster_path": None})
    v = store.get_version(p["id"], v2["id"])
    assert v["video_path"] == "engine/renders/v2.mp4"
    assert store.file_url(p["id"], v["video_path"]) == f"/files/{p['id']}/engine/renders/v2.mp4"
    with pytest.raises(KeyError):
        store.get_project("missing")
    assert all(k == "sb_secret_test" and auth == "Bearer sb_secret_test" for k, auth in store.fake.auth_seen)
    assert store._get("app_config", key="eq.access_key")[0]["value"] == "k"
    store.set_export(p["id"], v2["id"], "gif", {"status": "done"})
    store.set_export(p["id"], v2["id"], "otio", {"status": "working"})
    assert store.get_version(p["id"], v2["id"])["exports"] == {"gif": {"status": "done"}, "otio": {"status": "working"}}
