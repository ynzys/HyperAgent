"""Persistent static website snapshots and a separate, loopback-only origin."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import argparse
import hashlib
import ipaddress
import logging

_ID = re.compile(r"[a-f0-9]{16}")
_ASSETS = frozenset({
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".webmanifest",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".wav", ".ogg", ".mp4", ".webm", ".pdf",
})
_EXCLUDED = frozenset({"node_modules", "__pycache__", "venv", "dist-cache"})
MAX_PUBLISH_BYTES = 50 * 1024 * 1024
MAX_PUBLISH_FILES = 2000
_PUBLIC_LISTENER_HOST_ENV = "HYPERAGENT_PUBLISH_PUBLIC_HOST"
_PUBLIC_LISTENER_PORT_ENV = "HYPERAGENT_PUBLISH_PUBLIC_PORT"
logger = logging.getLogger("hyperagent.publisher")


def _configured_public_listener(primary_port: int) -> tuple[str, int] | None:
    """Return the optional container-facing listener without moving the control API."""
    raw_host = os.environ.get(_PUBLIC_LISTENER_HOST_ENV, "").strip()
    raw_port = os.environ.get(_PUBLIC_LISTENER_PORT_ENV, "").strip()
    if not raw_host and not raw_port:
        return None
    if not raw_host or not raw_port:
        raise ValueError(f"{_PUBLIC_LISTENER_HOST_ENV} and {_PUBLIC_LISTENER_PORT_ENV} must be configured together")
    try:
        address = ipaddress.ip_address(raw_host)
        port = int(raw_port, 10)
    except ValueError as exc:
        raise ValueError("Publisher public listener requires a numeric IP address and port") from exc
    if address.is_multicast:
        raise ValueError("Publisher public listener cannot use a multicast address")
    if not 1 <= port <= 65535 or port == primary_port:
        raise ValueError("Publisher public listener port must be valid and different from the publisher port")
    return str(address), port


def _preview_origin(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2_000:
        raise ValueError("Invalid preview origin")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or not re.fullmatch(r"[a-zA-Z0-9.\-:\[\]]+", parsed.netloc)
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("Preview origin must be an HTTP(S) origin without credentials or a path")
    parsed.port  # Reject invalid port numbers before including this value in CSP.
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def _publication_origin(value: dict[str, str] | None) -> dict[str, str]:
    if not value:
        return {"mode": "local", "base_url": ""}
    mode = value.get("mode", "local")
    base_url = value.get("base_url", "").strip().rstrip("/")
    if mode == "local":
        if base_url:
            raise ValueError("Local publication mode does not accept a base URL")
        return {"mode": "local", "base_url": ""}
    if mode not in {"ip", "domain"} or not base_url or len(base_url) > 300:
        raise ValueError("Choose local, IP address, or domain publication mode")
    parsed = urlsplit(base_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment):
        raise ValueError("Publication base URL must be an HTTP(S) origin without credentials or a path")
    try:
        address = ipaddress.ip_address(parsed.hostname)
        is_ip = True
    except ValueError:
        is_ip = False
    if (mode == "ip") != is_ip:
        raise ValueError("IP mode requires an IP address; domain mode requires a DNS name")
    if mode == "ip" and (address.is_unspecified or address.is_multicast):
        raise ValueError("Choose a specific server IP address")
    if mode == "ip" and parsed.scheme != "http":
        raise ValueError("Direct IP publication currently requires HTTP; use a reverse proxy for HTTPS")
    if mode == "domain":
        hostname = parsed.hostname.rstrip(".")
        labels = hostname.split(".")
        if len(hostname) > 253 or any(not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label) for label in labels):
            raise ValueError("Domain mode requires a valid DNS hostname")
    parsed.port
    host = parsed.hostname.lower().rstrip(".") if mode == "domain" else parsed.netloc.rsplit("@", 1)[-1].lower()
    if mode == "domain" and parsed.port and parsed.port != (443 if parsed.scheme == "https" else 80):
        host += f":{parsed.port}"
    if mode == "ip":
        ip_port = parsed.port
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if ip_port:
            host += f":{ip_port}"
    return {"mode": mode, "base_url": f"{parsed.scheme}://{host}"}


def _is_link(path: Path) -> bool:
    # Windows junctions are reparse points; Path.is_junction requires Python 3.12.
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


class LocalPublisher:
    def control(self, body: dict[str, Any]) -> dict[str, Any]:
        """Only the authenticated local hosts can reach management operations."""
        operation = body["operation"]
        if operation == "shutdown":
            return {"ok": True}
        if operation == "restart":
            self._restart_requested = True
            return {"ok": True}
        owner = body["owner"]
        if not isinstance(owner, str) or not owner:
            raise ValueError("Missing publication owner")
        if operation == "configure-preview":
            return self.configure_preview(owner, body["origin"])
        if operation == "get-publication-origin":
            return self.publication_origin()
        if operation == "configure-publication-origin":
            return self.configure_publication_origin(body.get("mode"), body.get("base_url", ""))
        if operation == "publish":
            return self.publish(Path(body["project_root"]), owner, body["source_path"],
                                entry_file=body.get("entry_file", "index.html"), title=body.get("title", ""),
                                publication_id=body.get("publication_id", ""), source_environment=body["source_environment"])
        if operation == "list":
            return self.list_sites(owner)
        if operation == "unpublish":
            return self.unpublish(body["publication_id"], owner)
        if operation == "migrate":
            return self.migrate(Path(body["legacy_root"]), body["scope"], body["source_environment"])
        raise ValueError("Unknown publisher operation")

    def configure_preview(self, owner: str, origin: str) -> dict[str, Any]:
        """The authenticated host registers its UI, never a browser-supplied Origin."""
        if not re.fullmatch(r"[a-f0-9]{64}:", owner):
            raise ValueError("Invalid preview deployment scope")
        origin = _preview_origin(origin)
        with self._lock:
            path = self.root / ".preview-origins.json"
            origins = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if origins.get(owner[:-1]) != origin:
                origins[owner[:-1]] = origin
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(origins), encoding="utf-8")
                temporary.replace(path)
        return {"ok": True}

    def publication_origin(self) -> dict[str, str]:
        path = self.root / ".publication-origin.json"
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        return _publication_origin(value)

    def configure_publication_origin(self, mode: str, base_url: str) -> dict[str, str]:
        value = _publication_origin({"mode": mode, "base_url": base_url})
        with self._lock:
            previous = self.publication_origin()
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / ".publication-origin.json"
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(value), encoding="utf-8")
            temporary.replace(path)
            try:
                self._reconfigure_public_listener()
            except OSError:
                if previous == {"mode": "local", "base_url": ""}:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(json.dumps(previous), encoding="utf-8")
                raise
        return value

    def frame_ancestors(self, url: str) -> str:
        record, *_ = self._resource(url)
        # Desktop publications keep their existing policy. Each Web deployment
        # may embed only its own publications, including previously created ones.
        if record.get("source_environment") not in {"web-development", "web-installed"}:
            return "'self'"
        with self._lock:
            path = self.root / ".preview-origins.json"
            origins = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            origin = origins.get(record["project_id"].partition(":")[0])
        return "'self'" + (" " + _preview_origin(origin) if origin else "")

    def migrate(self, legacy_root: Path, scope: str, source_environment: str) -> dict[str, Any]:
        """Copy old snapshots, leaving originals intact and retrying incomplete imports."""
        migrated, warnings = [], []
        # Persist completion per source: old metadata may later be removed or damaged.
        marker_root = self.root / ".migrations" / hashlib.sha256((scope + str(legacy_root.resolve())).encode()).hexdigest()
        marker_root.mkdir(parents=True, exist_ok=True)
        for metadata in legacy_root.glob("*/metadata.json"):
            publication_id = metadata.parent.name
            if not _ID.fullmatch(publication_id):
                continue
            temporary = self.root / (".import-" + secrets.token_hex(8))
            try:
                with self._writer(publication_id):
                    marker = marker_root / publication_id
                    if marker.exists():
                        continue
                    destination = self._site(publication_id)
                    if destination.exists():
                        # Also recognize imports performed before migration markers existed.
                        if not self._metadata(publication_id)["project_id"].startswith(scope + ":"):
                            raise ValueError("Legacy publication ID collision; originals retained")
                        marker.touch()
                        continue
                    record = json.loads(metadata.read_text(encoding="utf-8"))
                    owner = scope + ":" + record["project_id"]
                    revision = record["revision"]
                    if not _ID.fullmatch(revision):
                        raise ValueError("Invalid legacy revision")
                    source = metadata.parent / "versions" / revision
                    entry = (source / record["entry_file"]).resolve()
                    if not entry.is_relative_to(source.resolve()) or not entry.is_file():
                        raise ValueError("Legacy publication is missing its HTML entry")
                    if any(_is_link(path) for path in metadata.parent.rglob("*")):
                        raise ValueError("Legacy publication contains links")
                    shutil.copytree(metadata.parent, temporary)
                    record.update(project_id=owner, source_environment=source_environment,
                                  url=f"http://127.0.0.1:{self.port}/published/{publication_id}/{quote(record['entry_file'])}")
                    self._save_metadata(temporary, record)
                    with self._lock:
                        temporary.rename(destination)
                    marker.touch()
                    migrated.append(publication_id)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                warnings.append({"publication_id": publication_id, "error": str(exc)})
            finally:
                if temporary.exists():
                    shutil.rmtree(temporary)
        return {"migrated": migrated, "warnings": warnings}

    def __init__(self, root: Path, port: int = 8870, *, public_listener: tuple[str, int] | None = None):
        self.root = root.resolve()
        self.port = port
        self._configured_public_listener = public_listener
        self._lock = threading.RLock()
        self._writers: dict[str, threading.RLock] = {}
        self.token = ""
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._public_server: ThreadingHTTPServer | None = None
        self._public_thread: threading.Thread | None = None
        self._public_listener_key: tuple[str, int] | None = None
        self._handler_class = None
        self._restart_requested = False

    @staticmethod
    def _make_server(host: str, port: int, handler):
        try:
            is_ipv6 = ipaddress.ip_address(host).version == 6
        except ValueError:
            is_ipv6 = False
        if not is_ipv6:
            return ThreadingHTTPServer((host, port), handler)

        class IPv6ThreadingHTTPServer(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        return IPv6ThreadingHTTPServer((host, port), handler)

    def _desired_public_listener(self) -> tuple[str, int] | None:
        if self._configured_public_listener is not None:
            return self._configured_public_listener
        settings = self.publication_origin()
        if settings["mode"] != "ip":
            return None
        parsed = urlsplit(settings["base_url"])
        host = parsed.hostname or ""
        port = parsed.port or self.port
        return host, port

    def _reconfigure_public_listener(self) -> None:
        desired = self._desired_public_listener()
        if desired == self._public_listener_key:
            return
        replacement = None
        replacement_thread = None
        if desired is not None and desired != ("127.0.0.1", self.port):
            if self._handler_class is None:
                raise OSError("Publisher server is not ready to bind a public address")
            replacement = self._make_server(*desired, self._handler_class)
            replacement_thread = threading.Thread(
                target=replacement.serve_forever, daemon=True, name="published-websites-ip",
            )
            replacement_thread.start()
        elif desired == ("127.0.0.1", self.port):
            # The IPv4 management listener already serves public files on this exact socket.
            replacement = self._server
        previous, previous_thread = self._public_server, self._public_thread
        self._public_server = replacement if replacement is not self._server else None
        self._public_thread = replacement_thread
        self._public_listener_key = desired
        if previous is not None:
            previous.shutdown()
            previous.server_close()
            if previous_thread is not None:
                previous_thread.join(timeout=5)

    def _shutdown_servers(self) -> None:
        servers = [server for server in (self._server, self._public_server) if server is not None]
        for server in servers:
            threading.Thread(target=server.shutdown, daemon=True).start()

    def _writer(self, publication_id: str):
        self._site(publication_id)  # Validate before allocating a lock.
        with self._lock:
            return self._writers.setdefault(publication_id, threading.RLock())

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            publisher = self

            class Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    if self.path != "/_publisher/control" or not self.authorized():
                        self.send_error(403)
                        return
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        if not 0 < length <= 32_000:
                            raise ValueError("Invalid request size")
                        body = json.loads(self.rfile.read(length))
                        shutdown = body.get("operation") in {"shutdown", "restart"}
                        result = publisher.control(body)
                        self.json_response(200, result)
                        if shutdown:
                            threading.Thread(target=publisher._shutdown_servers, daemon=True).start()
                    except (ValueError, OSError, KeyError, TypeError) as exc:
                        self.json_response(400, {"error": str(exc)})

                def authorized(self):
                    local = self.connection.getsockname()
                    return (
                        local[0] == "127.0.0.1"
                        and
                        local[1] == publisher.port
                        and
                        self.headers.get("Host") == f"127.0.0.1:{publisher.port}"
                        and not self.headers.get("Origin")
                        and not self.headers.get("Sec-Fetch-Site")
                        and secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + publisher.token)
                    )

                def json_response(self, status, value):
                    data = json.dumps(value).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                def do_GET(self):
                    self.serve(head=False)

                def do_HEAD(self):
                    self.serve(head=True)

                def serve(self, *, head: bool):
                    if self.path == "/_publisher/status":
                        if self.authorized():
                            listener = publisher._public_listener_key
                            public_listener = None
                            if listener is not None:
                                host = f"[{listener[0]}]" if ":" in listener[0] else listener[0]
                                public_listener = f"{host}:{listener[1]}"
                            self.json_response(200, {
                                "service": "hyperagent-publisher",
                                "protocol": 1,
                                "pid": os.getpid(),
                                "root": hashlib.sha256(str(publisher.root).encode()).hexdigest(),
                                "port": publisher.port,
                                "publication_origin": publisher.publication_origin(),
                                "public_listener": public_listener,
                            })
                        else:
                            self.send_error(403)
                        return
                    try:
                        redirect = publisher.document_url(self.path, self.headers.get("Host", ""))
                        if redirect:
                            self.send_response(302)
                            self.send_header("Location", redirect)
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        content, media_type = publisher.read_url(self.path)
                        frame_ancestors = publisher.frame_ancestors(self.path)
                    except (ValueError, OSError, KeyError):
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", media_type)
                    self.send_header("Content-Length", str(len(content)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Referrer-Policy", "no-referrer")
                    ip_mode = publisher.publication_origin()["mode"] == "ip"
                    self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if ip_mode else "same-origin")
                    if ip_mode:
                        self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Origin-Agent-Cluster", "?1")
                    same_origin = " allow-same-origin" if publisher.allows_same_origin(self.path) else ""
                    self.send_header("Content-Security-Policy", f"sandbox allow-scripts{same_origin} allow-forms allow-popups; base-uri 'self'; object-src 'none'; frame-ancestors {frame_ancestors}")
                    self.end_headers()
                    if not head:
                        self.wfile.write(content)

                def log_message(self, *_args):
                    pass

            self._handler_class = Handler
            server = self._make_server("127.0.0.1", self.port, Handler)
            self.port = server.server_port
            self._server = server
            try:
                self._reconfigure_public_listener()
            except OSError:
                logger.exception("Unable to bind configured publication listener; loopback management remains available")
            # Do not expose the ready status until any configured public listener is bound too.
            self._thread = threading.Thread(target=server.serve_forever, daemon=True, name="published-websites")
            self._thread.start()

    def stop(self) -> None:
        for server in (self._public_server, self._server):
            if server is not None:
                server.shutdown()
                server.server_close()
        for thread in (self._public_thread, self._thread):
            if thread is not None:
                thread.join(timeout=5)
        self._public_server = None
        self._public_thread = None
        self._public_listener_key = None
        self._server = None
        self._thread = None
        self._handler_class = None

    def _site(self, publication_id: str) -> Path:
        if not _ID.fullmatch(publication_id):
            raise ValueError("Invalid publication ID")
        site = self.root / publication_id
        if site.is_symlink() or site.resolve().parent != self.root:
            raise ValueError("Invalid publication directory")
        return site

    def _metadata(self, publication_id: str, project_id: str | None = None) -> dict[str, Any]:
        record = json.loads((self._site(publication_id) / "metadata.json").read_text(encoding="utf-8"))
        if project_id is not None and record["project_id"] != project_id:
            raise ValueError("Publication does not belong to this project")
        return record

    def _save_metadata(self, site: Path, record: dict[str, Any]) -> None:
        temporary = site / "metadata.tmp"
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(site / "metadata.json")

    def _result(self, record: dict[str, Any]) -> dict[str, Any]:
        result = {key: record[key] for key in ("publication_id", "title", "url", "active", "created_at", "updated_at", "file_count", "byte_size", "entry_file", "source_environment")}
        result["url"] = self.publication_url(record["publication_id"], record["entry_file"])
        return result

    def publication_url(self, publication_id: str, entry_file: str) -> str:
        settings = self.publication_origin()
        path = f"/published/{publication_id}/{quote(entry_file)}"
        if settings["mode"] == "local":
            return f"http://127.0.0.1:{self.port}{path}"
        if settings["mode"] == "ip":
            parsed = urlsplit(settings["base_url"])
            host = parsed.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            port = parsed.port or self.port
            return f"http://{host}:{port}{path}"
        parsed = urlsplit(settings["base_url"])
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def _check_publication(self, record: dict[str, Any]) -> dict[str, Any]:
        if not record["active"]:
            return {"ok": False, "status": "unpublished", "message": "Website is unpublished"}
        desired = self._desired_public_listener()
        if desired is not None and self._public_listener_key != desired:
            return {"ok": False, "status": "listener_unavailable", "message": "Configured public listener is not active"}
        try:
            _, _, target, _, _ = self._resource(
                f"/published/{record['publication_id']}/{quote(record['entry_file'])}"
            )
            with target.open("rb") as entry:
                entry.read(1)
        except (ValueError, OSError, KeyError):
            return {"ok": False, "status": "entry_unavailable", "message": "Published entry file is missing or unreadable"}
        return {"ok": True, "status": "available", "message": "Published entry file is readable by the publisher"}

    def publish(self, project_root: Path, project_id: str, source_path: str, *, entry_file: str = "index.html", title: str = "", publication_id: str = "", source_environment: str = "") -> dict[str, Any]:
        project_root = project_root.resolve()
        source = (project_root / source_path).resolve()
        if not source.is_relative_to(project_root):
            raise ValueError("Source must be inside the current project")
        if source.is_file():
            entry_file = source.name
            source = source.parent
        if not source.is_dir() or source.is_relative_to(self.root) or self.root.is_relative_to(source):
            raise ValueError("Choose a static website directory inside the current project")
        entry = (source / entry_file).resolve()
        if not entry.is_relative_to(source) or not entry.is_file() or entry.suffix.lower() not in {".html", ".htm"}:
            raise ValueError("entry_file must point to an HTML file inside the website directory")
        entry_file = entry.relative_to(source).as_posix()
        updating = bool(publication_id)
        publication_id = publication_id or secrets.token_hex(8)
        with self._writer(publication_id):
            previous = self._metadata(publication_id, project_id) if updating else None
            if previous and previous["entry_file"] != entry_file:
                raise ValueError("Keep the same entry_file when updating to preserve the published URL")
            site = self._site(publication_id)
            revision = secrets.token_hex(8)
            target = self.root / (".stage-" + revision)
            target.mkdir(parents=True, exist_ok=False)
            count = size = 0
            try:
                for current, dirs, files in os.walk(source, followlinks=False):
                    current_path = Path(current)
                    dirs[:] = [name for name in dirs if not name.startswith(".") and name not in _EXCLUDED and not _is_link(current_path / name)]
                    for name in files:
                        original = current_path / name
                        if name.startswith(".") or original.suffix.lower() not in _ASSETS:
                            continue
                        if _is_link(original) or not original.resolve().is_relative_to(source):
                            raise ValueError("Website assets must not link outside the source directory")
                        count += 1
                        size += original.stat().st_size
                        if count > MAX_PUBLISH_FILES or size > MAX_PUBLISH_BYTES:
                            raise ValueError("Website exceeds the 2000 file / 50 MB publication limit")
                        destination = target / original.relative_to(source)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(original, destination)
                if not (target / entry_file).is_file():
                    raise ValueError("HTML entry was excluded; use a non-hidden website directory")
                now = datetime.now(UTC).isoformat()
                record = {
                    "publication_id": publication_id, "project_id": project_id, "source_environment": source_environment,
                    "title": title.strip() or (previous["title"] if previous else entry.stem),
                    "created_at": previous["created_at"] if previous else now, "updated_at": now,
                    "active": True, "revision": revision, "entry_file": entry_file,
                    "revisions": [*(previous.get("revisions", [previous["revision"]]) if previous else []), revision],
                    "url": f"http://127.0.0.1:{self.port}/published/{publication_id}/{quote(entry_file)}",
                    "file_count": count, "byte_size": size,
                }
                with self._lock:
                    (site / "versions").mkdir(parents=True, exist_ok=True)
                    target.rename(site / "versions" / revision)
                    target = site / "versions" / revision
                    self._save_metadata(site, record)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            # Retain committed revisions: open documents must finish loading their assets.
            return self._result(record)

    def unpublish(self, publication_id: str, project_id: str) -> dict[str, Any]:
        with self._writer(publication_id), self._lock:
            record = self._metadata(publication_id, project_id)
            record.update(active=False, updated_at=datetime.now(UTC).isoformat())
            self._save_metadata(self._site(publication_id), record)
            return self._result(record)

    def list_sites(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            records = []
            for path in self.root.glob("*/metadata.json"):
                try:
                    record = self._metadata(path.parent.name, project_id)
                    result = self._result(record)
                    result["check"] = self._check_publication(record)
                    records.append(result)
                except (ValueError, OSError, KeyError):
                    continue
            return {"publications": sorted(records, key=lambda record: record["updated_at"], reverse=True)}

    def _resource(self, url: str):
        path = unquote(urlsplit(url).path)
        parts = path.split("/")
        if len(parts) < 4 or parts[1] != "published":
            raise ValueError("Not a published website")
        with self._lock:
            record = self._metadata(parts[2])
        if not record["active"]:
            raise ValueError("Website is unpublished")
        revision = record["revision"]
        resources = parts[3:]
        pinned = len(resources) >= 3 and resources[0] == "v" and bool(_ID.fullmatch(resources[1]))
        if pinned:
            if len(resources) < 3:
                raise ValueError("Invalid version path")
            revision, resources = resources[1], resources[2:]
        if not _ID.fullmatch(revision):
            raise ValueError("Invalid revision")
        if revision not in record.get("revisions", [record["revision"]]):
            raise ValueError("Unknown revision")
        root = self._site(parts[2]) / "versions" / revision
        resource = "/".join(resources) or record["entry_file"]
        if "\\" in resource or any(part.startswith(".") for part in resource.split("/") if part):
            raise ValueError("Invalid resource path")
        target = (root / resource).resolve()
        if not target.is_relative_to(root.resolve()):
            raise ValueError("Invalid resource path")
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            raise ValueError("Resource not found")
        return record, revision, target, root, pinned

    def document_url(self, url: str, host: str) -> str | None:
        """Only a site's own origin serves bytes; legacy origin only redirects."""
        record, revision, target, root, pinned = self._resource(url)
        publication_id = record["publication_id"]
        settings = self.publication_origin()
        if settings["mode"] == "domain":
            base = urlsplit(settings["base_url"])
            canonical_host = base.netloc
            legacy_host = f"{publication_id}.{base.hostname}"
            if base.port:
                legacy_host += f":{base.port}"
            default_port = 443 if base.scheme == "https" else 80
            explicit_base_host = f"{base.hostname}:{base.port or default_port}"
            explicit_legacy_host = f"{legacy_host}:{base.port or default_port}"
            canonical_origin = f"{base.scheme}://{canonical_host}"
        elif settings["mode"] == "ip":
            base = urlsplit(settings["base_url"])
            hostname = base.hostname or ""
            if ":" in hostname:
                hostname = f"[{hostname}]"
            canonical_port = base.port or self.port
            canonical_host = f"{hostname}:{canonical_port}"
            canonical_origin = f"http://{canonical_host}"
        else:
            canonical_host = f"127.0.0.1:{self.port}"
            canonical_origin = f"http://{canonical_host}"
        allowed_hosts = {canonical_host, f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if settings["mode"] == "domain":
            # Accept legacy per-site subdomains and redirect them to the shared origin.
            allowed_hosts.update({legacy_host, explicit_legacy_host, explicit_base_host})
        if host not in allowed_hosts:
            raise ValueError("Wrong website origin")
        resource = quote(target.relative_to(root).as_posix())
        canonical_path = f"/published/{publication_id}/v/{revision}/{resource}"
        should_redirect = host != canonical_host or not pinned or unquote(urlsplit(url).path) != unquote(canonical_path)
        if should_redirect:
            query = urlsplit(url).query
            return f"{canonical_origin}{canonical_path}" + ("?" + query if query else "")
        return None

    def allows_same_origin(self, url: str) -> bool:
        return self.publication_origin()["mode"] != "ip"

    def read_url(self, url: str) -> tuple[bytes, str]:
        _, _, target, _, _ = self._resource(url)
        # Revisions are immutable, so copying or reading another site cannot block this read.
        return target.read_bytes(), mimetypes.guess_type(target.name)[0] or "application/octet-stream"



def run_server(root: Path, port: int) -> None:
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    publisher = LocalPublisher(root, port, public_listener=_configured_public_listener(port))
    publisher.token = (root / ".control-token").read_text(encoding="ascii").strip()
    if len(publisher.token) < 40:
        raise ValueError("Invalid publisher control token")
    publisher.start()
    try:
        publisher._thread.join()
    finally:
        publisher.stop()
    if publisher._restart_requested:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="HyperAgent independent local website publisher")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    run_server(args.root, args.port)


if __name__ == "__main__":
    main()
