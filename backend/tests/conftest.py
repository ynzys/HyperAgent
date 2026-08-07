import os
import sys
from pathlib import Path

import fastapi.testclient as _fastapi_testclient


# TestClient uses Host "testserver"; extend the Runtime Host allowlist for tests only.
os.environ.setdefault("HYPERAGENT_ALLOWED_HOSTS", "testserver")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _AuthenticatedTestClient(_fastapi_testclient.TestClient):
    """Attach the instance write token by default; tests can override with an explicit header."""

    def request(self, method, url, **kwargs):
        token = getattr(getattr(self, "app", None), "state", None)
        token = getattr(token, "runtime_write_token", None)
        if token:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-HyperAgent-Request-Token", token)
            kwargs["headers"] = headers
        return super().request(method, url, **kwargs)


_fastapi_testclient.TestClient = _AuthenticatedTestClient
