"""Host-side tools and client for the shared independent publisher process."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from .product import DATA_DIR_NAME, PORTS, env
from .tooling import ToolBinding, ToolBundle

logger = logging.getLogger("hydroagent.publishing")
PROTOCOL = 1


def _publisher_process_options(platform: str | None = None) -> dict[str, Any]:
    if (platform or os.name) != "nt":
        return {"start_new_session": True}
    # CREATE_NO_WINDOW is ignored when DETACHED_PROCESS is also set.
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return {"creationflags": flags}


def publisher_root() -> Path:
    return Path(env("PUBLISH_DIR") or (Path.home() / (DATA_DIR_NAME + "-publisher") / "published")).expanduser().resolve()


def source_environment() -> str:
    explicit = env("ENVIRONMENT", "") or ""
    valid = {"desktop-development", "desktop-installed", "web-development", "web-installed"}
    if explicit in valid:
        return explicit
    if explicit and explicit not in {"development", "installed", "test"}:
        raise ValueError("HYDROAGENT_ENVIRONMENT must identify a supported development or installed environment")
    if explicit == "test":
        explicit = "development"
    if env("MODE", "desktop") == "web":
        installed = bool(env("WEB_STATIC_DIR")) if not explicit else explicit == "installed"
        return "web-installed" if installed else "web-development"
    installed = getattr(sys, "frozen", False) if not explicit else explicit == "installed"
    return "desktop-installed" if installed else "desktop-development"


@contextmanager
def startup_lock(root: Path):
    """OS-owned lock: simultaneous hosts serialize startup, crashes release it."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".startup.lock").open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + 20
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Timed out waiting for the publisher startup lock")
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def get_local_publisher(data_root: Path) -> "PublisherClient":
    return PublisherClient(publisher_root(), int(env("PUBLISH_PORT", str(PORTS["publisher"]))), data_root, source_environment())


class PublisherClient:
    def __init__(self, root: Path, port: int, data_root: Path, environment: str):
        self.root = root.resolve()
        self.port = port
        reserved = {int(value) for key, value in PORTS.items() if key != "publisher"}
        if not 1 <= port <= 65535 or port in reserved:
            raise ValueError("Publisher port must be valid and different from all configured host ports")
        self.data_root = data_root.resolve()
        self.environment = environment
        self.scope = hashlib.sha256((environment + "\n" + str(self.data_root)).encode()).hexdigest()
        self._opener = build_opener(ProxyHandler({}))

    def _request(self, path: str, body: dict[str, Any] | None = None, *, timeout: float = 30) -> dict[str, Any]:
        token = (self.root / ".control-token").read_text(encoding="ascii").strip()
        request = Request(f"http://127.0.0.1:{self.port}" + path,
                          data=json.dumps(body).encode() if body is not None else None,
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as exc:
            try:
                message = json.load(exc).get("error", f"HTTP {exc.code}")
            except (ValueError, AttributeError):
                message = f"HTTP {exc.code}"
            raise RuntimeError("Publisher rejected request: " + message) from exc
        return result

    def status(self) -> dict[str, Any]:
        result = self._request("/_publisher/status", timeout=1)
        expected_root = hashlib.sha256(str(self.root).encode()).hexdigest()
        if result.get("service") != "hydroagent-publisher" or result.get("protocol") != PROTOCOL or result.get("root") != expected_root:
            raise RuntimeError(f"Port {self.port} belongs to a different or incompatible service")
        return result

    def service_status(self) -> dict[str, Any]:
        try:
            result = self.status()
        except (FileNotFoundError, ConnectionRefusedError):
            return {"state": "stopped", "port": self.port}
        except (OSError, RuntimeError) as exc:
            return {"state": "error", "port": self.port, "error": str(exc)}
        return {
            "state": "running",
            "pid": result["pid"],
            "port": result["port"],
            "publication_origin": result["publication_origin"],
            "public_listener": result["public_listener"],
        }

    def ensure_running(self) -> dict[str, Any]:
        try:
            return self.status()
        except (OSError, ValueError, RuntimeError):
            pass
        if env("PUBLISH_SUPERVISED", "0") == "1":
            raise RuntimeError("Publisher is supervised by systemd; inspect hydroagent-publisher.service")
        with startup_lock(self.root):
            try:
                return self.status()
            except (OSError, ValueError, RuntimeError):
                pass
            # Bind-probe before spawning. Never kill another process or silently change ports.
            import socket
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    probe.bind(("127.0.0.1", self.port))
                except OSError as exc:
                    raise RuntimeError(f"Publisher port {self.port} is occupied by another service; check its configuration") from exc
            token_path = self.root / ".control-token"
            if not token_path.exists():
                with token_path.open("x", encoding="ascii") as handle:
                    handle.write(secrets.token_urlsafe(48))
                token_path.chmod(0o600)
            service_dir = self.root.parent / "service"
            service_dir.mkdir(parents=True, exist_ok=True)
            if getattr(sys, "frozen", False):
                # One-file runtime dispatches --publisher before loading the Agent stack.
                original = Path(sys.executable)
                digest = hashlib.sha256(original.read_bytes()).hexdigest()[:16]
                executable = service_dir / ("publisher-" + digest + original.suffix)
                if not executable.exists():
                    shutil.copy2(original, executable)
                command = [str(executable), "--publisher"]
            else:
                original = Path(__file__).with_name("publisher_server.py")
                digest = hashlib.sha256(original.read_bytes()).hexdigest()[:16]
                script = service_dir / ("publisher-" + digest + ".py")
                if not script.exists():
                    shutil.copy2(original, script)
                command = [sys.executable, str(script)]
            command += ["--root", str(self.root), "--port", str(self.port)]
            child_env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
            with (self.root.parent / "publisher.log").open("ab") as output:
                child = subprocess.Popen(command, cwd=service_dir, env=child_env, stdin=subprocess.DEVNULL,
                                         stdout=output, stderr=output, close_fds=True,
                                         **_publisher_process_options())
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    result = self.status()
                    return result
                except (OSError, ValueError, RuntimeError):
                    if child.poll() is not None:
                        raise RuntimeError(f"Publisher exited during startup; inspect {self.root.parent / 'publisher.log'}")
                    time.sleep(0.1)
            raise RuntimeError("Publisher startup timed out; inspect publisher.log")

    def _control(self, operation: str, project_id: str = "", **kwargs: Any) -> dict[str, Any]:
        self.ensure_running()
        return self._request("/_publisher/control", {"operation": operation, "owner": self.scope + ":" + project_id,
                                                     "source_environment": self.environment, **kwargs})

    def publication_settings(self) -> dict[str, str]:
        self.ensure_running()
        return self._request("/_publisher/control", {"operation": "get-publication-origin", "owner": self.scope + ":"})

    def save_publication_settings(self, mode: str, base_url: str) -> dict[str, str]:
        self.ensure_running()
        return self._request("/_publisher/control", {"operation": "configure-publication-origin", "owner": self.scope + ":", "mode": mode, "base_url": base_url})

    def start(self) -> None:
        self.ensure_running()
        if self.environment in {"web-development", "web-installed"}:
            origin = env("WEB_PUBLIC_ORIGIN")
            if not origin and self.environment == "web-development":
                origin = env("WEB_ORIGIN")
            if origin:
                self._control("configure-preview", origin=origin)
        legacy = self.data_root / "published"
        if legacy.is_dir() and legacy.resolve() != self.root:
            result = self._control("migrate", legacy_root=str(legacy), scope=self.scope)
            for warning in result.get("warnings", []):
                logger.warning("Legacy website migration skipped %s: %s", warning["publication_id"], warning["error"])
            if result["migrated"]:
                logger.info("Migrated %d legacy websites to %s; old files retained", len(result["migrated"]), self.root)

    def publish(self, project_root: Path, project_id: str, source_path: str, **kwargs: Any) -> dict[str, Any]:
        self.start()
        return self._control("publish", project_id, project_root=str(project_root), source_path=source_path, **kwargs)

    def list_sites(self, project_id: str) -> dict[str, Any]:
        self.start()
        return self._control("list", project_id)

    def unpublish(self, publication_id: str, project_id: str) -> dict[str, Any]:
        self.start()
        return self._control("unpublish", project_id, publication_id=publication_id)

    def stop_service(self) -> dict[str, Any]:
        """Explicit publisher administration only; never called on host shutdown."""
        result = self._request("/_publisher/control", {"operation": "shutdown"})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                self.status()
            except (OSError, ValueError, RuntimeError):
                return result
            time.sleep(0.1)
        raise RuntimeError("Publisher did not stop within five seconds")

    def restart_service(self) -> dict[str, Any]:
        """Restart through the publisher's authenticated control channel."""
        if env("PUBLISH_SUPERVISED", "0") == "1":
            current = self.service_status()
            if current["state"] != "running":
                raise RuntimeError("Publisher is stopped and must be restarted by its service manager")

        self.ensure_running()
        previous_pid = self.status()["pid"]
        try:
            self._request("/_publisher/control", {"operation": "restart"})
        except RuntimeError:
            # Older publisher processes do not recognize the restart operation.
            self._request("/_publisher/control", {"operation": "shutdown"})
        deadline = time.monotonic() + 30
        stopped = False
        while time.monotonic() < deadline:
            try:
                self.status()
            except (OSError, ValueError, RuntimeError):
                stopped = True
                break
            time.sleep(0.1)
        if not stopped:
            raise RuntimeError("Publisher did not stop for restart")

        deadline = time.monotonic() + 30
        if env("PUBLISH_SUPERVISED", "0") != "1":
            result = None
            while time.monotonic() < deadline:
                try:
                    result = self.ensure_running()
                    break
                except RuntimeError as exc:
                    if "is occupied by another service" not in str(exc):
                        raise
                    time.sleep(0.2)
            if result is None:
                raise RuntimeError("Publisher port remained occupied after restart")
        else:
            result = None
            while time.monotonic() < deadline:
                try:
                    candidate = self.status()
                except (OSError, ValueError, RuntimeError):
                    time.sleep(0.2)
                    continue
                if candidate["pid"] != previous_pid:
                    result = candidate
                    break
                time.sleep(0.2)
            if result is None:
                raise RuntimeError("Publisher service manager did not restart the publisher")
        return {
            "state": "running",
            "pid": result["pid"],
            "port": result["port"],
            "publication_origin": result["publication_origin"],
            "public_listener": result["public_listener"],
        }


class PublishWebsiteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_path: str = Field(min_length=1, description="Static website folder or HTML file inside the current project. Prefer a dedicated dist/site folder containing all relative assets; build source applications first.")
    entry_file: str = Field(default="index.html", description="HTML entry relative to the source folder. Keep unchanged when updating to preserve the URL.")
    title: str = Field(default="", max_length=200)
    publication_id: str = Field(default="", description="Empty for a new random ID; use an existing ID from list_published_websites to update that publication.")


class UnpublishWebsiteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    publication_id: str


def create_publishing_bundle(publisher: PublisherClient, project_root: Path, project_id: str) -> ToolBundle:
    def publish_website(source_path: str, entry_file: str = "index.html", title: str = "", publication_id: str = "") -> dict[str, Any]:
        try:
            return publisher.publish(project_root, project_id, source_path, entry_file=entry_file, title=title, publication_id=publication_id)
        except (ValueError, OSError, KeyError, RuntimeError) as exc:
            return {"error": str(exc)}

    def unpublish_website(publication_id: str) -> dict[str, Any]:
        try:
            return publisher.unpublish(publication_id, project_id)
        except (ValueError, OSError, KeyError, RuntimeError) as exc:
            return {"error": str(exc)}

    def list_published_websites() -> dict[str, Any]:
        try:
            return publisher.list_sites(project_id)
        except (ValueError, OSError, RuntimeError) as exc:
            return {"error": str(exc)}

    publish = StructuredTool.from_function(publish_website, args_schema=PublishWebsiteInput, description="Publish or update a local static website snapshot. Copies HTML and static assets to persistent user data; returns its ID and URL. Only use when the user requests publishing. Local links work on this server computer only.")
    unpublish = StructuredTool.from_function(unpublish_website, args_schema=UnpublishWebsiteInput, description="Revoke access to a published website belonging to the current project. Retains its snapshot for later republishing.")
    listing = StructuredTool.from_function(list_published_websites, description="List this project's published websites, IDs, explicit-port URLs, active status, and an availability check for each site's entry file and direct IP listener. This checks the local publisher only; it does not verify external firewall, DNS, or reverse-proxy reachability.")
    return ToolBundle(
        bindings=(ToolBinding(publish), ToolBinding(unpublish), ToolBinding(listing, requires_approval=False)),
        base_chat_tool_names=frozenset({publish.name, unpublish.name, listing.name}),
        system_prompt_instructions=("When asked to publish a generated website locally, use the built-in publish_website tool with its dedicated static output directory (or HTML file), instead of starting python http.server, Vite or another ad hoc server. It uses a shared independent publisher that survives host shutdown. Keep all local asset URLs relative; this tool does not build applications or run backend code. For updates, first list_published_websites and reuse the publication_id and entry_file. When asked to list, check, or verify already-published websites, use list_published_websites and its per-site check result; do not create a temporary verification file/script or invoke run_agent_script or execute solely for that check. The built-in check covers publication state, entry-file readability, and the direct IP listener, not external firewall, DNS, or reverse-proxy reachability. Return the exact URL from the tool as a Markdown link. Never invent a successful publication or publish without a user request.",),
    )


def admin_main() -> None:
    import argparse
    from .product import resolve_state_root
    parser = argparse.ArgumentParser(description="Manage the shared HydroAgent publisher (independent of host lifecycle)")
    parser.add_argument("action", choices=("start", "status", "stop"))
    args = parser.parse_args()
    client = get_local_publisher(resolve_state_root())
    try:
        if args.action == "start":
            result = client.ensure_running()
        elif args.action == "stop":
            result = client.stop_service()
        else:
            result = client.status()
        print(json.dumps({**result, "port": client.port, "directory": str(client.root)}, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    admin_main()
