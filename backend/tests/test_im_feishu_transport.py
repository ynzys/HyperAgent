from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from types import SimpleNamespace

import pytest

from harness_gateway.models import ChannelSubject, FileContent, ImageContent, InboundMessage, TextContent

from app.im.contracts import ImEndpoint
from app.im.feishu_transport import FeishuGatewayTransport
from app.im.delivery_errors import classify_feishu_failure


def test_feishu_endpoint_mapping_uses_chat_id_for_groups_and_open_id_for_direct() -> None:
    group = FeishuGatewayTransport._endpoint_for_message(SimpleNamespace(
        channel_id="bot-a",
        channel_subject=SimpleNamespace(subject_id="thread-a"),
        metadata={"chat_type": "group", "chat_id": "oc_group", "sender_id": "ou_user"},
    ))
    direct = FeishuGatewayTransport._endpoint_for_message(SimpleNamespace(
        channel_id="bot-a",
        channel_subject=SimpleNamespace(subject_id="ou_user"),
        metadata={"chat_type": "p2p", "chat_id": "oc_dm", "sender_id": "ou_user"},
    ))

    assert group.subject_type == "group"
    assert group.subject_id == "oc_group"
    assert direct.subject_type == "direct"
    assert direct.subject_id == "ou_user"


def test_feishu_endpoint_gets_configured_bot_name_before_async_enrichment() -> None:
    transport = FeishuGatewayTransport()
    transport._known_configurations = {
        "bot-a": {"configuration": {"name": "HydroAgent2"}},
    }
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="bot-a",
        subject_type="direct",
        subject_id="ou_user",
        display_name="飞书私聊 ou_user",
    )

    current = transport._with_configured_channel_name(endpoint)

    assert current.channel_name == "HydroAgent2"
    assert current.key == endpoint.key


def test_feishu_transport_reports_disabled_and_missing_credentials_without_loading_sdk() -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        async def receive(_endpoint, _message_id, _text):
            return {}

        await transport.start([
            {"channel_id": "disabled-bot", "enabled": False, "configuration": {"app_id": "cli_disabled"}},
            {"channel_id": "missing-secret", "enabled": True, "configuration": {"app_id": "cli_missing"}},
        ], receive)

        assert transport.configured("disabled-bot")
        assert transport.status("disabled-bot")["status"] == "disabled"
        assert transport.status("missing-secret")["status"] == "missing_credentials"
        assert transport.discover() == []
        await transport.stop()

    asyncio.run(scenario())


def test_feishu_transport_starts_enabled_channel_and_surfaces_runtime_status(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(_endpoint, _message_id, _text, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "enabled-bot",
            "enabled": True,
            "configuration": {"name": "产品助手", "app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        try:
            status = transport.status("enabled-bot")
            assert status["status"] == "running"
            assert status["error"] is None
            assert status["last_connected_at"] is not None
            assert status["consecutive_failures"] == 0
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_text_adapter_formats_shared_events_and_join_snapshot() -> None:
    accepted = FeishuGatewayTransport._render_text({
        "kind": "message.accepted",
        "payload": {"text": "hello", "source": {"display_name": "Alice"}},
    })
    reply = FeishuGatewayTransport._render_text({
        "kind": "assistant.message", "payload": {"text": "welcome"},
    })
    snapshot = FeishuGatewayTransport._render_text({
        "kind": "binding.context_snapshot",
        "payload": {
            "message_count": 1,
            "recent_messages": [{"role": "user", "content": "previous"}],
        },
    })

    assert accepted == "【Alice】\nhello"
    assert reply == "【HydroAgent】\nwelcome"
    assert "【加入时上下文摘要】" in snapshot
    assert "用户：previous" in snapshot


def test_text_adapter_keeps_source_label_for_image_only_shared_message() -> None:
    accepted = FeishuGatewayTransport._render_text({
        "kind": "message.accepted",
        "payload": {
            "text": "",
            "source": {
                "provider": "feishu",
                "subject_type": "direct",
                "sender_name": "端点1用户",
                "sender_id": "ou_endpoint_1",
                "channel_name": "HydroAgent1",
            },
            "attachment_ids": ["image-1"],
        },
    })

    assert accepted == "【飞书 · 端点1用户 · 私聊 · HydroAgent1】"


def test_feishu_media_content_reads_from_persisted_attachment_only() -> None:
    transport = FeishuGatewayTransport()
    transport._store = SimpleNamespace(attachment=lambda _attachment_id: SimpleNamespace(
        storage_key="image.png", media_type="image/png", original_name="diagram.png",
    ))
    transport.set_attachment_reader(lambda key: b"stored image" if key == "image.png" else b"")

    media = transport._media_content({"id": "attachment-1"})

    assert isinstance(media, ImageContent)
    assert media.data == base64.b64encode(b"stored image").decode("ascii")
    assert media.mime_type == "image/png"
    assert media.alt_text == "diagram.png"
    assert not hasattr(transport, "_inbound_media")


def test_feishu_media_content_preserves_regular_file_type_and_metadata() -> None:
    transport = FeishuGatewayTransport()
    transport._store = SimpleNamespace(attachment=lambda _attachment_id: SimpleNamespace(
        storage_key="report.pdf", media_type="application/pdf", original_name="report.pdf", byte_size=12,
    ))
    transport.set_attachment_reader(lambda key: b"stored file" if key == "report.pdf" else b"")

    media = transport._media_content({"id": "attachment-1"})

    assert isinstance(media, FileContent)
    assert media.data == base64.b64encode(b"stored file").decode("ascii")
    assert media.filename == "report.pdf"
    assert media.size == 12
    assert media.mime_type == "application/pdf"


def test_feishu_media_content_preserves_audio_filename_for_broadcast() -> None:
    transport = FeishuGatewayTransport()
    transport._store = SimpleNamespace(attachment=lambda _attachment_id: SimpleNamespace(
        storage_key="voice.wav", media_type="audio/wav", original_name="voice.wav", byte_size=12,
    ))
    transport.set_attachment_reader(lambda key: b"audio bytes" if key == "voice.wav" else b"")

    media = transport._media_content({"id": "attachment-1"})

    assert isinstance(media, FileContent)
    assert media.filename == "voice.wav"
    assert media.mime_type == "audio/wav"


def test_feishu_media_content_fails_when_persisted_attachment_is_unavailable() -> None:
    transport = FeishuGatewayTransport()
    transport._store = SimpleNamespace(attachment=lambda _attachment_id: (_ for _ in ()).throw(KeyError("missing")))
    transport.set_attachment_reader(lambda _key: b"")

    with pytest.raises(RuntimeError, match="unavailable"):
        transport._media_content({"id": "missing"})

    empty = FeishuGatewayTransport()
    with pytest.raises(RuntimeError, match="storage"):
        empty._media_content({"id": "missing"})


def test_feishu_send_reuploads_regular_file_as_file_content() -> None:
    class Manager:
        def __init__(self):
            self.calls = []

        async def push_content(self, channel_id, subject, parts):
            self.calls.append((channel_id, subject, parts))

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        manager = Manager()
        transport._manager = manager
        transport._channels = {"bot-a": object()}
        transport._known_configurations = {"bot-a": {"configuration": {}}}
        transport._store = SimpleNamespace(attachment=lambda _attachment_id: SimpleNamespace(
            storage_key="notes.txt", media_type="text/plain", original_name="notes.txt", byte_size=5,
        ))
        transport.set_attachment_reader(lambda _key: b"hello")
        endpoint = ImEndpoint(
            provider="feishu", channel_id="bot-a", subject_type="direct", subject_id="ou_user",
        )

        await transport.send(endpoint, {
            "kind": "message.accepted",
            "payload": {"text": "附件", "attachment_ids": ["file-1"]},
        })

        assert len(manager.calls) == 1
        parts = manager.calls[0][2]
        assert isinstance(parts[0], TextContent)
        assert isinstance(parts[1], FileContent)
        assert parts[1].filename == "notes.txt"

    asyncio.run(scenario())


def test_feishu_channel_health_tracks_reconnect_and_send_metrics(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(_endpoint, _message_id, _text, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "health-bot", "enabled": True,
            "configuration": {"app_id": "cli_health", "app_secret": "secret"},
        }], receive)
        try:
            channel = transport._channels["health-bot"]
            channel._on_ws_reconnecting()
            assert transport.status("health-bot")["status"] == "reconnecting"
            assert transport.status("health-bot")["reconnect_count"] == 1
            channel._on_ws_reconnected()
            status = transport.status("health-bot")
            assert status["status"] == "running"
            assert status["reconnect_count"] == 1
            assert transport.metrics()["reconnects"] == 1
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_feishu_send_limits_channel_concurrency_and_classifies_rate_limit() -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        channel = SimpleNamespace(
            hydro_last_outbound_at=None,
            hydro_consecutive_failures=0,
        )
        transport._manager = object()
        transport._channels = {"limit-bot": channel}
        transport._known_configurations = {"limit-bot": {"configuration": {}}}
        endpoint = ImEndpoint(
            provider="feishu", channel_id="limit-bot", subject_type="direct", subject_id="ou_user",
        )
        active = 0
        maximum = 0

        async def fake_send(_endpoint, _payload):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0.01)
            active -= 1

        transport._send_unlimited = fake_send
        await asyncio.gather(*(
            transport.send(endpoint, {"kind": "assistant.message", "payload": {"text": str(index)}})
            for index in range(6)
        ))
        assert maximum <= transport._SEND_CONCURRENCY
        assert transport.metrics()["outbound_messages"] == 6
        assert channel.hydro_last_outbound_at is not None

        async def rate_limited(_endpoint, _payload):
            raise RuntimeError("HTTP 429 rate limit")

        transport._send_unlimited = rate_limited
        with pytest.raises(RuntimeError, match="429"):
            await transport.send(endpoint, {"kind": "assistant.message", "payload": {"text": "x"}})
        assert transport.metrics()["rate_limited"] == 1
        assert transport.metrics()["outbound_failures"] == 1
        assert channel.hydro_consecutive_failures == 1

    asyncio.run(scenario())


def test_feishu_failure_classifier_distinguishes_retryable_categories() -> None:
    rate = classify_feishu_failure(code=429, message="too many requests; retry-after: 7")
    auth = classify_feishu_failure(code=401, message="unauthorized")
    invalid = classify_feishu_failure(code=230002, message="invalid parameter receive_id")
    unavailable = classify_feishu_failure(code=-1, message="http_error")
    assert (rate.category, rate.retryable, rate.retry_after_seconds) == ("rate_limited", True, 7)
    assert (auth.category, auth.retryable) == ("auth", False)
    assert (invalid.category, invalid.retryable) == ("invalid_request", False)
    assert (unavailable.category, unavailable.retryable) == ("unavailable", True)


def test_feishu_file_inbound_passes_isolated_path_to_handler_and_cleans_gateway_media(monkeypatch, tmp_path) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        media_root = tmp_path / "gateway-media"
        transport.set_media_root(media_root)
        captured: dict[str, object] = {}

        async def receive(_endpoint, _message_id, _text, **kwargs):
            filename, path = kwargs["file_part"]
            captured["filename"] = filename
            captured["path"] = path
            captured["bytes"] = path.read_bytes()
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        try:
            transport._schedule_endpoint_enrichment = lambda _endpoint: None
            source = media_root / "feishu" / "bot-a" / "report.txt"
            source.parent.mkdir(parents=True)
            source.write_text("inbound", encoding="utf-8")
            message = InboundMessage(
                channel_id="bot-a",
                channel_type="feishu",
                channel_subject=ChannelSubject(subject_id="ou_user", chat_type="direct"),
                content=[FileContent(local_path="feishu/bot-a/report.txt", filename="report.txt")],
                metadata={"message_id": "om-file", "chat_type": "p2p", "sender_id": "ou_user"},
            )
            events = [event async for event in transport._channels["bot-a"]._processor(message)]
            assert events
            assert captured == {"filename": "report.txt", "path": source, "bytes": b"inbound"}
            assert not source.exists()
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_feishu_mp4_broadcast_uses_media_message_type(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(*_args, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        channel = transport._channels["bot-a"]
        delivered: dict[str, str] = {}
        assert channel._guess_feishu_file_type("clip.mp4", "video/mp4") == "mp4"

        async def upload(_media):
            return "file_v3_video"

        async def deliver(_subject, *, msg_type, content):
            delivered["msg_type"] = msg_type
            delivered["content"] = content

        channel._upload_file_to_feishu = upload
        channel._deliver = deliver
        try:
            await channel._send_media(
                ChannelSubject(subject_id="ou_user"),
                FileContent(data=base64.b64encode(b"video").decode(), filename="clip.mp4", mime_type="video/mp4"),
            )
        finally:
            await transport.stop()

        assert delivered["msg_type"] == "media"
        assert json.loads(delivered["content"]) == {"file_key": "file_v3_video"}

    asyncio.run(scenario())


def test_feishu_non_mp4_video_and_opus_audio_use_generic_file_type(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(*_args, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        channel = transport._channels["bot-a"]
        uploaded_types: list[str] = []
        delivered_types: list[str] = []

        async def upload(media):
            uploaded_types.append(channel._guess_feishu_file_type(media.filename, media.mime_type or ""))
            return f"file-{len(uploaded_types)}"

        async def deliver(_subject, *, msg_type, content):
            delivered_types.append(msg_type)
            assert json.loads(content)["file_name"]

        channel._upload_file_to_feishu = upload
        channel._deliver = deliver
        media_files = (
            ("clip.avi", "video/x-msvideo"),
            ("clip.mkv", "video/x-matroska"),
            ("clip.mov", "video/quicktime"),
            ("voice.ogg", "audio/ogg"),
            ("voice.opus", "audio/opus"),
        )
        try:
            for filename, mime_type in media_files:
                await channel._send_media(
                    ChannelSubject(subject_id="ou_user"),
                    FileContent(
                        data=base64.b64encode(b"media").decode(),
                        filename=filename,
                        mime_type=mime_type,
                    ),
                )
        finally:
            await transport.stop()

        assert uploaded_types == ["stream"] * len(media_files)
        assert delivered_types == ["file"] * len(media_files)

    asyncio.run(scenario())


def test_feishu_inbound_media_download_stops_at_size_limit(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel
    import app.im.feishu_transport as feishu_transport_module

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)
    monkeypatch.setattr(feishu_transport_module, "_MAX_INBOUND_MEDIA_BYTES", 10)

    class Content:
        def __init__(self):
            self.read_count = 0

        async def iter_chunked(self, _chunk_size):
            for chunk in (b"1234567890", b"x", b"must-not-read"):
                self.read_count += 1
                yield chunk

    class Response:
        content_length = None
        content_type = "application/octet-stream"

        def __init__(self):
            self.content = Content()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def raise_for_status(self):
            return None

    class Http:
        def __init__(self):
            self.response = Response()
            self.requests = 0

        def get(self, _url, *, headers):
            self.requests += 1
            assert headers == {}
            return self.response

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(*_args, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        channel = transport._channels["bot-a"]
        http = Http()

        async def ensure_http():
            return http

        channel._ensure_http = ensure_http
        try:
            with pytest.raises(ValueError, match="100 MiB"):
                await channel.fetch_remote_media("https://media.example/file")
            assert http.response.content.read_count == 2
            assert "https://media.example/file" in channel._hydro_oversized_media_urls
            with pytest.raises(ValueError, match="100 MiB"):
                await channel.fetch_remote_media("https://media.example/file")
            assert http.requests == 1
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_feishu_inbound_media_cache_obeys_global_attachment_quota(monkeypatch, tmp_path) -> None:
    from harness_gateway.channels.feishu import FeishuChannel
    import app.im.feishu_transport as feishu_transport_module

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)
    monkeypatch.setattr(feishu_transport_module, "MAX_GLOBAL_ATTACHMENT_BYTES", 10)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        media_root = tmp_path / "gateway-media"
        transport.set_media_root(media_root)
        transport.set_store(SimpleNamespace(
            total_attachment_bytes=lambda: 6,
            resolved_im_approval_syncs=lambda: [],
        ))

        async def receive(*_args, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        try:
            with pytest.raises(ValueError, match="10 GiB"):
                await transport._channels["bot-a"].media_backend.save(b"12345", "feishu/bot-a/file")
            assert not (media_root / "feishu" / "bot-a" / "file").exists()
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_feishu_file_upload_errors_propagate_to_gateway(monkeypatch) -> None:
    from harness_gateway.channels.feishu import FeishuChannel

    async def start_without_network(self):
        self._running = True

    async def stop_without_network(self):
        self._running = False

    monkeypatch.setattr(FeishuChannel, "start", start_without_network)
    monkeypatch.setattr(FeishuChannel, "stop", stop_without_network)

    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def receive(*_args, **_kwargs):
            return {}

        await transport.start([{
            "channel_id": "bot-a",
            "enabled": True,
            "configuration": {"app_id": "cli_enabled", "app_secret": "test-secret"},
        }], receive)
        channel = transport._channels["bot-a"]

        async def fail_upload(_media):
            raise RuntimeError("Feishu file upload failed")

        async def delivered(*_args, **_kwargs):
            pytest.fail("A failed upload must not reach file delivery")

        channel._upload_file_to_feishu = fail_upload
        channel._deliver = delivered
        try:
            with pytest.raises(RuntimeError, match="upload failed"):
                await channel._send_media(
                    ChannelSubject(subject_id="ou_user"),
                    FileContent(data=base64.b64encode(b"file").decode(), filename="file.txt"),
                )
        finally:
            await transport.stop()

    asyncio.run(scenario())


def test_feishu_gateway_media_is_deleted_after_handling_and_rejects_path_escape(tmp_path) -> None:
    transport = FeishuGatewayTransport()
    transport.set_media_root(tmp_path)
    stored = tmp_path / "feishu" / "bot-a" / "raw.png"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"raw")
    outside = tmp_path.parent / "outside.png"
    outside.write_bytes(b"keep")
    message = SimpleNamespace(content=[
        SimpleNamespace(type="image", local_path="feishu/bot-a/raw.png"),
        SimpleNamespace(type="image", local_path="../outside.png"),
    ])

    transport._discard_gateway_media(message)

    assert not stored.exists()
    assert outside.read_bytes() == b"keep"


def test_feishu_gateway_media_cleanup_removes_only_expired_files(tmp_path) -> None:
    stale = tmp_path / "feishu" / "bot-a" / "stale.png"
    fresh = tmp_path / "feishu" / "bot-a" / "fresh.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"stale")
    fresh.write_bytes(b"fresh")
    old_time = time.time() - 3600 - 5
    os.utime(stale, (old_time, old_time))

    FeishuGatewayTransport._cleanup_stale_gateway_media(tmp_path)

    assert not stale.exists()
    assert fresh.exists()


def test_text_adapter_uses_endpoint_name_for_shared_message_source() -> None:
    group = FeishuGatewayTransport._render_text({
        "kind": "message.accepted",
        "payload": {
            "text": "我是第三个了",
            "source": {
                "provider": "feishu",
                "subject_type": "group",
                "subject_name": "Agent群B",
                "subject_id": "oc_group",
                "channel_name": "HydroAgent2",
                "display_name": "飞书 · ou_d5ea8bf332388ce10972ebea76937888",
            },
        },
    })
    direct = FeishuGatewayTransport._render_text({
        "kind": "message.accepted",
        "payload": {
            "text": "hello",
            "source": {
                "provider": "feishu",
                "subject_type": "direct",
                "sender_name": "张越胜",
                "sender_id": "ou_alice",
                "channel_name": "HydroAgent2",
            },
        },
    })

    assert group == "【飞书 · Agent群B · 群聊 · HydroAgent2】\n我是第三个了"
    assert direct == "【飞书 · 张越胜 · 私聊 · HydroAgent2】\nhello"


def test_feishu_source_metadata_identifies_the_group_sender() -> None:
    message = SimpleNamespace(
        metadata={"sender_id": "ou_alice", "sender_name": "Alice"},
        content=[TextContent(text="hello")],
    )

    assert FeishuGatewayTransport._source_metadata(message) == {
        "sender_id": "ou_alice",
        "sender_name": "Alice",
        "display_name": "飞书 · Alice",
    }
    assert not FeishuGatewayTransport._contains_media(message)


def test_feishu_source_metadata_reuses_enriched_direct_endpoint_name() -> None:
    message = SimpleNamespace(metadata={"sender_id": "ou_alice"})
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="bot-a",
        subject_type="direct",
        subject_id="ou_alice",
        display_name="飞书 · 张越胜",
    )

    assert FeishuGatewayTransport._source_metadata_for_endpoint(message, endpoint) == {
        "sender_id": "ou_alice",
        "sender_name": "张越胜",
        "display_name": "飞书 · 张越胜",
    }


def test_feishu_source_metadata_enriches_sender_name_before_ingress(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def lookup(channel_id: str, subject_kind: str, subject_id: str) -> str:
            assert (channel_id, subject_kind, subject_id) == ("bot-a", "user", "ou_alice")
            return "张三"

        monkeypatch.setattr(transport, "_lookup_subject_name", lookup)
        source = await transport._enriched_source_metadata(SimpleNamespace(
            metadata={"sender_id": "ou_alice"},
        ), "bot-a")

        assert source == {
            "sender_id": "ou_alice",
            "sender_name": "张三",
            "display_name": "飞书 · 张三",
        }

    asyncio.run(scenario())


def test_feishu_endpoint_names_are_enriched_with_cached_subject_metadata(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        calls: list[tuple[str, str, str]] = []

        async def lookup(channel_id: str, subject_kind: str, subject_id: str) -> str:
            calls.append((channel_id, subject_kind, subject_id))
            return "产品群" if subject_kind == "chat" else "张三"

        monkeypatch.setattr(transport, "_lookup_subject_name", lookup)
        transport._known_configurations = {
            "bot-a": {"configuration": {"name": "产品助手"}},
        }
        group = await transport._enrich_endpoint(FeishuGatewayTransport._endpoint_for_message(SimpleNamespace(
            channel_id="bot-a",
            channel_subject=SimpleNamespace(subject_id="oc_group"),
            metadata={"chat_type": "group", "chat_id": "oc_group", "sender_id": "ou_user"},
        )))
        direct = await transport._enrich_endpoint(FeishuGatewayTransport._endpoint_for_message(SimpleNamespace(
            channel_id="bot-a",
            channel_subject=SimpleNamespace(subject_id="ou_user"),
            metadata={"chat_type": "p2p", "chat_id": "oc_dm", "sender_id": "ou_user"},
        )))

        assert group.display_name == "飞书群 · 产品群"
        assert group.channel_name == "产品助手"
        assert direct.display_name == "飞书 · 张三"
        assert direct.channel_name == "产品助手"
        assert calls == [("bot-a", "chat", "oc_group"), ("bot-a", "user", "ou_user")]

    asyncio.run(scenario())


def test_feishu_subject_name_lookup_parses_user_and_chat_payloads_and_caches(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        requests: list[tuple[str, dict[str, str] | None]] = []

        async def fake_get(channel_id: str, path: str, *, params=None):
            requests.append((path, params))
            if path.startswith("/im/v1/chats/"):
                return {"name": "产品群"}
            return {"user": {"name": "张三"}}

        monkeypatch.setattr(transport, "_feishu_get", fake_get)
        assert await transport._lookup_subject_name("bot-a", "chat", "oc_group") == "产品群"
        assert await transport._lookup_subject_name("bot-a", "chat", "oc_group") == "产品群"
        assert await transport._lookup_subject_name("bot-a", "user", "ou_user") == "张三"
        assert requests == [
            ("/im/v1/chats/oc_group", None),
            ("/contact/v3/users/ou_user", {"user_id_type": "open_id"}),
        ]

    asyncio.run(scenario())


def test_feishu_transport_tracks_approval_message_ids() -> None:
    class Channel:
        async def _send_message(self, **_kwargs):
            return {"code": 0, "data": {"message_id": "om_approval"}}

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        transport._channels["bot-a"] = Channel()
        await transport._send_interactive(
            SimpleNamespace(key='["feishu","bot-a","direct","ou_user"]', channel_id="bot-a", subject_type="direct", subject_id="ou_user"),
            SimpleNamespace(subject_id="ou_user", chat_type="direct", metadata={"to_handle": "ou_user"}),
            {"approval_id": "approval-1", "card": {"metadata": {"card_id": "card-1"}, "elements": []}},
        )
        assert transport._approval_messages == {"approval-1": {("bot-a", "om_approval")}}

    asyncio.run(scenario())


def test_feishu_transport_rejects_card_without_message_id() -> None:
    class Channel:
        async def _send_message(self, **_kwargs):
            return {"code": 0, "data": {}}

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        transport._channels["bot-a"] = Channel()
        try:
            await transport._send_interactive(
                SimpleNamespace(key='["feishu","bot-a","direct","ou_user"]', channel_id="bot-a", subject_type="direct", subject_id="ou_user"),
                SimpleNamespace(subject_id="ou_user", chat_type="direct", metadata={"to_handle": "ou_user"}),
                {"approval_id": "approval-1", "card": {"metadata": {"card_id": "card-1"}, "elements": []}},
            )
        except RuntimeError as exc:
            assert "message_id" in str(exc)
        else:
            raise AssertionError("missing Feishu message_id must fail card delivery")

    asyncio.run(scenario())


def test_late_card_registration_reconciles_after_approval_is_already_decided() -> None:
    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self):
            return {"code": 0}

    class Http:
        def __init__(self):
            self.calls = []

        def patch(self, url, *, headers, json):
            self.calls.append((url, json))
            return Response()

    class Channel:
        def __init__(self):
            self.http = Http()

        async def _send_message(self, **_kwargs):
            return {"code": 0, "data": {"message_id": "om-late"}}

        async def _ensure_http(self):
            return self.http

        async def _get_auth_headers(self):
            return {"Authorization": "Bearer test"}

    class Store:
        def __init__(self):
            self.cards = []

        def record_im_approval_card(self, *args):
            approval_id, provider, channel_id, endpoint_key, subject_type, subject_id, message_id, card_id = args
            self.cards.append({
                "id": "card-row", "approval_id": approval_id, "provider": provider,
                "channel_id": channel_id, "endpoint_key": endpoint_key,
                "subject_type": subject_type, "subject_id": subject_id,
                "message_id": message_id, "card_correlation_id": card_id,
                "status": "pending",
            })

        def approval(self, _approval_id):
            return SimpleNamespace(status=SimpleNamespace(value="approved"))

        def im_approval_cards(self, _approval_id):
            return self.cards

        def update_im_approval_card(self, card_id, status, **_kwargs):
            for card in self.cards:
                if card["id"] == card_id:
                    card["status"] = status

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        channel = Channel()
        transport._channels["bot-a"] = channel
        transport.set_store(Store())
        endpoint = ImEndpoint(
            provider="feishu", channel_id="bot-a", subject_type="direct", subject_id="ou_user",
        )
        await transport._send_interactive(
            endpoint,
            SimpleNamespace(subject_id="ou_user", chat_type="direct", metadata={"to_handle": "ou_user"}),
            {"approval_id": "approval-1", "card": {"metadata": {"card_id": "card-late"}, "elements": []}},
        )
        await asyncio.gather(*transport._approval_update_tasks)
        assert len(channel.http.calls) == 1

    asyncio.run(scenario())


def test_feishu_transport_updates_all_approval_cards() -> None:
    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self):
            return {"code": 0}

    class Http:
        def __init__(self):
            self.calls: list[tuple[str, dict]] = []

        def patch(self, url, *, headers, json):
            self.calls.append((url, json))
            return Response()

    class Channel:
        def __init__(self):
            self.http = Http()

        async def _ensure_http(self):
            return self.http

        async def _get_auth_headers(self):
            return {"Authorization": "Bearer test"}

    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        first, second = Channel(), Channel()
        transport._channels = {"bot-a": first, "bot-b": second}
        transport._approval_messages = {
            "approval-1": {("bot-a", "om-a"), ("bot-b", "om-b")},
        }
        await transport.update_approval_cards("approval-1", "reject")
        await asyncio.gather(*transport._approval_update_tasks)
        assert transport._approval_messages == {}
        assert len(first.http.calls) == 1
        assert len(second.http.calls) == 1
        assert "om-a" in first.http.calls[0][0]
        assert json.loads(first.http.calls[0][1]["content"])["elements"][0]["text"]["content"] == "审批已拒绝，此卡片已失效。"

    asyncio.run(scenario())


def test_feishu_endpoint_enrichment_refreshes_binding_after_discovery_is_already_enriched(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        endpoint = FeishuGatewayTransport._endpoint_for_message(SimpleNamespace(
            channel_id="bot-a",
            channel_subject=SimpleNamespace(subject_id="oc_group"),
            metadata={"chat_type": "group", "chat_id": "oc_group", "sender_id": "ou_user"},
        ))
        already_enriched = endpoint.model_copy(update={"display_name": "飞书群 · 公司服务器_群"})
        enriched = already_enriched.model_copy(update={"channel_name": "feishu-HydroAgent"})
        transport._discovered[endpoint.key] = already_enriched
        refreshed: list[ImEndpoint] = []

        async def enrich(_endpoint: ImEndpoint) -> ImEndpoint:
            return enriched

        class Registry:
            async def refresh_endpoint(self, value: ImEndpoint) -> bool:
                refreshed.append(value)
                return True

        monkeypatch.setattr(transport, "_enrich_endpoint", enrich)
        transport._binding_registry = Registry()
        await transport._enrich_discovered_endpoint(endpoint)

        assert transport.resolve_endpoint(endpoint.key) == enriched
        assert refreshed == [enriched]

    asyncio.run(scenario())


def test_feishu_subject_name_lookup_falls_back_to_group_list(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()

        async def fake_get(channel_id: str, path: str, *, params=None):
            if path.startswith("/im/v1/chats/"):
                return {}
            return {"items": [{"chat_id": "oc_group", "name": "公司服务器_群", "chat_type": "group"}]}

        monkeypatch.setattr(transport, "_feishu_get", fake_get)
        assert await transport._lookup_subject_name("bot-a", "chat", "oc_group") == "公司服务器_群"

    asyncio.run(scenario())


def test_feishu_subject_name_cache_is_reused_across_bot_channels(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        requests: list[tuple[str, str]] = []

        async def fake_get(channel_id: str, path: str, *, params=None):
            requests.append((channel_id, path))
            return {"user": {"name": "张三"}}

        monkeypatch.setattr(transport, "_feishu_get", fake_get)
        assert await transport._lookup_subject_name("bot-a", "user", "ou_user") == "张三"
        assert await transport._lookup_subject_name("bot-b", "user", "ou_user") == "张三"
        assert requests == [("bot-a", "/contact/v3/users/ou_user")]

    asyncio.run(scenario())


def test_feishu_transport_marks_text_plus_image_as_unsupported() -> None:
    message = SimpleNamespace(content=[TextContent(text="caption"), ImageContent(url="https://local.invalid")])

    assert FeishuGatewayTransport._contains_media(message)


def test_feishu_media_video_payload_is_normalized_to_an_mp4_file() -> None:
    normalized = FeishuGatewayTransport._normalize_feishu_media_payload({
        "message_type": "media",
        "content": json.dumps({"file_key": "file_v3_video"}),
    })

    assert normalized["message_type"] == "file"
    assert json.loads(normalized["content"]) == {
        "file_key": "file_v3_video",
        "file_name": "attachment.mp4",
    }


def test_feishu_non_media_payload_is_unchanged() -> None:
    payload = {"message_type": "file", "content": "{}"}

    assert FeishuGatewayTransport._normalize_feishu_media_payload(payload) is payload


def test_feishu_media_video_name_without_extension_gets_mp4_suffix() -> None:
    normalized = FeishuGatewayTransport._normalize_feishu_media_payload({
        "message_type": "media",
        "content": json.dumps({"file_key": "file_v3_video", "file_name": "video"}),
    })

    assert json.loads(normalized["content"])["file_name"] == "video.mp4"


def test_feishu_transport_lists_recipients_with_query_and_pagination(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        transport._channels = {"bot-a": object()}
        pages = [
            {
                "items": [
                    {"open_id": "ou_alice", "name": "Alice", "email": "alice@example.com", "department_ids": ["0"]},
                    {"open_id": "ou_bob", "name": "Bob", "department_ids": ["1"]},
                ],
                "has_more": True,
                "page_token": "next",
            },
            {
                "items": [{"open_id": "ou_alice", "name": "Alice duplicate"}, {"open_id": "ou_carol", "name": "Carol"}],
                "has_more": False,
                "page_token": "",
            },
        ]
        requests: list[dict[str, str]] = []

        async def fake_get(_channel_id, _path, *, params=None):
            requests.append(dict(params or {}))
            return pages.pop(0)

        monkeypatch.setattr(transport, "_feishu_get", fake_get)
        recipients = await transport.list_recipients("bot-a", query="alice", limit=10, subject_type="direct")

        assert [item["subject_id"] for item in recipients] == ["ou_alice"]
        assert recipients[0]["subject_type"] == "direct"
        assert recipients[0]["email"] == "alice@example.com"
        assert requests[0]["department_id"] == "0"
        assert requests[1]["page_token"] == "next"

    asyncio.run(scenario())


def test_feishu_transport_lists_group_recipients(monkeypatch) -> None:
    async def scenario() -> None:
        transport = FeishuGatewayTransport()
        transport._channels = {"bot-a": object()}
        requests: list[tuple[str, dict[str, str] | None]] = []

        async def fake_get(_channel_id, path, *, params=None):
            requests.append((path, params))
            return {
                "items": [
                    {"chat_id": "oc_product", "name": "产品群", "description": "研发讨论", "chat_type": "group"},
                    {"chat_id": "oc_dm", "name": "Should be filtered", "chat_type": "p2p"},
                ],
                "has_more": False,
            }

        monkeypatch.setattr(transport, "_feishu_get", fake_get)
        recipients = await transport.list_recipients("bot-a", query="产品", limit=10, subject_type="group")

        assert recipients == [{
            "subject_id": "oc_product",
            "subject_type": "group",
            "display_name": "产品群",
            "description": "研发讨论",
            "email": None,
            "department_ids": [],
        }]
        assert requests[0][0] == "/im/v1/chats"

    asyncio.run(scenario())


def test_lark_websocket_loop_proxy_routes_each_thread_loop() -> None:
    from app.im.feishu_transport import _LarkWebSocketLoopProxy

    async def scenario() -> str:
        return "ok"

    proxy = _LarkWebSocketLoopProxy()
    loop = asyncio.new_event_loop()
    try:
        proxy.register(loop)
        assert proxy.run_until_complete(scenario()) == "ok"
    finally:
        proxy.unregister()
        loop.close()


def test_feishu_transport_renders_proactive_text() -> None:
    assert FeishuGatewayTransport._render_text({
        "kind": "proactive.message", "payload": {"text": "scheduled report"},
    }) == "【HydroAgent】\nscheduled report"
