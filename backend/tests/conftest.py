import os
import sys
import tempfile
import socket
from pathlib import Path

import pytest

import fastapi.testclient as _fastapi_testclient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.product import RUNTIME_WRITE_TOKEN_HEADER, env_name

# Isolate pytest from the developer profile, including leftover .hyperagent data.
os.environ[env_name("DATA_DIR")] = tempfile.mkdtemp(prefix="hydroagent-pytest-")
# Independent publisher tests must never touch the developer's published sites.
os.environ[env_name("PUBLISH_DIR")] = tempfile.mkdtemp(prefix="hydroagent-publisher-pytest-")
with socket.socket() as _publisher_probe:
    _publisher_probe.bind(("127.0.0.1", 0))
    os.environ[env_name("PUBLISH_PORT")] = str(_publisher_probe.getsockname()[1])
# TestClient uses Host "testserver"; extend the Runtime Host allowlist for tests only.
os.environ.setdefault(env_name("ALLOWED_HOSTS"), "testserver")


class _AuthenticatedTestClient(_fastapi_testclient.TestClient):
    """Attach the instance write token by default; tests can override with an explicit header."""

    def request(self, method, url, **kwargs):
        token = getattr(getattr(self, "app", None), "state", None)
        token = getattr(token, "runtime_write_token", None)
        if token:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault(RUNTIME_WRITE_TOKEN_HEADER, token)
            kwargs["headers"] = headers
        return super().request(method, url, **kwargs)


_fastapi_testclient.TestClient = _AuthenticatedTestClient


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_publisher():
    yield
    from app.publishing import get_local_publisher
    try:
        get_local_publisher(Path(os.environ[env_name("DATA_DIR")])).stop_service()
    except (OSError, ValueError, RuntimeError):
        pass
