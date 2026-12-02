from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.web_mode import (
    WebConfigurationError,
    WebModeConfig,
    create_web_project_directory,
    normalize_web_project_name,
    web_mode_enabled,
)
from app.web_process import WebProcessLock, WebProcessLockError


def test_web_mode_config_requires_explicit_isolated_roots(tmp_path):
    data_dir = tmp_path / "web-data"
    project_root = tmp_path / "web-projects"

    config = WebModeConfig.from_env({
        "HYPERAGENT_WEB_DATA_DIR": str(data_dir),
        "HYPERAGENT_WEB_PROJECT_ROOT": str(project_root),
    })

    assert config.data_dir == data_dir.resolve()
    assert config.project_root == project_root.resolve()
    assert config.port == 8866
    assert config.static_dir is None
    config.prepare_directories()
    assert data_dir.is_dir()
    assert project_root.is_dir()


def test_web_mode_config_accepts_built_static_directory(tmp_path):
    config = WebModeConfig.from_env({
        "HYPERAGENT_WEB_DATA_DIR": str(tmp_path / "data"),
        "HYPERAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYPERAGENT_WEB_STATIC_DIR": str(tmp_path / "dist"),
    })

    assert config.static_dir == (tmp_path / "dist").resolve()


@pytest.mark.parametrize("project_suffix", ["web-data", "web-data/projects", ".."])
def test_web_mode_config_rejects_overlapping_roots(tmp_path, project_suffix):
    data_dir = tmp_path / "web-data"
    project_root = (tmp_path / project_suffix).resolve()
    with pytest.raises(WebConfigurationError, match="separate, non-overlapping"):
        WebModeConfig.from_env({
            "HYPERAGENT_WEB_DATA_DIR": str(data_dir),
            "HYPERAGENT_WEB_PROJECT_ROOT": str(project_root),
        })


def test_web_mode_config_validates_listener_port(tmp_path):
    values = {
        "HYPERAGENT_WEB_DATA_DIR": str(tmp_path / "data"),
        "HYPERAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYPERAGENT_WEB_PORT": "70000",
    }
    with pytest.raises(WebConfigurationError, match="between 1 and 65535"):
        WebModeConfig.from_env(values)


def test_web_mode_requires_explicit_mode_selection():
    assert web_mode_enabled({}) is False
    assert web_mode_enabled({"HYPERAGENT_MODE": "desktop"}) is False
    assert web_mode_enabled({"HYPERAGENT_MODE": "WEB"}) is True


def test_web_and_desktop_startup_use_separate_runtime_data_roots(tmp_path):
    desktop_root = tmp_path / "desktop-data"
    web_root = tmp_path / "web-data"
    project_root = tmp_path / "web-projects"
    backend_root = Path(__file__).resolve().parents[1]
    startup_check = (
        "import os; from pathlib import Path; from app import main; "
        "assert main.WEB_MODE is (os.environ['HYPERAGENT_EXPECT_WEB'] == '1'); "
        "assert main.STATE_ROOT.resolve() == Path(os.environ['HYPERAGENT_EXPECT_STATE_ROOT']).resolve(); "
        "assert main.store.path.resolve() == (Path(os.environ['HYPERAGENT_EXPECT_STATE_ROOT']) / 'foundation.sqlite3').resolve()"
    )

    def start_runtime(*, web: bool, expected_root: Path) -> None:
        child_env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("HYPERAGENT_", "HYPERAGENT_"))
        }
        child_env.update({
            "HYPERAGENT_MODE": "web" if web else "desktop",
            "HYPERAGENT_DATA_DIR": str(desktop_root),
            "HYPERAGENT_EXPECT_WEB": "1" if web else "0",
            "HYPERAGENT_EXPECT_STATE_ROOT": str(expected_root),
            "PYTHONIOENCODING": "utf-8",
        })
        if web:
            child_env.update({
                "HYPERAGENT_WEB_DATA_DIR": str(web_root),
                "HYPERAGENT_WEB_PROJECT_ROOT": str(project_root),
                "HYPERAGENT_WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8866",
                "HYPERAGENT_ENVIRONMENT": "development",
            })
        startup = subprocess.run(
            [sys.executable, "-c", startup_check],
            cwd=backend_root,
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        assert startup.returncode == 0, startup.stderr

    start_runtime(web=False, expected_root=desktop_root)
    desktop_database = desktop_root / "foundation.sqlite3"
    assert desktop_database.is_file()
    desktop_digest = hashlib.sha256(desktop_database.read_bytes()).digest()

    start_runtime(web=True, expected_root=web_root)

    assert (web_root / "foundation.sqlite3").is_file()
    assert hashlib.sha256(desktop_database.read_bytes()).digest() == desktop_digest
    assert not (project_root / "foundation.sqlite3").exists()


def test_web_production_accepts_explicit_https_csrf_origin_for_cors(tmp_path):
    backend_root = Path(__file__).resolve().parents[1]
    app_origin = "https://mobile.hyperagent.example"
    child_env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("HYPERAGENT_", "HYPERAGENT_"))
    }
    child_env.update({
        "HYPERAGENT_MODE": "web",
        "HYPERAGENT_ENVIRONMENT": "installed",
        "HYPERAGENT_WEB_DATA_DIR": str(tmp_path / "data"),
        "HYPERAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYPERAGENT_WEB_PUBLIC_ORIGIN": "https://api.hyperagent.example",
        "HYPERAGENT_WEB_CSRF_ORIGINS": app_origin,
        "HYPERAGENT_WEB_SMTP_HOST": "mail.example",
        "HYPERAGENT_WEB_SMTP_FROM": "noreply@hyperagent.example",
        "PYTHONIOENCODING": "utf-8",
    })
    startup = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app import main; "
            "assert main.WEB_MODE; "
            "assert 'https://mobile.hyperagent.example' in main.ALLOWED_ORIGINS; "
            "assert 'capacitor://localhost' in main.ALLOWED_ORIGINS; "
            "assert 'https://mobile.hyperagent.example' in main.app.state.web_csrf_origins",
        ],
        cwd=backend_root,
        env=child_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )

    assert startup.returncode == 0, startup.stderr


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


def test_web_process_lock_blocks_a_second_process(tmp_path):
    lock_path = tmp_path / "web-data"
    backend_root = Path(__file__).resolve().parents[1]
    child_code = (
        "import sys, time; from pathlib import Path; "
        "from app.web_process import WebProcessLock; "
        "lock=WebProcessLock(Path(sys.argv[1])); lock.acquire(); "
        "print('locked', flush=True); time.sleep(30)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(lock_path)],
        cwd=backend_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "locked"
        with pytest.raises(WebProcessLockError):
            WebProcessLock(lock_path).acquire()
    finally:
        child.terminate()
        child.wait(timeout=10)
