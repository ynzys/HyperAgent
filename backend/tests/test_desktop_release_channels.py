from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "validate-desktop-release-version.py"
SPEC = importlib.util.spec_from_file_location("validate_desktop_release_version", SCRIPT)
assert SPEC and SPEC.loader
version_policy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(version_policy)
PRUNER_SPEC = importlib.util.spec_from_file_location("prune_oss_releases", ROOT / "scripts" / "prune-oss-releases.py")
assert PRUNER_SPEC and PRUNER_SPEC.loader
pruner = importlib.util.module_from_spec(PRUNER_SPEC)
PRUNER_SPEC.loader.exec_module(pruner)


def test_leading_platform_increments_and_lagging_platform_catches_up() -> None:
    versions = {
        "windows-x86_64": "0.2.97",
        "darwin-aarch64": "0.2.96",
        "darwin-x86_64": "0.2.95",
    }

    assert version_policy.expected_release_version(versions, "windows-x86_64") == "0.2.98"
    assert version_policy.expected_release_version(versions, "darwin-aarch64") == "0.2.97"
    assert version_policy.expected_release_version(versions, "darwin-x86_64") == "0.2.97"
    assert version_policy.release_version_is_allowed("0.2.98", "0.2.98")
    assert version_policy.release_version_is_allowed("0.2.99", "0.2.98")
    assert not version_policy.release_version_is_allowed("0.2.97", "0.2.98")


def test_platforms_at_the_same_latest_version_increment_patch() -> None:
    versions = {
        "windows-x86_64": "0.2.98",
        "darwin-aarch64": "0.2.98",
        "darwin-x86_64": "0.2.98",
    }

    assert version_policy.expected_release_version(versions, "darwin-x86_64") == "0.2.99"


def test_legacy_manifest_urls_seed_each_platform_version_independently(tmp_path: Path, monkeypatch) -> None:
    legacy = {
        "version": "0.2.97",
        "platforms": {
            "windows-x86_64": {"url": "https://example.test/releases/v0.2.97/Windows.exe"},
            "darwin-aarch64": {"url": "https://example.test/releases/v0.2.96/HyperAgent_aarch64.app.tar.gz"},
            "darwin-x86_64": {"url": "https://example.test/releases/v0.2.95/HyperAgent_x86_64.app.tar.gz"},
        },
    }
    response = tmp_path / "legacy.json"
    response.write_text(json.dumps(legacy), encoding="utf-8")

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return response.read_bytes()

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", lambda *_args, **_kwargs: FakeResponse())

    assert version_policy.load_channel_version("https://example.test/latest.json", "windows-x86_64", "0.2.97") == "0.2.97"
    assert version_policy.load_channel_version("https://example.test/latest.json", "darwin-aarch64", "0.2.97") == "0.2.96"
    assert version_policy.load_channel_version("https://example.test/latest.json", "darwin-x86_64", "0.2.97") == "0.2.95"


def test_manifest_without_a_target_platform_does_not_use_global_version(monkeypatch) -> None:
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            return json.dumps({"version": "0.2.98", "platforms": {"windows-x86_64": {"url": "https://example.test/releases/v0.2.98/Windows.exe"}}}).encode()

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", lambda *_args, **_kwargs: FakeResponse())

    assert version_policy.load_channel_version("https://example.test/latest.json", "darwin-x86_64") is None


def test_release_validation_uses_target_artifact_version_from_channel_manifests(monkeypatch, capsys) -> None:
    endpoint = "https://example.test/hyperagent/latest.json"
    documents = {
        endpoint: {
            "version": "0.2.98",
            "platforms": {"windows-x86_64": {"url": "https://example.test/releases/v0.2.98/Windows.exe"}},
        },
        "https://example.test/hyperagent/latest-windows-x86_64.json": {
            "version": "0.2.98",
            "platforms": {"windows-x86_64": {"url": "https://example.test/releases/v0.2.98/Windows.exe"}},
        },
        "https://example.test/hyperagent/latest-darwin-aarch64.json": {
            "version": "0.2.98",
            "platforms": {"darwin-aarch64": {"url": "https://example.test/releases/v0.2.84/HyperAgent_aarch64.app.tar.gz"}},
        },
        "https://example.test/hyperagent/latest-darwin-x86_64.json": {
            "version": "0.2.98",
            "platforms": {"darwin-x86_64": {"url": "https://example.test/releases/v0.2.84/HyperAgent_x86_64.app.tar.gz"}},
        },
    }

    class FakeResponse:
        def __init__(self, document: dict[str, object]) -> None:
            self.document = document

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            return json.dumps(self.document).encode()

    monkeypatch.setattr(
        version_policy.urllib.request,
        "urlopen",
        lambda url, **_kwargs: FakeResponse(documents[url]),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["validate-desktop-release-version.py", "--channel", "darwin-x86_64", "--tag", "macos-x86_64-v0.2.98", "--endpoint", endpoint],
    )

    assert version_policy.main() == 0
    assert "darwin-x86_64': '0.2.84'" in capsys.readouterr().out


def test_release_validation_falls_back_to_legacy_version_when_channel_manifest_is_missing(monkeypatch, capsys) -> None:
    endpoint = "https://example.test/hyperagent/latest.json"
    legacy = {
        "version": "0.2.98",
        "platforms": {"windows-x86_64": {"url": "https://example.test/releases/v0.2.98/Windows.exe"}},
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            return json.dumps(legacy).encode()

    def open_manifest(url: str, **_kwargs):
        if url == endpoint:
            return FakeResponse()
        raise version_policy.urllib.error.HTTPError(url, 404, "missing", {}, None)

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", open_manifest)
    monkeypatch.setattr(
        sys,
        "argv",
        ["validate-desktop-release-version.py", "--channel", "darwin-x86_64", "--tag", "macos-x86_64-v0.2.99", "--endpoint", endpoint],
    )

    assert version_policy.main() == 0
    assert "darwin-x86_64': '0.2.98'" in capsys.readouterr().out


def test_first_hyperagent_release_uses_source_version_when_channel_is_empty(monkeypatch, capsys) -> None:
    endpoint = "https://example.test/hyperagent/latest.json"

    def missing_manifest(url: str, **_kwargs):
        raise version_policy.urllib.error.HTTPError(url, 404, "missing", {}, None)

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", missing_manifest)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate-desktop-release-version.py",
            "--channel",
            "darwin-x86_64",
            "--tag",
            "macos-x86_64-v0.2.104",
            "--endpoint",
            endpoint,
            "--initial-version",
            "0.2.103",
        ],
    )

    assert version_policy.main() == 0
    assert "latest channel versions" in capsys.readouterr().out


def test_release_validation_accepts_source_version_when_every_request_fails(monkeypatch, capsys) -> None:
    endpoint = "https://example.test/hyperagent/latest.json"

    def unreachable(url: str, **_kwargs):
        raise version_policy.urllib.error.URLError("connection reset")

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", unreachable)
    monkeypatch.setattr(version_policy, "FETCH_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate-desktop-release-version.py",
            "--channel",
            "windows-x86_64",
            "--tag",
            "v0.2.118",
            "--endpoint",
            endpoint,
            "--initial-version",
            "0.2.118",
        ],
    )

    assert version_policy.main() == 0
    assert "is unreachable" in capsys.readouterr().out


def test_release_validation_rejects_older_tag_when_every_request_fails(monkeypatch) -> None:
    endpoint = "https://example.test/hyperagent/latest.json"

    def unreachable(url: str, **_kwargs):
        raise version_policy.urllib.error.URLError("connection reset")

    monkeypatch.setattr(version_policy.urllib.request, "urlopen", unreachable)
    monkeypatch.setattr(version_policy, "FETCH_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate-desktop-release-version.py",
            "--channel",
            "windows-x86_64",
            "--tag",
            "v0.2.117",
            "--endpoint",
            endpoint,
            "--initial-version",
            "0.2.118",
        ],
    )

    with pytest.raises(SystemExit) as exit_info:
        version_policy.main()
    assert "Could not reach the updater endpoint" in str(exit_info.value)


def test_oss_pruning_preserves_each_platforms_current_artifact_directory() -> None:
    directories = ["v0.2.80", "v0.2.81", "v0.2.82", "v0.2.83"]

    removable = pruner.release_dirs_to_prune(
        directories,
        keep=2,
        protected_versions={(0, 2, 80)},
    )

    assert removable == ["v0.2.81"]


def test_equal_version_channel_manifests_merge(tmp_path: Path) -> None:
    merge_script = ROOT / "scripts" / "merge-update-manifests.py"
    manifests = []
    for channel, platform in (
        ("windows-x86_64", "windows-x86_64"),
        ("darwin-aarch64", "darwin-aarch64"),
        ("darwin-x86_64", "darwin-x86_64"),
    ):
        path = tmp_path / f"{channel}.json"
        path.write_text(
            json.dumps(
                {
                    "version": "0.2.99",
                    "notes": "release notes",
                    "pub_date": "2026-11-29T00:00:00Z",
                    "platforms": {platform: {"url": f"https://example.test/{platform}", "signature": "sig"}},
                }
            ),
            encoding="utf-8",
        )
        manifests.append(path)

    output = tmp_path / "merged-desktop-manifest.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(merge_script),
            *[argument for path in manifests for argument in ("--manifest", str(path))],
            "--out",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    merged = json.loads(output.read_text(encoding="utf-8"))
    assert merged["version"] == "0.2.99"
    assert set(merged["platforms"]) == {"windows-x86_64", "darwin-aarch64", "darwin-x86_64"}


def test_legacy_manifest_only_includes_platforms_at_the_highest_version(tmp_path: Path) -> None:
    manifests = []
    for platform, version in (("windows-x86_64", "0.2.98"), ("darwin-x86_64", "0.2.97")):
        path = tmp_path / f"{platform}.json"
        path.write_text(
            json.dumps(
                {
                    "version": version,
                    "notes": "release notes",
                    "pub_date": "2026-11-29T00:00:00Z",
                    "platforms": {platform: {"url": f"https://example.test/{platform}", "signature": "sig"}},
                }
            ),
            encoding="utf-8",
        )
        manifests.append(path)

    output = tmp_path / "latest.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "merge-update-manifests.py"),
            *[argument for path in manifests for argument in ("--manifest", str(path))],
            "--out",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    merged = json.loads(output.read_text(encoding="utf-8"))
    assert merged["version"] == "0.2.98"
    assert set(merged["platforms"]) == {"windows-x86_64"}


def test_updater_manifest_can_be_limited_to_one_target(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    artifact = dist / "HyperAgent_0.2.99_x64-setup.exe"
    artifact.write_bytes(b"windows installer")
    artifact.with_name(f"{artifact.name}.sig").write_text("signature", encoding="utf-8")
    output = tmp_path / "latest-windows.json"
    generator = ROOT / "scripts" / "make-update-manifest.py"

    completed = subprocess.run(
        [
            sys.executable,
            str(generator),
            "--version",
            "0.2.99",
            "--tag",
            "v0.2.99",
            "--channel",
            "windows-x86_64",
            "--base-url",
            "https://example.test/hyperagent/releases",
            "--dist",
            str(dist),
            "--out",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    manifest = json.loads(output.read_text(encoding="utf-8"))
    assert set(manifest["platforms"]) == {"windows-x86_64"}


@pytest.mark.parametrize(("channel", "version", "filename", "expected"), [
    ("windows-x86_64", "0.2.127", "HyperAgent_0.2.127_x64-setup.exe", "- Windows 预览改进"),
    ("darwin-aarch64", "0.2.126", "HyperAgent_aarch64.app.tar.gz", "- macOS 修复\n- 更快启动"),
    ("darwin-x86_64", "0.2.126", "HyperAgent_x86_64.app.tar.gz", "- macOS 修复\n- 更快启动"),
])
def test_desktop_summary_matches_exact_tag_and_release_body(tmp_path, channel, version, filename, expected):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "## [0.2.129]\n"
        "### 桌面更新概要 v0.2.127\n\n- Windows 预览改进\n"
        "### 桌面更新概要 macos-aarch64-v0.2.126 macos-x86_64-v0.2.126\n"
        "- macOS 修复\n- 更快启动\n"
        "### 其他平台\n- 不能混入\n## [Web 0.2.126]\n- Web 修复\n",
        encoding="utf-8",
    )
    (tmp_path / filename).touch()
    (tmp_path / (filename + ".sig")).write_text("signature", encoding="utf-8")
    manifest = tmp_path / "latest.json"
    release = tmp_path / "release.md"
    command = [
        sys.executable, str(ROOT / "scripts" / "make-update-manifest.py"),
        "--version", version, "--channel", channel, "--changelog", str(changelog),
    ]
    subprocess.run([*command, "--check-notes"], check=True)
    subprocess.run([
        *command, "--tag", "v" + version, "--repo", "example/project", "--dist", str(tmp_path),
        "--out", str(manifest), "--notes-out", str(release),
    ], check=True)
    assert json.loads(manifest.read_text(encoding="utf-8"))["notes"] == expected
    assert release.read_text(encoding="utf-8") == expected + "\n"


@pytest.mark.parametrize("content", [
    "## [Unreleased]\n### 桌面更新概要 v0.2.12\n- In progress",
    "## [0.2.12]\n- Generic notes\n### 桌面更新概要 v0.2.120 macos-aarch64-v0.2.12\n- Other",
    "## [0.2.12]\n### 桌面更新概要 v0.2.12\n-   \n### Other\n- Other",
    "## [0.2.12]\n### 桌面更新概要 v0.2.12\n- One\n### 桌面更新概要 v0.2.12\n- Two",
    "## [0.2.12]\n### 桌面更新概要 v0.2.12 v0.2.12\n- Repeated tag",
])
def test_official_desktop_summary_rejects_missing_empty_or_ambiguous_notes(tmp_path, content):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(content, encoding="utf-8")
    command = [
        sys.executable, str(ROOT / "scripts" / "make-update-manifest.py"),
        "--channel", "windows-x86_64", "--version", "0.2.12", "--changelog", str(changelog),
    ]
    for suffix in (["--check-notes"], ["--notes-out", str(tmp_path / "body.md")]):
        result = subprocess.run([*command, *suffix], capture_output=True)
        assert result.returncode != 0
        assert b"v0.2.12" in result.stderr
    assert not (tmp_path / "body.md").exists()


def test_download_page_combines_platform_manifests_at_the_same_version(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    manifests = []
    for platform in ("windows-x86_64", "darwin-aarch64", "darwin-x86_64"):
        path = tmp_path / f"{platform}.json"
        path.write_text(
            json.dumps(
                {
                    "version": "0.2.99",
                    "notes": "",
                    "pub_date": "2026-11-29T00:00:00Z",
                    "platforms": {
                        platform: {
                            "url": f"https://example.test/releases/v0.2.99/{platform}.tar.gz",
                            "signature": "signature",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        manifests.extend(("--manifest", str(path)))
    (dist / "HyperAgent_0.2.99_aarch64.dmg").write_bytes(b"arm installer")
    (dist / "HyperAgent_0.2.99_x86_64.dmg").write_bytes(b"intel installer")
    output = tmp_path / "download.html"

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "make-download-page.py"),
            *manifests,
            "--dist",
            str(dist),
            "--base-url",
            "https://example.test/hyperagent/releases",
            "--out",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    page = output.read_text(encoding="utf-8")
    assert page.count("Version 0.2.99") == 1
    assert "Windows x64" in page
    assert "macOS (Apple Silicon)" in page
    assert "macOS (Intel)" in page
