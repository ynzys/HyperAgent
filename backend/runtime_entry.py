"""Packaged entry point for the HyperAgent Runtime sidecar."""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=int(os.environ.get("HYPERAGENT_RUNTIME_PORT", "8765")),
        log_level=os.environ.get("HYPERAGENT_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
