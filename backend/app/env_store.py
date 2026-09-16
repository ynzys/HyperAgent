from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .product import PRODUCT_NAME, rename_legacy_env_name


ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class LocalEnvStore:
    """Small, Runtime-owned .env store for local service credentials.

    Values are never stored in SQLite. A local-only API may explicitly request
    a value for this personal Runtime's settings screen.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.values = self._read()

    def migrate_legacy_prefix(self) -> None:
        migrated = {rename_legacy_env_name(name): value for name, value in self.values.items()}
        if migrated == self.values:
            return
        self.values = migrated
        self._write()

    def load_into_process(self) -> None:
        for name, value in self.values.items():
            os.environ[name] = value

    def configured(self, name: str) -> bool:
        return bool(os.environ.get(name) or self.values.get(name))

    def managed_names(self) -> list[str]:
        """Return names persisted by this Runtime without exposing values."""
        return sorted(self.values)

    def value(self, name: str) -> str:
        """Return a credential stored by this Runtime, never a process-only value."""
        self._validate_name(name)
        return self.values.get(name, "")

    def set(self, name: str, value: str) -> None:
        self._validate_name(name)
        previous_values = dict(self.values)
        had_env_value = name in os.environ
        previous_env_value = os.environ.get(name)
        try:
            self.values[name] = value
            self._write()
            os.environ[name] = value
        except Exception:
            self.values = previous_values
            if had_env_value and previous_env_value is not None:
                os.environ[name] = previous_env_value
            else:
                os.environ.pop(name, None)
            raise

    def remove(self, name: str) -> None:
        self._validate_name(name)
        previous_values = dict(self.values)
        had_env_value = name in os.environ
        previous_env_value = os.environ.get(name)
        try:
            self.values.pop(name, None)
            self._write()
            os.environ.pop(name, None)
        except Exception:
            self.values = previous_values
            if had_env_value and previous_env_value is not None:
                os.environ[name] = previous_env_value
            else:
                os.environ.pop(name, None)
            raise

    def _read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        values: dict[str, str] = {}
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, raw_value = line.split("=", 1)
            name = name.strip()
            if not ENV_NAME.fullmatch(name):
                continue
            try:
                value = json.loads(raw_value)
            except json.JSONDecodeError:
                value = raw_value
            if isinstance(value, str):
                values[name] = value
        return values

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"# {PRODUCT_NAME} local credentials. Do not commit this file."]
        lines.extend(f"{name}={json.dumps(value)}" for name, value in sorted(self.values.items()))
        payload = "\n".join(lines) + "\n"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as temp:
            temp.write(payload)
            temp_path = Path(temp.name)
        temp_path.replace(self.path)

    @staticmethod
    def _validate_name(name: str) -> None:
        if not ENV_NAME.fullmatch(name):
            raise ValueError("Invalid API key environment variable name")
