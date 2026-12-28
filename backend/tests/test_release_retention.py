from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("retention", ROOT / "scripts" / "prune-releases.py")
assert SPEC and SPEC.loader
retention = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(retention)


def release(tag, identifier, *assets, **flags):
    return {
        "id": identifier, "tag_name": tag, "draft": False, "prerelease": False,
        "assets": [{"name": name, "state": "uploaded", "size": 100} for name in assets],
        **flags,
    }


@pytest.mark.parametrize("channel,prefix", retention.PREFIXES.items())
def test_only_same_channel_official_releases_count_toward_five(channel, prefix):
    tag = prefix + "0.10.0"
    files = retention.required_assets(channel, "0.10.0") | {"latest.json"}
    history = [release(prefix + f"0.{i}.0", i) for i in (8, 9, 4, 5, 7, 6)]
    history += [
        release(tag, 10, *files), release(prefix + "1.0.1", 11, draft=True),
        release(prefix + "1.0.2", 12, prerelease=True), release(prefix + "0.1.0", 1, immutable=True),
        release(prefix + "0.1.1", 2, draft=True), release(prefix + "0.1.2", 3, prerelease=True),
        release(prefix + "0.1.1-rc.1", 13), release(prefix + "00.1.0", 14),
        release("manual-42", 15), release("old-" + prefix + "0.1.0", 16),
    ]
    history.extend(release(other + "0.1.0", 20) for other in retention.PREFIXES.values() if other != prefix)
    candidates = retention.github_candidates(history, channel, tag)
    assert [r["id"] for r in candidates] == [5, 4]


@pytest.mark.parametrize("flags", [{"draft": True}, {"prerelease": True}, {}, {"assets": [
    {"name": "HyperAgent-iOS-1.2.3.ipa", "size": 0, "state": "uploaded"},
]}, {"assets": [{"name": "HyperAgent-iOS-1.2.3.ipa", "size": 1, "state": "starter"}]}])
def test_unverified_current_release_stops_cleanup(flags):
    with pytest.raises(ValueError):
        retention.github_candidates([release("ios-v1.2.3", 1, **flags)], "ios", "ios-v1.2.3")


def test_wrong_channel_and_superseded_tags_cannot_prune():
    current = release("ios-v1.2.3", 1, "HyperAgent-iOS-1.2.3.ipa")
    with pytest.raises(ValueError, match="Missing"):
        retention.github_candidates([current], "android", "ios-v1.2.3")
    with pytest.raises(ValueError, match="older"):
        retention.github_candidates([current, release("ios-v1.2.4", 2)], "ios", "ios-v1.2.3")


def fake_oss(monkeypatch, base, files, manifests):
    monkeypatch.setenv("OSS_BUCKET", "bucket")
    deleted = []

    def invoke(command, *args):
        if command == "ls":
            assert args == (base + "/releases/",)
            return "\n".join(f"date size Standard hash {base}/releases/{name}" for name in files)
        if command == "cp":
            assert args[0] == "-f" and args[1].startswith(base + "/latest")
            Path(args[2]).write_text(json.dumps(manifests[args[1].split("/")[-1]]), encoding="utf-8")
            return ""
        assert command == "rm" and args[:2] == ("-r", "-f")
        deleted.append(args[2])
        return ""

    monkeypatch.setattr(retention, "oss", invoke)
    return deleted


def test_desktop_protects_legacy_and_all_platform_manifests_and_urls(monkeypatch):
    base = "oss://bucket/hyperagent"
    versions = [f"v0.2.{i}/file" for i in range(1, 10)]
    versions.extend(f"v0.2.10/{name}" for name in retention.required_assets("darwin-aarch64", "0.2.10"))
    manifests = {}
    for name, version, url_version in [
        ("latest.json", 1, 2), ("latest-windows-x86_64.json", 3, 3),
        ("latest-darwin-aarch64.json", 10, 10), ("latest-darwin-x86_64.json", 4, 4),
    ]:
        manifests[name] = {
            "version": f"0.2.{version}",
            "platforms": {"target": {"url": f"https://cdn.test/hyperagent/releases/v0.2.{url_version}/package"}},
        }
    fake_oss(monkeypatch, base, versions, manifests)
    assert retention.oss_candidates("darwin-aarch64", "macos-aarch64-v0.2.10") == [
        f"{base}/releases/v0.2.{i}/" for i in (7, 6, 5)
    ]


@pytest.mark.parametrize("channel,subdir", [("website", "website"), ("android", "app/android"), ("web", "web")])
def test_oss_exact_prefix_semver_deduplication_and_live_references(monkeypatch, channel, subdir):
    prefix = channel + "-v"
    base = f"oss://bucket/hyperagent/{subdir}"
    tag = prefix + "0.10.0"
    live = prefix + "0.1.0"
    files = [f"{tag}/{name}" for name in retention.required_assets(channel, "0.10.0")]
    files += [f"{prefix}0.{i}.0/{name}" for name in ["a", "b"] for i in range(1, 5)]
    files += ["manual-42/test", "other/web-v0.0.1/file", "v0.0.1/file", f"{prefix}0.0.0-rc/foo"]
    url = f"releases/{live}/current"
    manifest = {
        "website": {"tag": tag, "url": url, "artifact": "current"},
        "android": {"tag": tag, "artifact": {"url": url}},
        "web": {"tag": tag, "artifacts": [{"url": url}]},
    }[channel]
    deleted = fake_oss(monkeypatch, base, files, {"latest.json": manifest})
    assert retention.oss_candidates(channel, tag) == [f"{base}/releases/{prefix}0.2.0/"]
    assert not deleted


def github_fixture(monkeypatch, channel, tag, assets, *mode):
    history = [release(f"{channel}-v1.0.{i}", i) for i in range(1, 6)]
    pages = [[release(tag, 6, *assets), *history[:2]], history[2:]]
    calls = []

    def read(cmd, **kwargs):
        assert "--paginate" in cmd and "--slurp" in cmd
        return json.dumps(pages)

    monkeypatch.setattr(sys, "argv", ["prune-releases.py", "--channel", channel, "--tag", tag, *mode])
    monkeypatch.setenv("GITHUB_REPOSITORY", "test-owner/test-repository")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/" + tag)
    monkeypatch.setattr(retention.subprocess, "check_output", read)
    monkeypatch.setattr(retention.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd))
    return calls


@pytest.mark.parametrize("mode", [[], ["--github-only"], ["--apply"]])
def test_ios_paginated_git_release_deletion_never_touches_tags_or_oss(monkeypatch, mode):
    calls = github_fixture(monkeypatch, "ios", "ios-v1.0.6", ["HyperAgent-iOS-1.0.6.ipa"], *mode)
    retention.main()
    expected = [["gh", "api", "--method", "DELETE", "repos/test-owner/test-repository/releases/1"]]
    assert calls == (expected if mode == ["--apply"] else [])


@pytest.mark.parametrize("event,ref", [("workflow_dispatch", "refs/tags/ios-v1.0.6"),
                                      ("push", "refs/heads/main"), ("push", "refs/tags/ios-v1.0.5")])
def test_only_matching_tag_push_can_apply(monkeypatch, event, ref):
    calls = github_fixture(monkeypatch, "ios", "ios-v1.0.6", ["HyperAgent-iOS-1.0.6.ipa"], "--apply")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_REF", ref)
    with pytest.raises(SystemExit):
        retention.main()
    assert not calls


def test_apply_cannot_fall_back_to_default_repository(monkeypatch):
    calls = github_fixture(monkeypatch, "ios", "ios-v1.0.6", ["HyperAgent-iOS-1.0.6.ipa"], "--apply")
    monkeypatch.delenv("GITHUB_REPOSITORY")
    with pytest.raises(SystemExit):
        retention.main()
    assert not calls


@pytest.mark.parametrize("failure", ["incomplete", "broken_manifest", "missing_reference", None])
def test_all_checks_finish_before_first_delete(monkeypatch, failure):
    name = "HyperAgent-website-1.0.6.zip"
    tag = "website-v1.0.6"
    calls = github_fixture(monkeypatch, "website", tag, [name, "latest.json"], "--apply")
    base = "oss://bucket/hyperagent/website"
    files = [f"website-v1.0.{i}/file" for i in range(1, 6)]
    if failure != "incomplete":
        files.append(f"{tag}/{name}")
    url = {"broken_manifest": "invalid", "missing_reference": "releases/website-v0.0.1/file"}.get(
        failure, f"releases/{tag}/{name}",
    )
    deleted = fake_oss(monkeypatch, base, files, {"latest.json": {"tag": tag, "artifact": name, "url": url}})
    if failure:
        with pytest.raises(ValueError):
            retention.main()
        assert not calls and not deleted
    else:
        retention.main()
        assert len(calls) == 1 and calls[0][-1].endswith("/releases/1")
        assert deleted == [f"{base}/releases/website-v1.0.{i}/" for i in (3, 2, 1)]


def test_workflows_prune_only_after_publish_and_keep_temporary_builds_for_seven_days():
    workflows = ROOT / ".github/workflows"
    jobs = {
        "desktop-platform-release.yml": ("publish", '"${{ inputs.channel }}"'),
        "website-release.yml": ("release", "website"),
        "web-release.yml": ("publish", "web"),
        "android-app-release.yml": ("publish", "android"),
        "ios-testflight.yml": ("build-and-upload", "ios"),
    }
    for path in workflows.glob("*.yml"):
        source = path.read_text(encoding="utf-8")
        assert "--cleanup-tag" not in source
        workflow = yaml.safe_load(source)
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                if step.get("uses", "").startswith("actions/upload-artifact@"):
                    assert step["with"]["retention-days"] == 7
        if path.name not in jobs:
            assert "prune-releases.py" not in source
            continue
        job, channel = jobs[path.name]
        steps = workflow["jobs"][job]["steps"]
        assert any("action-gh-release@" in step.get("uses", "") for step in steps[:-1])
        assert steps[-1]["if"] == "github.event_name == 'push' && github.ref_type == 'tag'"
        assert f'prune-releases.py --channel {channel} --tag "$GITHUB_REF_NAME" --apply' in steps[-1]["run"]
