"""The web app is served and wired to the real API fields (no browser needed)."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

STATIC = Path(__file__).resolve().parents[1] / "server" / "static"


def test_ui_files_are_served():
    from server.app import app

    c = TestClient(app)
    html = c.get("/").text
    assert 'src="/static/app.js' in html and 'href="/static/app.css' in html
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/app.css").status_code == 200


def test_ui_uses_the_api_it_needs():
    js = (STATIC / "app.js").read_text()
    # quick previews come as draft_video_url / draft_poster_url (see _version_out)
    assert "draft_video_url" in js and "draft_poster_url" in js
    for endpoint in ("/api/projects", "/chat", "/transcript", "/restore", "/export", "/share", "/metadata",
                     "/api/brand", "/api/styles", "/api/meta", "/from_url", "/webhook", "/assets/"):
        assert endpoint in js, endpoint
    # the capsule input: plus, mic (speech recognition) and send
    assert "cap-btn plus" in js and "cap-btn mic" in js and "cap-btn send" in js and "SpeechRecognition" in js
