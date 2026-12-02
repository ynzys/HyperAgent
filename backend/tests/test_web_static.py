from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web_static import mount_web_static


def test_mount_web_static_serves_index_and_assets(tmp_path):
    (tmp_path / "index.html").write_text("<html>HyperAgent</html>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    app = FastAPI()
    mount_web_static(app, tmp_path)

    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert "HyperAgent" in client.get("/").text
    assert client.get("/assets/app.js").status_code == 200


def test_mount_web_static_rejects_missing_index(tmp_path):
    app = FastAPI()
    try:
        mount_web_static(app, tmp_path)
    except RuntimeError as exc:
        assert "index.html" in str(exc)
    else:
        raise AssertionError("missing index.html must be rejected")
