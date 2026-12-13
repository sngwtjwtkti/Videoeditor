"""Cutroom on Modal: the whole app (UI + API + background jobs + files).

    modal deploy modal_app.py        # GitHub Actions runs this on every push to main

- web          FastAPI server (UI + API). Light, scales to zero when nobody's using it.
- prepare_job  ingest + transcribe + find faces, then render the first edit.
- render_job   render one version (every chat edit): a quick draft first, then the full render,
               which is dropped if a newer edit arrives meanwhile.
- Files live on the persistent Volume "cutroom-data"; rows live in Supabase.
- Keys come from the Modal Secret "Videoeditor" (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY,
  optional ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import modal

APP_NAME = "cutroom"
DATA = "/data"
MODELS = "/models"
WHISPER = "small.en"


def _download_models():
    """Baked into the image so the first upload doesn't wait for downloads."""
    import os
    import urllib.request

    from faster_whisper import WhisperModel

    os.makedirs(MODELS, exist_ok=True)
    WhisperModel(WHISPER, device="cpu", compute_type="int8", download_root=f"{MODELS}/whisper")
    urllib.request.urlretrieve(
        "https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/"
        "blaze_face_short_range.tflite", f"{MODELS}/blaze_face_short_range.tflite")
    urllib.request.urlretrieve(
        "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/"
        "selfie_segmenter.tflite", f"{MODELS}/selfie_segmenter.tflite")


image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "fontconfig", "libgl1", "libglib2.0-0", "libegl1", "libgles2")  # GL libs: MediaPipe
    .pip_install_from_requirements("requirements.txt")
    .env({"CUTROOM_DATA_DIR": DATA, "CUTROOM_MODELS_DIR": MODELS, "CUTROOM_WHISPER_MODEL": WHISPER,
          "PYTHONUNBUFFERED": "1"})
    .run_function(_download_models)
    .add_local_dir("engine", "/root/engine")
    .add_local_dir("brain", "/root/brain")
    .add_local_dir("server", "/root/server")
    .add_local_dir("assets", "/root/assets")
)

app = modal.App(APP_NAME, image=image)
volume = modal.Volume.from_name("cutroom-data", create_if_missing=True)
secrets = [modal.Secret.from_name("Videoeditor")]  # Modal Secret holding SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (+ optional ANTHROPIC_API_KEY)

# Guard rails so a bug or a stranger can never burn through the credits.
JOB = dict(volumes={DATA: volume}, secrets=secrets, cpu=2.0, memory=4096, timeout=30 * 60, max_containers=4,
           retries=modal.Retries(max_retries=1, initial_delay=5.0))


def _wire_volume():
    from server import jobs

    jobs.HOOKS["commit"] = volume.commit
    jobs.HOOKS["reload"] = volume.reload


@app.function(**JOB)
def prepare_job(pid: str):
    _wire_volume()
    from server import jobs
    from server.store import make_store

    store = make_store()
    vid = jobs.run_prepare(store, pid)
    if vid:
        jobs.run_render(store, pid, vid)


# Stays warm for 2 minutes after a render, so the next chat edit's draft skips the cold start
# (an idle warm container costs well under a cent per window).
@app.function(**JOB, scaledown_window=2 * 60)
def render_job(pid: str, vid: str):
    _wire_volume()
    from server import jobs
    from server.store import make_store

    jobs.run_render(make_store(), pid, vid)


@app.function(**JOB)
def export_job(pid: str, vid: str, kind: str, platform: str | None = None, title: str = ""):
    _wire_volume()
    from server import jobs
    from server.store import make_store

    jobs.run_export(make_store(), pid, vid, kind, platform, title)


@app.function(volumes={DATA: volume}, secrets=secrets, cpu=1.0, memory=2048, timeout=10 * 60,
              max_containers=2, scaledown_window=5 * 60)
@modal.concurrent(max_inputs=40)
@modal.asgi_app()
def web():
    _wire_volume()
    from server import jobs

    jobs.SPAWNERS = {"prepare": lambda pid: prepare_job.spawn(pid),
                     "render": lambda pid, vid: render_job.spawn(pid, vid),
                     "export": lambda pid, vid, kind, platform=None, title="": export_job.spawn(pid, vid, kind, platform, title)}
    from server.app import app as fastapi_app

    return fastapi_app
