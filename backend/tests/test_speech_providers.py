from __future__ import annotations

import asyncio
import json

import pytest

from app import speech_providers
from app.speech_providers import QWEN_REALTIME_API_KEY_ENV, proxy_qwencloud_realtime, qwencloud_realtime_websocket_url
from app.store import SCHEMA_VERSION, Store


def test_qwencloud_realtime_url_uses_configured_region_and_model():
    assert qwencloud_realtime_websocket_url(
        base_url="https://maas.qianwenaiapi.com/v1", region="cn-beijing",
    ) == "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime"
    assert qwencloud_realtime_websocket_url(
        base_url="https://maas.qianwenaiapi.com", region="ap-southeast-1",
    ).startswith("wss://ap-southeast-1.maas.qianwenaiapi.com/")


def test_qwencloud_realtime_url_rejects_other_providers_and_regions():
    with pytest.raises(ValueError, match="QwenCloud endpoint"):
        qwencloud_realtime_websocket_url(base_url="https://api.example.com", region="cn-beijing")
    with pytest.raises(ValueError, match="region"):
        qwencloud_realtime_websocket_url(base_url="https://maas.qianwenaiapi.com", region="cn-shanghai")


@pytest.mark.asyncio
async def test_qwencloud_realtime_proxy_uses_bearer_auth_and_relays_events(monkeypatch):
    incoming_events = [
        json.dumps({"type": "session.update", "session": {"modalities": ["text"]}}),
        json.dumps({"type": "input_audio_buffer.append", "audio": "cGNi"}),
        json.dumps({"type": "session.finish"}),
    ]
    provider_events: asyncio.Queue[str] = asyncio.Queue()
    upstream_calls: dict[str, object] = {}

    class FakeWebSocket:
        accepted = False
        received_events: list[str] = []

        async def accept(self):
            self.accepted = True

        async def receive_text(self):
            if incoming_events:
                return incoming_events.pop(0)
            await asyncio.Future()

        async def send_text(self, event: str):
            self.received_events.append(event)

        async def send_bytes(self, _event: bytes):
            raise AssertionError("Unexpected binary provider event")

    class FakeUpstream:
        sent_events: list[str] = []

        async def send(self, event: str):
            self.sent_events.append(event)
            if json.loads(event)["type"] == "session.finish":
                await provider_events.put(json.dumps({
                    "type": "conversation.item.input_audio_transcription.completed",
                    "transcript": "你好",
                }))
                await provider_events.put(json.dumps({"type": "session.finished"}))

        def __aiter__(self):
            return self._events()

        async def _events(self):
            while True:
                event = await provider_events.get()
                yield event
                if json.loads(event)["type"] == "session.finished":
                    return

    upstream = FakeUpstream()

    class FakeUpstreamConnection:
        def __init__(self, url: str, **kwargs):
            upstream_calls.update(url=url, **kwargs)

        async def __aenter__(self):
            return upstream

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(speech_providers.websockets, "connect", FakeUpstreamConnection)
    client = FakeWebSocket()
    audio_byte_counts: list[int] = []

    await proxy_qwencloud_realtime(
        client,
        upstream_url="wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
        api_key="qwen-test-key",
        on_audio_bytes=lambda byte_count: _record_audio_bytes(audio_byte_counts, byte_count),
    )

    assert client.accepted is True
    assert upstream_calls["url"] == "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime"
    assert upstream_calls["additional_headers"] == {
        "Authorization": "Bearer qwen-test-key",
        "OpenAI-Beta": "realtime=v1",
    }
    assert upstream.sent_events == [
        json.dumps({"type": "session.update", "session": {"modalities": ["text"]}}),
        json.dumps({"type": "input_audio_buffer.append", "audio": "cGNi"}),
        json.dumps({"type": "session.finish"}),
    ]
    assert [json.loads(event)["type"] for event in client.received_events] == [
        "conversation.item.input_audio_transcription.completed",
        "session.finished",
    ]
    assert audio_byte_counts == [3]


async def _record_audio_bytes(recorded: list[int], byte_count: int) -> None:
    recorded.append(byte_count)


def test_realtime_speech_profile_is_independent_of_file_transcription_profiles(tmp_path):
    store = Store(tmp_path / "foundation.sqlite3")
    try:
        profile = store.save_realtime_speech_profile({
            "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
            "model": "qwen3-asr-flash-realtime", "region": "cn-beijing", "is_active": True,
        })
        assert profile["audio_profile_id"] == ""
        assert profile["secret_env"] == QWEN_REALTIME_API_KEY_ENV
        assert profile["model"] == "qwen3-asr-flash-realtime"
        assert profile["vad_silence_duration_ms"] == 800
        assert profile["audio_chunk_size_samples"] == 4096
        configured = store.save_realtime_speech_profile({
            "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
            "model": "qwen3-asr-flash-realtime", "region": "cn-beijing",
            "vad_silence_duration_ms": 1600, "audio_chunk_size_samples": 2048, "is_active": True,
        })
        assert configured["vad_silence_duration_ms"] == 1600
        assert configured["audio_chunk_size_samples"] == 2048
        preserved = store.save_realtime_speech_profile({
            "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
            "model": "qwen3-asr-flash-realtime", "region": "cn-beijing", "is_active": False,
        })
        assert preserved["is_active"] == 1
        assert preserved["vad_silence_duration_ms"] == 1600
        assert preserved["audio_chunk_size_samples"] == 2048
        with pytest.raises(ValueError, match="between 200 and 6000"):
            store.save_realtime_speech_profile({
                "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
                "model": "qwen3-asr-flash-realtime", "region": "cn-beijing",
                "vad_silence_duration_ms": 100, "is_active": True,
            })
        with pytest.raises(ValueError, match="audio chunk size"):
            store.save_realtime_speech_profile({
                "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
                "model": "qwen3-asr-flash-realtime", "region": "cn-beijing",
                "audio_chunk_size_samples": 3000, "is_active": True,
            })
        with pytest.raises(ValueError, match="QwenCloud"):
            store.save_realtime_speech_profile({
                "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
                "region": "cn-beijing", "model": "other-model", "is_active": False,
            })
    finally:
        store.conn.close()


def test_realtime_speech_vad_duration_defaults_for_existing_profile_migration(tmp_path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    store.save_realtime_speech_profile({
        "provider": "qianwen_cloud", "secret_env": QWEN_REALTIME_API_KEY_ENV,
        "model": "qwen3-asr-flash-realtime", "region": "cn-beijing", "is_active": True,
    })
    store.conn.execute("ALTER TABLE realtime_speech_profiles DROP COLUMN vad_silence_duration_ms")
    store.conn.execute("ALTER TABLE realtime_speech_profiles DROP COLUMN audio_chunk_size_samples")
    store.conn.execute("PRAGMA user_version = 31")
    store.conn.commit()
    store.conn.close()

    migrated = Store(database)
    try:
        assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        profile = migrated.realtime_speech_profile()
        assert profile is not None
        assert profile["vad_silence_duration_ms"] == 800
        assert profile["audio_chunk_size_samples"] == 4096
    finally:
        migrated.conn.close()
