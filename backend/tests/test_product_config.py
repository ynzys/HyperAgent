from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.product import (
    APP_IDENTIFIER,
    ATTACHMENT_MARKER_PREFIX,
    DATA_DIR_NAME,
    DEFAULT_UPDATE_URL,
    LEGACY_TECHNICAL_PREFIX,
    DISPLAY_NAME,
    PRODUCT_NAME,
    PRODUCT_SLUG,
    PROJECT_DIR_NAME,
    SIDECAR_NAME,
    TECHNICAL_PREFIX,
    env,
    env_name,
    lookup_env_value,
    project_state_dir,
    provenance_path,
    resolve_state_root,
    rename_legacy_env_name,
)


ROOT = Path(__file__).resolve().parents[2]


def test_product_config_matches_packaging_identity() -> None:
    config = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))
    tauri = json.loads((ROOT / "frontend" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    pyproject = (ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")

    assert tauri["productName"] == config["productName"]
    assert tauri["identifier"] == config["appIdentifier"]
    assert tauri["app"]["windows"][0]["title"] == config["productName"]
    assert tauri["plugins"]["updater"]["endpoints"] == [config["update"]["defaultUrl"]]
    assert tauri["bundle"]["externalBin"] == [f"binaries/{config['runtime']['sidecarName']}"]
    assert package["name"] == config["packages"]["frontend"]
    assert f'name = "{config["packages"]["backend"]}"' in pyproject
    assert PRODUCT_NAME == config["productName"]
    assert DISPLAY_NAME == config["displayName"]
    assert DISPLAY_NAME == "HyperAgent"
    assert " " not in config["productName"]
    assert config["update"]["ossPrefix"] == "hyperagent"
    assert "/hyperagent/" in config["update"]["defaultUrl"]
    assert config["appIdentifier"] == "com.hyperagent.desktop"
    assert config["paths"]["dataDirName"] == ".hyperagent"
    assert PRODUCT_SLUG == config["slug"]
    assert APP_IDENTIFIER == config["appIdentifier"]
    assert SIDECAR_NAME == config["runtime"]["sidecarName"]
    assert DEFAULT_UPDATE_URL == config["update"]["defaultUrl"]
    assert ATTACHMENT_MARKER_PREFIX == config["runtime"]["attachmentMarkerPrefix"]


def test_product_name_is_used_consistently_in_packaging() -> None:
    tauri = json.loads((ROOT / "frontend" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    prepare = (ROOT / "scripts" / "prepare-tauri-release-config.py").read_text(encoding="utf-8")
    download_page = (ROOT / "scripts" / "make-download-page.py").read_text(encoding="utf-8")
    build_release = (ROOT / "scripts" / "build-release.py").read_text(encoding="utf-8")
    release_yml = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    desktop_release_workflow = (ROOT / ".github" / "workflows" / "desktop-platform-release.yml").read_text(encoding="utf-8")
    sidebar = (ROOT / "frontend" / "src" / "WorkspaceSidebar.tsx").read_text(encoding="utf-8")
    config = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))

    assert tauri["productName"] == config["productName"]
    assert tauri["app"]["windows"][0]["title"] == config["productName"]
    assert tauri["productName"] == config["displayName"]
    assert 'windows[0]["title"] = product["productName"]' in prepare
    assert "displayName" not in prepare
    assert 'PRODUCT_NAME = PRODUCT["productName"]' in download_page
    assert 'PRODUCT_NAME = PRODUCT["productName"]' in build_release
    assert "python scripts/product-config.py productName" in desktop_release_workflow
    assert "displayName" not in release_yml
    assert '"HyperDesktop"' in sidebar
    assert '"HyperCloud"' in sidebar


def test_env_name_uses_technical_prefix() -> None:
    assert env_name("DATA_DIR") == f"{TECHNICAL_PREFIX}_DATA_DIR"
    assert rename_legacy_env_name("HYPERAGENT_MODEL_ABC_API_KEY") == f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY"
    assert rename_legacy_env_name(f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY") == f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY"


def test_resolve_state_root_honors_explicit_env(tmp_path, monkeypatch) -> None:
    target = tmp_path / "explicit-data"
    monkeypatch.setenv(env_name("DATA_DIR"), str(target))
    assert resolve_state_root() == target


def test_resolve_state_root_keeps_hydroagent_data_separate(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    hydroagent = home / ".hydroagent"
    current = home / DATA_DIR_NAME
    hydroagent.mkdir(parents=True)
    (hydroagent / "foundation.sqlite3").write_text("hydroagent", encoding="utf-8")
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert resolve_state_root() == current
    assert not current.exists()
    assert (hydroagent / "foundation.sqlite3").read_text(encoding="utf-8") == "hydroagent"


def test_source_runtime_defaults_to_isolated_development_data(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    installed = home / DATA_DIR_NAME
    installed.mkdir(parents=True)
    (installed / "foundation.sqlite3").write_text("installed", encoding="utf-8")
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delattr(sys, "frozen", raising=False)

    assert resolve_state_root() == home / f"{DATA_DIR_NAME}-dev"
    assert (installed / "foundation.sqlite3").read_text(encoding="utf-8") == "installed"


def test_source_runtime_rejects_an_explicit_installed_data_directory(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    installed = home / DATA_DIR_NAME
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv(env_name("DATA_DIR"), str(installed))

    with pytest.raises(RuntimeError, match="source Runtime cannot use the installed data directory"):
        resolve_state_root()


def test_project_state_dir_does_not_adopt_hydroagent_project_data(tmp_path) -> None:
    project = tmp_path / "project"
    hydroagent = project / ".hydroagent"
    current = project / PROJECT_DIR_NAME
    (hydroagent / "skills").mkdir(parents=True)
    (hydroagent / "skills" / "existing.md").write_text("HydroAgent data", encoding="utf-8")
    assert project_state_dir(project) == current
    assert not current.exists()
    assert (hydroagent / "skills" / "existing.md").read_text(encoding="utf-8") == "HydroAgent data"


def test_provenance_path_keeps_hydroagent_installation_records_separate(tmp_path) -> None:
    root = tmp_path / "skills"
    root.mkdir()
    hydroagent = root / ".hydroagent-installations.json"
    current = root / ".hyperagent-installations.json"
    hydroagent.write_text("{\"product\": \"HydroAgent\"}", encoding="utf-8")
    assert provenance_path(root) == current
    assert provenance_path(root, for_write=True) == current
    assert not current.exists()
    assert hydroagent.exists()

def test_launch_scripts_read_product_config() -> None:
    start_ds = (ROOT / "scripts" / "start-ds.ps1").read_text(encoding="utf-8")
    start_dev = (ROOT / "scripts" / "start-dev.ps1").read_text(encoding="utf-8")
    start_sh = (ROOT / "scripts" / "start-all.sh").read_text(encoding="utf-8")
    product_ps1 = (ROOT / "scripts" / "product.ps1").read_text(encoding="utf-8")
    assert "product.ps1" in start_ds
    assert "product.ps1" in start_dev
    assert "scripts/product-config.py" in start_sh
    assert "Resolve-ProductDevelopmentStateRoot" in start_ds
    assert "Resolve-ProductDevelopmentStateRoot" in start_dev
    assert "Resolve-ProductStateRoot" in product_ps1
    assert "DATA_ROOT=\"$HOME/${DATA_DIR_NAME}-dev\"" in start_sh
    assert "LOG_ROOT=\"$STATE_ROOT/logs\"" in start_sh
    assert "-dev" in product_ps1
    assert "HYPERAGENT_DATA_DIR" not in start_ds
    assert "HYPERAGENT_DATA_DIR" not in start_dev
    assert "HYPERAGENT_DATA_DIR" not in start_sh


def test_env_uses_hyperagent_prefix(monkeypatch) -> None:
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setenv(f"{LEGACY_TECHNICAL_PREFIX}_DATA_DIR", "/tmp/legacy-data")
    assert env("DATA_DIR") == "/tmp/legacy-data"


def test_env_does_not_read_hydroagent_process_configuration(monkeypatch) -> None:
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setenv("HYDROAGENT_DATA_DIR", "/tmp/hydroagent-data")
    assert env("DATA_DIR") is None


def test_lookup_env_value_reads_renamed_legacy_name(monkeypatch) -> None:
    monkeypatch.delenv(f"{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY", raising=False)
    monkeypatch.setenv(env_name("FILESYSTEM_API_KEY"), "secret")
    assert lookup_env_value(f"{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY") == "secret"


def test_resolve_state_root_keeps_hydroagent_data_separate_when_hyperagent_default_is_explicit(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    hydroagent = home / ".hydroagent"
    current = home / DATA_DIR_NAME
    hydroagent.mkdir(parents=True)
    (hydroagent / "foundation.sqlite3").write_text("hydroagent", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv(env_name("DATA_DIR"), str(current))
    assert resolve_state_root() == current
    assert not current.exists()
    assert (hydroagent / "foundation.sqlite3").read_text(encoding="utf-8") == "hydroagent"


def test_resolve_state_root_does_not_replace_hyperagent_stub_with_hydroagent_profile(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    hydroagent = home / ".hydroagent"
    current = home / DATA_DIR_NAME
    (current / "logs").mkdir(parents=True)
    (current / "logs" / "backend.log").write_text("startup", encoding="utf-8")
    hydroagent.mkdir(parents=True)
    (hydroagent / "foundation.sqlite3").write_text("hydroagent", encoding="utf-8")
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert resolve_state_root() == current
    assert (current / "logs" / "backend.log").read_text(encoding="utf-8") == "startup"
    assert (hydroagent / "foundation.sqlite3").read_text(encoding="utf-8") == "hydroagent"

