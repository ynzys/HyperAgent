"""Production static-file serving for the Web deployment profile."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles


def mount_web_static(app: FastAPI, static_dir: Path) -> None:
    """Mount a built Web client after API routes have been registered.

    The mount is intentionally opt-in and is only called by Web mode. Keeping
    it after the API route declarations ensures API endpoints keep precedence.
    """

    root = static_dir.expanduser().resolve()
    index = root / "index.html"
    if not root.is_dir() or not index.is_file():
        raise RuntimeError(f"Web static directory must contain index.html: {root}")
    app.mount("/", StaticFiles(directory=str(root), html=True), name="web-static")
