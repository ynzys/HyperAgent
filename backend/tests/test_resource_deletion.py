from __future__ import annotations

import os
import stat

from app.resource_deletion import remove_readonly


def test_remove_readonly_restores_write_permission_and_retries(tmp_path, monkeypatch):
    target = tmp_path / "readonly.txt"
    target.write_text("content", encoding="utf-8")
    target.chmod(stat.S_IRUSR)
    chmod_calls: list[tuple[str, int]] = []
    remove_calls: list[str] = []

    original_chmod = os.chmod

    def record_chmod(path, mode):
        chmod_calls.append((str(path), mode))
        original_chmod(path, mode)

    monkeypatch.setattr("app.resource_deletion.os.chmod", record_chmod)
    remove_readonly(lambda path: remove_calls.append(path), str(target), (None, PermissionError(), None))

    assert chmod_calls[0][0] == str(target)
    assert chmod_calls[0][1] & stat.S_IWUSR
    assert remove_calls == [str(target)]
