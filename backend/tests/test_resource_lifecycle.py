import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time
import os
import subprocess
import sys
import gc
from types import SimpleNamespace

import pytest

from app.attachments.service import AttachmentService
from app.models import RunStatus, RuntimeEvent, ProjectPermissionPreset, permission_policy_for_preset
from app.resource_limits import BoundedCache, KeyedLockPool
from app.runtime import DeepAgentsAdapter, EffectiveThreadContext
from app.service import RuntimeService
from app.store import Store


def test_cancelled_background_database_call_joins_native_thread():
    from app.resource_limits import join_thread

    async def scenario():
        entered, release = threading.Event(), threading.Event()
        def operation():
            entered.set()
            release.wait(3)
        task = asyncio.create_task(join_thread(operation))
        await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        await asyncio.sleep(0.01)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(scenario())


def test_partial_lifespan_startup_cleans_already_started_resources(tmp_path):
    environment = dict(os.environ, HYDROAGENT_MODE="web", HYDROAGENT_ENVIRONMENT="web-development",
        HYDROAGENT_DATA_DIR=str(tmp_path / "data"), HYDROAGENT_WEB_DATA_DIR=str(tmp_path / "data"),
        HYDROAGENT_WEB_PROJECT_ROOT=str(tmp_path / "projects"), HYDROAGENT_WEB_ORIGIN="http://127.0.0.1:7174")
    for key in tuple(environment):
        if key.startswith("HYDROAGENT_WEB_BOOTSTRAP_ADMIN_"):
            environment.pop(key)
    source = '''
import asyncio
from app import main
async def fail():
    raise RuntimeError("injected startup failure")
main._reload_feishu_channels = fail
async def scenario():
    try:
        async with main.lifespan(main.app):
            raise AssertionError("must not yield")
    except RuntimeError as error:
        assert str(error) == "injected startup failure"
    assert main.fake_im_transport._inbound_task is None
    assert not main.service._tasks
    assert not main.store._connections_by_thread
    await asyncio.sleep(0.1)
    assert not main.store._connections_by_thread
asyncio.run(scenario())
'''
    result = subprocess.run([sys.executable, "-c", source], cwd=Path(__file__).resolve().parents[1], env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_lock_pool_serializes_waiters_and_discards_completed_keys():
    pool = KeyedLockPool()
    state = {"active": 0, "maximum": 0}

    def work(_):
        with pool.hold("same"):
            state["active"] += 1
            state["maximum"] = max(state["maximum"], state["active"])
            time.sleep(0.001)
            state["active"] -= 1

    with ThreadPoolExecutor(max_workers=12) as executor:
        list(executor.map(work, range(100)))
    assert state["maximum"] == 1
    assert len(pool) == 0
    with pytest.raises(ValueError), pool.hold("failed"):
        raise ValueError("boom")
    assert len(pool) == 0


def test_idle_conversation_locks_release_but_active_locks_remain(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    service = RuntimeService(store)
    held = service.adapter._thread_lock("held")
    for index in range(1000):
        service.adapter._thread_lock(str(index))
        service._lifecycle_lock(str(index))
    gc.collect()
    assert list(service.adapter._thread_locks) == ["held"]
    assert service.adapter._thread_lock("held") is held
    assert not service._lifecycle_locks
    store.close()


def test_cache_bounds_bytes_entries_lru_and_expiry(monkeypatch):
    import app.resource_limits as limits
    now = [0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    cache = BoundedCache(max_entries=2, max_bytes=2048, ttl=5)
    cache["a"] = "a" * 100
    cache["b"] = "b" * 100
    assert cache["a"]
    cache["c"] = "c" * 100
    assert "b" not in cache
    assert list(cache.values()) == ["a" * 100, "c" * 100]
    cache["huge"] = "x" * 4096
    assert "huge" not in cache and cache.bytes <= 2048
    now[0] = 6
    cache.prune()
    assert len(cache) == 0 and cache.bytes == 0


def test_attachment_locks_do_not_accumulate(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    attachments = AttachmentService(store, tmp_path / "runtime")
    for index in range(1000):
        item = SimpleNamespace(id=str(index), sha256=str(index), media_type="image/png", original_name="image.png")
        attachments.ensure_text_extraction(item)
        attachments.ensure_audio_transcription(item)
    assert len(attachments._text_extraction_locks) == 0
    assert len(attachments._transcription_locks) == 0
    store.close()


def test_effective_context_cache_is_bounded_and_cleared(tmp_path):
    adapter = DeepAgentsAdapter(tmp_path)
    context = EffectiveThreadContext(messages=(), message_texts=(), summarized_message_count=0, event_fingerprint=None)
    for index in range(120):
        adapter._cache_appended_effective_context(str(index), "checkpoint", context, "x" * 32768, "y" * 32768)
    assert len(adapter._effective_context_cache) <= 64
    assert adapter._effective_context_cache.bytes <= 16 * 1024 * 1024
    adapter.close_mcp_connections()
    assert len(adapter._effective_context_cache) == 0


def test_shutdown_cancels_runs_without_advancing_queue(tmp_path):
    async def scenario():
        project_path = tmp_path / "project"
        project_path.mkdir()
        store = Store(tmp_path / "state.sqlite3")
        service = RuntimeService(store)
        conversation = store.create_conversation(store.open_project(str(project_path)).id)
        started = asyncio.Event()
        signals = []
        interrupted = []

        async def run(request):
            signals.append(request.cancel_event)
            started.set()
            yield RuntimeEvent(kind="assistant_delta", payload={"text": "partial"})
            await asyncio.Event().wait()

        service.adapter = SimpleNamespace(start=run, cancel_run=interrupted.append)
        _, first, _ = await service.start(conversation.id, "first")
        await started.wait()
        _, second, queued = await service.start(conversation.id, "second")
        assert queued
        await service.shutdown()
        assert not service._tasks and not service._cancel_events and not service._queue_tasks
        assert signals[0].is_set() and interrupted == [first.id]
        assert store.run(first.id).status == RunStatus.CANCELLED
        assert store.run(second.id).status == RunStatus.QUEUED
        with pytest.raises(RuntimeError, match="shutting down"):
            await service.start(conversation.id, "late")
        store.close()
        await asyncio.sleep(0.1)
        assert not store._connections_by_thread

    asyncio.run(scenario())


def test_shell_output_read_is_bounded(tmp_path, monkeypatch):
    from app import runtime
    from deepagents.backends import LocalShellBackend
    import io

    reads = []

    class Capture(io.BytesIO):
        def read(self, size=-1):
            reads.append(size)
            assert 0 < size <= 1025
            return super().read(size)

    monkeypatch.setattr(runtime.tempfile, "TemporaryFile", Capture)

    def popen(command, **kwargs):
        kwargs["stdout"].write(b"a" * 1000000)
        return SimpleNamespace(returncode=0, wait=lambda timeout: 0)

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS), root_dir=tmp_path)
    backend._max_output_bytes = 1024
    result = backend.execute("large output")
    assert reads == [1025] and result.truncated
    assert result.output.startswith("a" * 1024)


def test_shell_cancellation_terminates_process_tree(tmp_path, monkeypatch):
    from app import runtime
    from deepagents.backends import LocalShellBackend

    cancelled = threading.Event()
    cancelled.set()
    child = SimpleNamespace(returncode=None)
    terminated = []
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(runtime, "_terminate_process_tree", terminated.append)
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS), root_dir=tmp_path, cancel_event=cancelled)
    assert backend.execute("blocked child").exit_code == 130
    assert terminated == [child]


def test_supervised_publisher_never_spawns_detached_child(tmp_path, monkeypatch):
    from app.publishing import PublisherClient
    monkeypatch.setenv("HYDROAGENT_PUBLISH_SUPERVISED", "1")
    client = PublisherClient(tmp_path, 19761, tmp_path, "web-installed")
    monkeypatch.setattr(client, "status", lambda: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(RuntimeError, match="supervised by systemd"):
        client.ensure_running()


@pytest.mark.parametrize("existing", [False, True])
def test_supervised_publisher_migrates_legacy_process(tmp_path, monkeypatch, existing):
    from app import publisher_supervised
    operations = []
    def status():
        if not existing:
            raise OSError("not listening")
        operations.append("verified")
    monkeypatch.setattr(publisher_supervised, "publisher_root", lambda: tmp_path)
    monkeypatch.setattr(publisher_supervised, "PublisherClient", lambda *a: SimpleNamespace(status=status, stop_service=lambda: operations.append("stop")))
    monkeypatch.setattr(publisher_supervised, "run_server", lambda *a: operations.append("foreground"))
    publisher_supervised.main()
    assert operations == (["verified", "stop", "foreground"] if existing else ["foreground"])
    assert len((tmp_path / ".control-token").read_text()) >= 40


def test_supervised_publisher_does_not_stop_foreign_service(tmp_path, monkeypatch):
    from app import publisher_supervised
    operations = []
    def status():
        raise RuntimeError("incompatible publisher root")
    monkeypatch.setattr(publisher_supervised, "publisher_root", lambda: tmp_path)
    monkeypatch.setattr(publisher_supervised, "PublisherClient", lambda *a: SimpleNamespace(status=status, stop_service=lambda: operations.append("stop")))
    monkeypatch.setattr(publisher_supervised, "run_server", lambda *a: operations.append("foreground"))
    with pytest.raises(RuntimeError, match="incompatible"):
        publisher_supervised.main()
    assert operations == []
