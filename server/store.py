"""Where projects, versions and messages live.

- SupabaseStore: Postgres tables + the private "media" storage bucket (production).
  Used when SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are set.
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


class LocalStore:
    kind = "local"

    def __init__(self, root: Path = DATA_DIR):
        self.root = Path(root)
        (self.root / "projects").mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # ---- paths
    def project_dir(self, pid: str) -> Path:
        return self.root / "projects" / pid

    def _db(self, pid: str) -> Path:
        return self.project_dir(pid) / "db.json"

    def _read(self, pid: str) -> dict:
        p = self._db(pid)
        if not p.exists():
            raise KeyError(pid)
        return json.loads(p.read_text())

    def _write(self, pid: str, data: dict) -> None:
        tmp = self._db(pid).with_suffix(".tmp")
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
                 "poster_path": None, "srt_path": None, "vtt_path": None, "duration": None, "created_at": _now()}
            db["versions"].append(v)
            db["project"]["current_version_id"] = v["id"]
            self._write(pid, db)
            return v

    def versions(self, pid: str) -> list[dict]:
        return sorted(self._read(pid)["versions"], key=lambda v: v["number"])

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


class SupabaseStore(LocalStore):
    """Same interface; rows in Postgres, files in the private 'media' bucket."""
    kind = "supabase"
    BUCKET = "media"

    def __init__(self, url: str, key: str, root: Path = DATA_DIR):
        super().__init__(root)
        from supabase import create_client

        self.sb = create_client(url, key)

    def _t(self, name):
        return self.sb.table(name)

    def create_project(self, title: str) -> dict:
        row = self._t("projects").insert({"title": title or "Untitled video", "status": "uploading"}).execute().data[0]
        self.project_dir(row["id"]).mkdir(parents=True, exist_ok=True)
        return row

    def list_projects(self) -> list[dict]:
        return self._t("projects").select("*").order("created_at", desc=True).limit(100).execute().data

    def get_project(self, pid: str) -> dict:
        rows = self._t("projects").select("*").eq("id", pid).execute().data
        if not rows:
            raise KeyError(pid)
        return rows[0]

    def update_project(self, pid: str, **fields) -> dict:
        return self._t("projects").update(fields).eq("id", pid).execute().data[0]

    def _upload(self, local: Path, remote: str, content_type: str | None = None) -> None:
        with open(local, "rb") as f:
            self.sb.storage.from_(self.BUCKET).upload(remote, f, {"upsert": "true",
                                                                   **({"content-type": content_type} if content_type else {})})

    def add_asset(self, pid: str, kind: str, src: Path, filename: str) -> dict:
        aid = str(uuid.uuid4())
        rel = f"uploads/{aid}{Path(filename).suffix.lower()}"
        dst = self.project_dir(pid) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dst)
        self._upload(dst, f"{pid}/{rel}")
        if kind in ("logo", "music"):
            self._t("assets").delete().eq("project_id", pid).eq("kind", kind).execute()
        pos = len(self.assets(pid, kind))
        return self._t("assets").insert({"id": aid, "project_id": pid, "kind": kind, "filename": filename,
                                         "storage_path": rel, "position": pos}).execute().data[0]

    def assets(self, pid: str, kind: str | None = None) -> list[dict]:
        q = self._t("assets").select("*").eq("project_id", pid)
        if kind:
            q = q.eq("kind", kind)
        return q.order("position").execute().data

    def local_asset(self, pid: str, asset: dict) -> Path:
        p = self.project_dir(pid) / asset["storage_path"]
        if not p.exists():  # e.g. a fresh server: pull the original back from storage
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.sb.storage.from_(self.BUCKET).download(f"{pid}/{asset['storage_path']}"))
        return p

    def add_version(self, pid: str, edl: dict, summary: str, created_by: str) -> dict:
        last = self._t("versions").select("number").eq("project_id", pid).order("number", desc=True).limit(1).execute().data
        num = (last[0]["number"] if last else 0) + 1
        v = self._t("versions").insert({"project_id": pid, "number": num, "edl": edl, "summary": summary,
                                        "created_by": created_by}).execute().data[0]
        self.update_project(pid, current_version_id=v["id"])
        return v

    def versions(self, pid: str) -> list[dict]:
        return self._t("versions").select("*").eq("project_id", pid).order("number").execute().data

    def get_version(self, pid: str, vid: str) -> dict:
        rows = self._t("versions").select("*").eq("project_id", pid).eq("id", vid).execute().data
        if not rows:
            raise KeyError(vid)
        return rows[0]

    def update_version(self, pid: str, vid: str, **fields) -> dict:
        return self._t("versions").update(fields).eq("id", vid).execute().data[0]

    def publish_render(self, pid: str, vid: str, files: dict[str, Path]) -> dict:
        types = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".srt": "application/x-subrip", ".vtt": "text/vtt"}
        rel = {}
        for k, p in files.items():
            if not p:
                continue
            r = str(Path(p).relative_to(self.project_dir(pid)))
            self._upload(Path(p), f"{pid}/{r}", types.get(Path(p).suffix))
            rel[k] = r
        return self.update_version(pid, vid, **rel)

    def file_url(self, pid: str, rel: str | None) -> str | None:
        if not rel:
            return None
        res = self.sb.storage.from_(self.BUCKET).create_signed_url(f"{pid}/{rel}", 3600)
        return res.get("signedURL") or res.get("signedUrl")

    def add_message(self, pid: str, role: str, content: str, version_id: str | None = None,
                    brain: str | None = None) -> dict:
        return self._t("messages").insert({"project_id": pid, "role": role, "content": content,
                                           "version_id": version_id, "brain": brain}).execute().data[0]

    def messages(self, pid: str) -> list[dict]:
        return self._t("messages").select("*").eq("project_id", pid).order("created_at").execute().data


def make_store():
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if url and key:
        return SupabaseStore(url, key)
    return LocalStore()
