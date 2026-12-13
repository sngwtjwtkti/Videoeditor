"""Where projects, versions and messages live.

- SupabaseStore: rows in Supabase Postgres (production), files on the renderer's disk
  (a persistent Modal Volume in production). Used when SUPABASE_URL and
  SUPABASE_SERVICE_ROLE_KEY are set.
- LocalStore: JSON files on disk (development, tests, offline demos).

Both keep a local working copy of each project's files, because rendering needs real files.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from engine.config import DATA_DIR


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _FileLock:
    """Re-entrant lock that also works across processes (several workers, one data folder)."""

    def __init__(self, path: Path):
        self.path = path
        self._t = threading.RLock()
        self._depth = 0
        self._fh = None

    def __enter__(self):
        self._t.acquire()
        if self._depth == 0:
            import fcntl

            self._fh = open(self.path, "a+")
            fcntl.flock(self._fh, fcntl.LOCK_EX)
        self._depth += 1
        return self

    def __exit__(self, *exc):
        self._depth -= 1
        if self._depth == 0:
            import fcntl

            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None
        self._t.release()


class LocalStore:
    kind = "local"

    def __init__(self, root: Path = DATA_DIR):
        self.root = Path(root)
        (self.root / "projects").mkdir(parents=True, exist_ok=True)
        self._lock = _FileLock(self.root / ".lock")

    # ---- paths
    def project_dir(self, pid: str) -> Path:
        return self.root / "projects" / pid

    def _db(self, pid: str) -> Path:
        return self.project_dir(pid) / "db.json"

    def _read(self, pid: str) -> dict:
        p = self._db(pid)
        if not p.exists():
            raise KeyError(pid)
        with self._lock:
            return json.loads(p.read_text())

    def _write(self, pid: str, data: dict) -> None:
        tmp = self._db(pid).with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(self._db(pid))

    # ---- projects
    def create_project(self, title: str) -> dict:
        pid = str(uuid.uuid4())
        self.project_dir(pid).mkdir(parents=True)
        proj = {"id": pid, "title": title or "Untitled video", "status": "uploading", "progress": 0, "error": None,
                "duration": None, "current_version_id": None, "created_at": _now(), "updated_at": _now()}
        with self._lock:
            self._write(pid, {"project": proj, "assets": [], "versions": [], "messages": []})
        return proj

    def list_projects(self) -> list[dict]:
        out = []
        for d in (self.root / "projects").iterdir():
            try:
                out.append(self._read(d.name)["project"])
            except (KeyError, json.JSONDecodeError):
                continue
        return sorted(out, key=lambda p: p["created_at"], reverse=True)

    def get_project(self, pid: str) -> dict:
        return self._read(pid)["project"]

    def update_project(self, pid: str, **fields) -> dict:
        with self._lock:
            db = self._read(pid)
            db["project"].update(fields, updated_at=_now())
            self._write(pid, db)
            return db["project"]

    # ---- assets
    def add_asset(self, pid: str, kind: str, src: Path, filename: str) -> dict:
        d = self.project_dir(pid) / "uploads"
        d.mkdir(exist_ok=True)
        aid = str(uuid.uuid4())
        dst = d / f"{aid}{Path(filename).suffix.lower()}"
        shutil.move(str(src), dst)
        with self._lock:
            db = self._read(pid)
            pos = len([a for a in db["assets"] if a["kind"] == kind])
            a = {"id": aid, "project_id": pid, "kind": kind, "filename": filename,
                 "storage_path": str(dst.relative_to(self.project_dir(pid))), "position": pos, "created_at": _now()}
            if kind in ("logo", "music"):
                db["assets"] = [x for x in db["assets"] if x["kind"] != kind]
            db["assets"].append(a)
            self._write(pid, db)
        return a

    def assets(self, pid: str, kind: str | None = None) -> list[dict]:
        a = self._read(pid)["assets"]
        return sorted([x for x in a if kind is None or x["kind"] == kind], key=lambda x: x["position"])

    def local_asset(self, pid: str, asset: dict) -> Path:
        return self.project_dir(pid) / asset["storage_path"]

    # ---- versions
    def add_version(self, pid: str, edl: dict, summary: str, created_by: str) -> dict:
        with self._lock:
            db = self._read(pid)
            num = max([v["number"] for v in db["versions"]] or [0]) + 1
            v = {"id": str(uuid.uuid4()), "project_id": pid, "number": num, "edl": edl, "summary": summary,
                 "created_by": created_by, "status": "queued", "progress": 0, "error": None, "video_path": None,
                 "poster_path": None, "srt_path": None, "vtt_path": None, "draft_video_path": None,
                 "draft_poster_path": None, "duration": None, "created_at": _now()}
            db["versions"].append(v)
            db["project"]["current_version_id"] = v["id"]
            self._write(pid, db)
            return v

    def versions(self, pid: str) -> list[dict]:
        return sorted(self._read(pid)["versions"], key=lambda v: v["number"])

    def recent_versions(self, pid: str, n: int = 20) -> list[dict]:
        """Newest versions first, just id / number / created_by / status (cheap to ask often)."""
        vs = sorted(self._read(pid)["versions"], key=lambda v: -v["number"])[:n]
        return [{k: v.get(k) for k in ("id", "number", "created_by", "status")} for v in vs]

    def get_version(self, pid: str, vid: str) -> dict:
        v = next((v for v in self._read(pid)["versions"] if v["id"] == vid), None)
        if v is None:
            raise KeyError(vid)
        return v

    def update_version(self, pid: str, vid: str, **fields) -> dict:
        with self._lock:
            db = self._read(pid)
            v = next(v for v in db["versions"] if v["id"] == vid)
            v.update(fields)
            self._write(pid, db)
            return v

    def publish_render(self, pid: str, vid: str, files: dict[str, Path]) -> dict:
        """Renders already sit in the project folder: store their relative paths."""
        rel = {k: str(Path(p).relative_to(self.project_dir(pid))) for k, p in files.items() if p}
        return self.update_version(pid, vid, **rel)

    def file_url(self, pid: str, rel: str | None) -> str | None:
        return f"/files/{pid}/{rel}" if rel else None

    # ---- messages
    def add_message(self, pid: str, role: str, content: str, version_id: str | None = None,
                    brain: str | None = None) -> dict:
        with self._lock:
            db = self._read(pid)
            m = {"id": str(uuid.uuid4()), "project_id": pid, "role": role, "content": content,
                 "version_id": version_id, "brain": brain, "created_at": _now()}
            db["messages"].append(m)
            self._write(pid, db)
            return m

    def messages(self, pid: str) -> list[dict]:
        return self._read(pid)["messages"]

    # ---- settings-like tables: brand kit, saved styles (one row per name)
    def _kv_path(self, table: str) -> Path:
        return self.root / f"{table}.json"

    def kv_all(self, table: str) -> list[dict]:
        p = self._kv_path(table)
        with self._lock:
            return json.loads(p.read_text()) if p.exists() else []

    def kv_put(self, table: str, name: str, data: dict) -> dict:
        with self._lock:
            rows = [r for r in self.kv_all(table) if r["name"] != name]
            row = {"name": name, "data": data, "updated_at": _now()}
            rows.append(row)
            self._kv_path(table).write_text(json.dumps(rows, indent=1))
            return row

    def kv_get(self, table: str, name: str) -> dict | None:
        return next((r for r in self.kv_all(table) if r["name"].lower() == name.lower()), None)

    def set_export(self, pid: str, vid: str, key: str, value: dict) -> None:
        """One export's status, without touching the others (exports run in parallel)."""
        with self._lock:
            db = self._read(pid)
            v = next(v for v in db["versions"] if v["id"] == vid)
            v.setdefault("exports", {})[key] = value
            self._write(pid, db)

    def find_version_by_share(self, token: str) -> tuple[str, dict] | None:
        for d in (self.root / "projects").iterdir():
            try:
                for v in self._read(d.name)["versions"]:
                    if v.get("share_token") == token:
                        return d.name, v
            except (KeyError, json.JSONDecodeError):
                continue
        return None


class SupabaseStore(LocalStore):
    """Rows in Supabase Postgres (via its REST API); files stay on disk next to the
    renderer (on Modal this disk is the persistent "cutroom-data" Volume)."""
    kind = "supabase"

    def __init__(self, url: str, key: str, root: Path = DATA_DIR):
        super().__init__(root)
        import httpx

        # works with both legacy service_role JWTs and new sb_secret_ keys
        self.http = httpx.Client(base_url=url.rstrip("/") + "/rest/v1", timeout=20.0,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json", "Prefer": "return=representation"})

    # ---- tiny PostgREST helpers
    def _get(self, table: str, **params) -> list[dict]:
        r = self.http.get(f"/{table}", params={"select": "*", **params})
        r.raise_for_status()
        return r.json()

    def _insert(self, table: str, row: dict) -> dict:
        r = self.http.post(f"/{table}", json=row)
        r.raise_for_status()
        return r.json()[0]

    def _update(self, table: str, match: dict, fields: dict) -> dict:
        r = self.http.patch(f"/{table}", params={k: f"eq.{v}" for k, v in match.items()}, json=fields)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            raise KeyError(match)
        return rows[0]

    def _delete(self, table: str, match: dict) -> None:
        self.http.delete(f"/{table}", params={k: f"eq.{v}" for k, v in match.items()}).raise_for_status()

    # ---- projects
    def create_project(self, title: str) -> dict:
        row = self._insert("projects", {"title": title or "Untitled video", "status": "uploading"})
        self.project_dir(row["id"]).mkdir(parents=True, exist_ok=True)
        return row

    def list_projects(self) -> list[dict]:
        return self._get("projects", order="created_at.desc", limit="100")

    def get_project(self, pid: str) -> dict:
        rows = self._get("projects", id=f"eq.{pid}")
        if not rows:
            raise KeyError(pid)
        return rows[0]

    def update_project(self, pid: str, **fields) -> dict:
        return self._update("projects", {"id": pid}, fields)

    # ---- assets (file bytes on disk, rows in Postgres)
    def add_asset(self, pid: str, kind: str, src: Path, filename: str) -> dict:
        aid = str(uuid.uuid4())
        rel = f"uploads/{aid}{Path(filename).suffix.lower()}"
        dst = self.project_dir(pid) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dst)
        if kind in ("logo", "music"):
            self._delete("assets", {"project_id": pid, "kind": kind})
        pos = len(self.assets(pid, kind))
        return self._insert("assets", {"id": aid, "project_id": pid, "kind": kind, "filename": filename,
                                       "storage_path": rel, "position": pos})

    def assets(self, pid: str, kind: str | None = None) -> list[dict]:
        params = {"project_id": f"eq.{pid}", "order": "position"}
        if kind:
            params["kind"] = f"eq.{kind}"
        return self._get("assets", **params)

    # ---- versions
    def add_version(self, pid: str, edl: dict, summary: str, created_by: str) -> dict:
        last = self._get("versions", project_id=f"eq.{pid}", order="number.desc", limit="1")
        num = (last[0]["number"] if last else 0) + 1
        v = self._insert("versions", {"project_id": pid, "number": num, "edl": edl, "summary": summary,
                                      "created_by": created_by})
        self.update_project(pid, current_version_id=v["id"])
        return v

    def versions(self, pid: str) -> list[dict]:
        return self._get("versions", project_id=f"eq.{pid}", order="number")

    def recent_versions(self, pid: str, n: int = 20) -> list[dict]:
        return self._get("versions", project_id=f"eq.{pid}", select="id,number,created_by,status",
                         order="number.desc", limit=str(n))

    def get_version(self, pid: str, vid: str) -> dict:
        rows = self._get("versions", project_id=f"eq.{pid}", id=f"eq.{vid}")
        if not rows:
            raise KeyError(vid)
        return rows[0]

    def update_version(self, pid: str, vid: str, **fields) -> dict:
        return self._update("versions", {"id": vid}, fields)

    # ---- messages
    def add_message(self, pid: str, role: str, content: str, version_id: str | None = None,
                    brain: str | None = None) -> dict:
        return self._insert("messages", {"project_id": pid, "role": role, "content": content,
                                         "version_id": version_id, "brain": brain})

    def messages(self, pid: str) -> list[dict]:
        return self._get("messages", project_id=f"eq.{pid}", order="created_at")

    # ---- brand kit / styles / share links
    def kv_all(self, table: str) -> list[dict]:
        return self._get(table, order="name")

    def kv_put(self, table: str, name: str, data: dict) -> dict:
        existing = self._get(table, name=f"eq.{name}")
        if existing:
            return self._update(table, {"name": name}, {"data": data})
        return self._insert(table, {"name": name, "data": data})

    def kv_get(self, table: str, name: str) -> dict | None:
        rows = self._get(table, name=f"ilike.{name}")
        return rows[0] if rows else None

    def set_export(self, pid: str, vid: str, key: str, value: dict) -> None:
        r = self.http.post("/rpc/cutroom_set_export", json={"p_version": vid, "p_key": key, "p_value": value})
        r.raise_for_status()

    def find_version_by_share(self, token: str) -> tuple[str, dict] | None:
        rows = self._get("versions", share_token=f"eq.{token}")
        return (rows[0]["project_id"], rows[0]) if rows else None


def make_store():
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if url and key:
        return SupabaseStore(url, key)
    return LocalStore()
