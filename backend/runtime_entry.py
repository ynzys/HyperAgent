"""Packaged entry point for the HydroAgent Runtime sidecar."""

from __future__ import annotations

import uvicorn

from app.product import PORTS, env


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=int(env("RUNTIME_PORT", str(PORTS["developmentRuntime"])) or str(PORTS["developmentRuntime"])),
        log_level=env("LOG_LEVEL", "info") or "info",
    )


if __name__ == "__main__":
    main()
