from __future__ import annotations

import json
from pathlib import Path

from app.product import (
    APP_IDENTIFIER,
    ATTACHMENT_MARKER_PREFIX,
    DATA_DIR_NAME,
    DEFAULT_UPDATE_URL,
    LEGACY_DATA_DIR_NAME,
    LEGACY_PROJECT_DIR_NAME,
    LEGACY_TECHNICAL_PREFIX,
    DISPLAY_NAME,
    PRODUCT_NAME,
    PRODUCT_SLUG,
    PROJECT_DIR_NAME,
    SIDECAR_NAME,
    TECHNICAL_PREFIX,
    adopt_legacy_process_env,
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
    assert DISPLAY_NAME == "Hydro Desktop"
    assert " " not in config["productName"]
    assert config["update"]["ossPrefix"] == "hydroagent"
    assert "/hydroagent/" in config["update"]["defaultUrl"]
    assert "hyperagent" not in config["update"]["defaultUrl"]
    assert PRODUCT_SLUG == config["slug"]
    assert APP_IDENTIFIER == config["appIdentifier"]
    assert SIDECAR_NAME == config["runtime"]["sidecarName"]
    assert DEFAULT_UPDATE_URL == config["update"]["defaultUrl"]
    assert ATTACHMENT_MARKER_PREFIX == config["runtime"]["attachmentMarkerPrefix"]


def test_display_name_stays_out_of_packaging() -> None:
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
    assert tauri["productName"] != config["displayName"]
    assert 'windows[0]["title"] = product["productName"]' in prepare
    assert "displayName" not in prepare
    assert 'PRODUCT_NAME = PRODUCT["productName"]' in download_page
    assert 'PRODUCT_NAME = PRODUCT["productName"]' in build_release
    assert "python scripts/product-config.py productName" in desktop_release_workflow
    assert "displayName" not in release_yml
    assert "PRODUCT_DISPLAY_NAME" in sidebar


def test_env_name_uses_technical_prefix() -> None:
    assert env_name("DATA_DIR") == f"{TECHNICAL_PREFIX}_DATA_DIR"
    assert rename_legacy_env_name("HYPERAGENT_MODEL_ABC_API_KEY") == f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY"
    assert rename_legacy_env_name(f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY") == f"{TECHNICAL_PREFIX}_MODEL_ABC_API_KEY"


def test_resolve_state_root_honors_explicit_env(tmp_path, monkeypatch) -> None:
    target = tmp_path / "explicit-data"
    monkeypatch.setenv(env_name("DATA_DIR"), str(target))
    assert resolve_state_root() == target


def test_resolve_state_root_adopts_legacy_home_dir(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    legacy = home / LEGACY_DATA_DIR_NAME
    current = home / DATA_DIR_NAME
    legacy.mkdir(parents=True)
    (legacy / "foundation.sqlite3").write_text("ok", encoding="utf-8")
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert resolve_state_root() == current
    assert current.exists()
    assert not legacy.exists()
    assert (current / "foundation.sqlite3").read_text(encoding="utf-8") == "ok"


def test_project_state_dir_adopts_legacy_project_dir(tmp_path) -> None:
    project = tmp_path / "project"
    legacy = project / LEGACY_PROJECT_DIR_NAME
    current = project / PROJECT_DIR_NAME
    (legacy / "skills").mkdir(parents=True)
    assert project_state_dir(project) == current
    assert current.exists()
    assert not legacy.exists()


def test_provenance_path_reads_legacy_and_writes_new(tmp_path) -> None:
    root = tmp_path / "skills"
    root.mkdir()
    legacy = root / ".hyperagent-installations.json"
    current = root / ".hydroagent-installations.json"
    legacy.write_text("{\"version\": 1}", encoding="utf-8")
    assert provenance_path(root) == legacy
    assert provenance_path(root, for_write=True) == current
    assert current.exists()
    assert not legacy.exists()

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
    assert "HYDROAGENT_DATA_DIR" not in start_ds
    assert "HYDROAGENT_DATA_DIR" not in start_dev
    assert "HYDROAGENT_DATA_DIR" not in start_sh


def test_env_falls_back_to_legacy_prefix(monkeypatch) -> None:
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setenv(f"{LEGACY_TECHNICAL_PREFIX}_DATA_DIR", "/tmp/legacy-data")
    assert env("DATA_DIR") == "/tmp/legacy-data"


def test_lookup_env_value_reads_renamed_legacy_name(monkeypatch) -> None:
    monkeypatch.delenv(f"{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY", raising=False)
    monkeypatch.setenv(env_name("FILESYSTEM_API_KEY"), "secret")
    assert lookup_env_value(f"{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY") == "secret"


def test_adopt_legacy_process_env_copies_missing_current_names(monkeypatch) -> None:
    monkeypatch.delenv(env_name("TIMING_LOGS"), raising=False)
    monkeypatch.setenv(f"{LEGACY_TECHNICAL_PREFIX}_TIMING_LOGS", "1")
    adopt_legacy_process_env()
    assert env("TIMING_LOGS") == "1"


def test_resolve_state_root_adopts_when_explicit_default_is_set(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    legacy = home / LEGACY_DATA_DIR_NAME
    current = home / DATA_DIR_NAME
    legacy.mkdir(parents=True)
    (legacy / "foundation.sqlite3").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv(env_name("DATA_DIR"), str(current))
    assert resolve_state_root() == current
    assert current.exists()
    assert not legacy.exists()
    assert (current / "foundation.sqlite3").read_text(encoding="utf-8") == "ok"


def test_resolve_state_root_replaces_log_stub_with_legacy_profile(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    legacy = home / LEGACY_DATA_DIR_NAME
    current = home / DATA_DIR_NAME
    (current / "logs").mkdir(parents=True)
    (current / "logs" / "backend.log").write_text("startup", encoding="utf-8")
    legacy.mkdir(parents=True)
    (legacy / "foundation.sqlite3").write_text("ok", encoding="utf-8")
    monkeypatch.delenv(env_name("DATA_DIR"), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert resolve_state_root() == current
    assert not legacy.exists()
    assert (current / "foundation.sqlite3").read_text(encoding="utf-8") == "ok"

