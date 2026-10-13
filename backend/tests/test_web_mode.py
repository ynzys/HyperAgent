from __future__ import annotations

import pytest

from app.web_mode import (
    WebConfigurationError,
    WebModeConfig,
    create_web_project_directory,
    normalize_web_project_name,
    web_mode_enabled,
)


def test_web_mode_config_requires_explicit_isolated_roots(tmp_path):
    data_dir = tmp_path / "web-data"
    project_root = tmp_path / "web-projects"

    config = WebModeConfig.from_env({
        "HYDROAGENT_WEB_DATA_DIR": str(data_dir),
        "HYDROAGENT_WEB_PROJECT_ROOT": str(project_root),
    })

    assert config.data_dir == data_dir.resolve()
    assert config.project_root == project_root.resolve()
    assert config.port == 8766
    assert config.static_dir is None
    config.prepare_directories()
    assert data_dir.is_dir()
    assert project_root.is_dir()


def test_web_mode_config_accepts_built_static_directory(tmp_path):
    config = WebModeConfig.from_env({
        "HYDROAGENT_WEB_DATA_DIR": str(tmp_path / "data"),
        "HYDROAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYDROAGENT_WEB_STATIC_DIR": str(tmp_path / "dist"),
    })

    assert config.static_dir == (tmp_path / "dist").resolve()


@pytest.mark.parametrize("project_suffix", ["web-data", "web-data/projects", ".."])
def test_web_mode_config_rejects_overlapping_roots(tmp_path, project_suffix):
    data_dir = tmp_path / "web-data"
    project_root = (tmp_path / project_suffix).resolve()
    with pytest.raises(WebConfigurationError, match="separate, non-overlapping"):
        WebModeConfig.from_env({
            "HYDROAGENT_WEB_DATA_DIR": str(data_dir),
            "HYDROAGENT_WEB_PROJECT_ROOT": str(project_root),
        })


def test_web_mode_config_validates_listener_port(tmp_path):
    values = {
        "HYDROAGENT_WEB_DATA_DIR": str(tmp_path / "data"),
        "HYDROAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYDROAGENT_WEB_PORT": "70000",
    }
    with pytest.raises(WebConfigurationError, match="between 1 and 65535"):
        WebModeConfig.from_env(values)


def test_web_mode_requires_explicit_mode_selection():
    assert web_mode_enabled({}) is False
    assert web_mode_enabled({"HYDROAGENT_MODE": "desktop"}) is False
    assert web_mode_enabled({"HYDROAGENT_MODE": "WEB"}) is True


@pytest.mark.parametrize("name", ["", "   ", ".", "..", "a/b", r"a\\b", "line\nfeed"])
def test_web_project_name_rejects_path_or_empty_values(name):
    with pytest.raises(WebConfigurationError):
        normalize_web_project_name(name)


def test_web_project_directory_uses_opaque_child_name(tmp_path):
    config = WebModeConfig(
        data_dir=tmp_path / "data",
        project_root=tmp_path / "projects",
    )
    path, display_name = create_web_project_directory(config, "  Research Demo  ")
    assert display_name == "Research Demo"
    assert path.parent == config.project_root.resolve()
    assert path.is_dir()
    assert path.name.startswith("Research Demo-")
