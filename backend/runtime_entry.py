"""Packaged entry point for the HydroAgent Runtime sidecar."""

from __future__ import annotations

import sys

from app.product import PORTS, env


def _configure_platform_ssl() -> None:
    if sys.platform == "darwin":
        import truststore

        # Frozen OpenSSL builds may not use certificates trusted by macOS Keychain.
        truststore.inject_into_ssl()


def main() -> None:
    _configure_platform_ssl()
    if sys.argv[1:2] == ["--publisher-admin"]:
        from app.publishing import admin_main
        sys.argv.pop(1)
        admin_main()
        return
    if sys.argv[1:2] == ["--publisher"]:
        from app.publisher_server import main as publisher_main
        sys.argv.pop(1)
        publisher_main()
        return
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=int(env("RUNTIME_PORT", str(PORTS["developmentRuntime"])) or str(PORTS["developmentRuntime"])),
        log_level=env("LOG_LEVEL", "info") or "info",
    )


if __name__ == "__main__":
    main()
