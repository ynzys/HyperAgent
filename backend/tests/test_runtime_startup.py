import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.product import env_name


def test_default_model_sdk_prewarm_initializes_its_cached_tls_context(monkeypatch):
    from app import main

    profile = SimpleNamespace(
        provider=main.ModelProvider.OPENAI_COMPATIBLE,
        request_protocol=main.RequestProtocol.RESPONSES,
    )
    monkeypatch.setattr(main.store, "default_profile", lambda: profile)
    cached_ssl_context = Mock()
    modules = {
        "langchain_openai.chat_models._client_utils": SimpleNamespace(
            _cached_ssl_context=cached_ssl_context,
        ),
    }
    monkeypatch.setattr(main, "import_module", lambda name: modules.get(name, SimpleNamespace()))
    monkeypatch.setenv("SSL_CERT_FILE", "C:/certs/custom.pem")
    monkeypatch.setenv("SSL_CERT_DIR", "C:/certs/custom-dir")

    main._prewarm_default_model_sdk()

    cached_ssl_context.assert_called_once_with("C:/certs/custom.pem", "C:/certs/custom-dir")


@pytest.mark.parametrize(
    ("runtime_port", "expected_port"),
    [(None, 8865), ("", 8865), ("8867", 8867), ("18765", 18765)],
    ids=["source-default", "empty-override", "installed-override", "custom-override"],
)
def test_runtime_entry_and_host_validation_use_the_same_port(tmp_path, runtime_port, expected_port):
    # Import in a fresh process so neither pytest's Host allowlist nor another
    # test's imported app/configuration can hide a startup regression.
    child_env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith(("HYPERAGENT_", "HYPERAGENT_"))
    }
    child_env.update({
        env_name("DATA_DIR"): str(tmp_path / "data"),
        env_name("LOG_DIR"): str(tmp_path / "logs"),
        "PYTHONIOENCODING": "utf-8",
        env_name("PUBLISH_DIR"): os.environ[env_name("PUBLISH_DIR")],
        env_name("PUBLISH_PORT"): os.environ[env_name("PUBLISH_PORT")],
    })
    if runtime_port is not None:
        child_env[env_name("RUNTIME_PORT")] = runtime_port

    startup = subprocess.run(
        [sys.executable, "-c", """
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import runtime_entry

expected_port = int(sys.argv[1])
with patch("uvicorn.run") as run:
    runtime_entry.main()
assert run.call_args.kwargs["port"] == expected_port, run.call_args

from app import main

assert main.RUNTIME_API_PORT == str(expected_port), main.RUNTIME_API_PORT
with TestClient(main.app, base_url=f"http://127.0.0.1:{expected_port}") as client:
    health = client.get("/health")
    assert health.status_code == 200, health.text
    assert health.json()["ok"] is True
    token = client.get("/runtime/request-token")
    assert token.status_code == 200, token.text
    assert token.json()["token"]
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 404
    other_port = 8867 if expected_port == 8865 else 8865
    assert client.get("/health", headers={"host": f"127.0.0.1:{other_port}"}).status_code == 404
""", str(expected_port)],
        cwd=Path(__file__).resolve().parents[1],
        env=child_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert startup.returncode == 0, startup.stdout + startup.stderr
