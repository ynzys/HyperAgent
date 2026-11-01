"""Foreground publisher entry point owned by its independent systemd cgroup."""
import secrets

from .publishing import PublisherClient, publisher_root
from .product import PORTS, env
from .publisher_server import run_server


def main():
    root = publisher_root()
    root.mkdir(parents=True, exist_ok=True)
    token = root / ".control-token"
    try:
        # Atomic creation; never rotate the credential of an existing publisher.
        with token.open("x", encoding="ascii") as handle:
            token.chmod(0o600)
            handle.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    port = int(env("PUBLISH_PORT", str(PORTS["publisher"])))
    # Upgrades may find a legacy detached publisher from the old KillMode=process
    # unit. Authenticate its identity before asking it to release the port.
    client = PublisherClient(root, port, root.parent / "data", "web-installed")
    try:
        client.status()
    except OSError:
        pass
    else:
        client.stop_service()
    run_server(root, port)


if __name__ == "__main__":
    main()
