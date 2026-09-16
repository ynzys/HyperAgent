"""Packaged entry point for the HydroAgent Runtime sidecar."""

from __future__ import annotations

import uvicorn

from app.product import env


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=int(env("RUNTIME_PORT", "8765") or "8765"),
        log_level=env("LOG_LEVEL", "info") or "info",
    )


if __name__ == "__main__":
    main()
