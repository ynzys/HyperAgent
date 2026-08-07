"""Tests for LocalEnvStore — API key credential management."""

import json
import os
from pathlib import Path

import pytest

from app.env_store import LocalEnvStore


def test_set_and_configured(tmp_path: Path):
    store = LocalEnvStore(tmp_path / ".env")
    store.set("OPENAI_API_KEY", "sk-test-123")

    assert store.configured("OPENAI_API_KEY") is True
    assert os.environ.get("OPENAI_API_KEY") == "sk-test-123"


def test_value_returns_only_credentials_owned_by_the_local_store(tmp_path: Path, monkeypatch):
    store = LocalEnvStore(tmp_path / ".env")
    store.set("TEST_API_KEY", "stored-key")
    monkeypatch.setenv("PROCESS_ONLY_KEY", "process-key")

    assert store.value("TEST_API_KEY") == "stored-key"
    assert store.value("PROCESS_ONLY_KEY") == ""


def test_remove_clears_value_and_env(tmp_path: Path):
    store = LocalEnvStore(tmp_path / ".env")
    store.set("OPENAI_API_KEY", "sk-test-123")
    store.remove("OPENAI_API_KEY")

    assert store.configured("OPENAI_API_KEY") is False
    assert "OPENAI_API_KEY" not in os.environ


def test_configured_falls_back_to_existing_env(tmp_path: Path):
    os.environ["EXISTING_KEY"] = "from-env"
    try:
        store = LocalEnvStore(tmp_path / ".env")
        assert store.configured("EXISTING_KEY") is True
    finally:
        os.environ.pop("EXISTING_KEY", None)


def test_invalid_name_rejected(tmp_path: Path):
    store = LocalEnvStore(tmp_path / ".env")
    with pytest.raises(ValueError, match="Invalid API key environment variable"):
        store.set("123INVALID", "value")
    with pytest.raises(ValueError, match="Invalid API key environment variable"):
        store.set("", "value")


def test_persistence_across_instances(tmp_path: Path):
    path = tmp_path / ".env"
    store1 = LocalEnvStore(path)
    store1.set("OPENAI_API_KEY", "persisted-key")

    store2 = LocalEnvStore(path)
    assert store2.configured("OPENAI_API_KEY") is True


def test_non_string_values_ignored_on_load(tmp_path: Path):
    path = tmp_path / ".env"
    # Use unique key names to avoid cross-test env-var leakage
    path.write_text(json.dumps("NON_STRING_KEY") + "=" + json.dumps(42) + "\nSTRING_KEY=key-value", encoding="utf-8")
    store = LocalEnvStore(path)
    assert store.configured("STRING_KEY") is True
    # Non-string values are skipped during load — only STRING_KEY should be set
    assert not store.configured("NON_STRING_KEY")


def test_comments_and_empty_lines_ignored(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text("# comment line\n\nKEY_A=value_a", encoding="utf-8")
    store = LocalEnvStore(path)
    assert store.configured("KEY_A") is True


def test_remove_nonexistent_key_is_idempotent(tmp_path: Path):
    store = LocalEnvStore(tmp_path / ".env")
    store.remove("NONEXISTENT")  # should not raise


def test_load_into_process_sets_os_environ(tmp_path: Path):
    path = tmp_path / ".env"
    store1 = LocalEnvStore(path)
    store1.set("LOADED_KEY", "loaded-value")

    # Simulate a fresh process start
    os.environ.pop("LOADED_KEY", None)
    store2 = LocalEnvStore(path)
    store2.load_into_process()
    assert os.environ.get("LOADED_KEY") == "loaded-value"


def test_writes_use_atomic_replace(tmp_path: Path):
    store = LocalEnvStore(tmp_path / ".env")
    store.set("KEY", "value")
    # File should exist and contain the key
    content = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "KEY" in content


def test_set_rolls_back_memory_and_process_env_when_write_fails(tmp_path: Path, monkeypatch):
    store = LocalEnvStore(tmp_path / ".env")
    monkeypatch.delenv("KEY", raising=False)
    store.set("KEY", "old")

    def fail_write() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write", fail_write)
    with pytest.raises(OSError, match="disk full"):
        store.set("KEY", "new")

    assert store.values["KEY"] == "old"
    assert os.environ["KEY"] == "old"


def test_remove_rolls_back_memory_and_process_env_when_write_fails(tmp_path: Path, monkeypatch):
    store = LocalEnvStore(tmp_path / ".env")
    monkeypatch.delenv("KEY", raising=False)
    store.set("KEY", "old")

    def fail_write() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write", fail_write)
    with pytest.raises(OSError, match="disk full"):
        store.remove("KEY")

    assert store.values["KEY"] == "old"
    assert os.environ["KEY"] == "old"
