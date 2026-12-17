from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.im import BindingRegistry, BindingWizardRegistry, ImEndpoint, ImStatusHub


def endpoint(subject_id: str, *, provider: str = "feishu", channel_id: str = "bot-a") -> ImEndpoint:
    return ImEndpoint(
        provider=provider,
        channel_id=channel_id,
        subject_type="direct",
        subject_id=subject_id,
        display_name=subject_id,
    )


def test_endpoint_identity_excludes_display_name() -> None:
    first = endpoint("user-1")
    renamed = first.model_copy(update={"display_name": "Renamed user"})
    renamed_channel = first.model_copy(update={"channel_name": "Product bot"})

    assert first.key == renamed.key
    assert first.key == renamed_channel.key


def test_binding_registry_enforces_one_endpoint_and_allows_many_endpoints() -> None:
    async def scenario() -> None:
        hub = ImStatusHub()
        registry = BindingRegistry(hub)
        first = endpoint("user-1")
        second = endpoint("user-2")

        first_binding = await registry.bind(first, "conversation-a")
        await registry.bind(second, "conversation-a")
        with pytest.raises(ValueError, match="unbind it there first"):
            await registry.bind(first, "conversation-b")

        snapshot_a = await registry.snapshot("conversation-a")
        assert len(snapshot_a.bindings) == 2
        assert {binding.endpoint.key for binding in snapshot_a.bindings} == {first.key, second.key}
        assert (await registry.snapshot("conversation-b")).bindings == []
        assert snapshot_a.bindings[0].generation == first_binding.generation

    asyncio.run(scenario())


def test_binding_generation_prevents_stale_activation_and_unbinding() -> None:
    async def scenario() -> None:
        registry = BindingRegistry(ImStatusHub())
        bound = await registry.bind(endpoint("user-1"), "conversation-a")
        assert await registry.activate(bound.endpoint.key, bound.generation) is True
        assert await registry.unbind(bound.endpoint.key, bound.generation - 1) is False
        assert await registry.unbind(bound.endpoint.key, bound.generation) is True
        assert await registry.activate(bound.endpoint.key, bound.generation) is False

    asyncio.run(scenario())


def test_binding_registry_change_callback_tracks_active_bindings() -> None:
    async def scenario() -> None:
        snapshots: list[tuple[str, ...]] = []
        registry: BindingRegistry

        async def on_change() -> None:
            snapshots.append(tuple(binding.endpoint.key for binding in await registry.bindings() if binding.state == "active"))

        registry = BindingRegistry(ImStatusHub(), on_change=on_change)
        bound = await registry.bind(endpoint("user-1"), "conversation-a")
        assert snapshots == [()]
        await registry.activate(bound.endpoint.key, bound.generation)
        assert snapshots == [(), (bound.endpoint.key,)]
        assert await registry.unbind(bound.endpoint.key, bound.generation) is True
        assert snapshots == [(), (bound.endpoint.key,), ()]

    asyncio.run(scenario())


def test_external_operation_does_not_hold_registry_lock() -> None:
    async def scenario() -> None:
        registry = BindingRegistry(ImStatusHub())
        bound = await registry.bind(endpoint("user-1"), "conversation-a")
        await registry.activate(bound.endpoint.key, bound.generation)
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_operation() -> None:
            started.set()
            await release.wait()

        operation = asyncio.create_task(
            registry.if_current(
                bound.endpoint.key,
                "conversation-a",
                bound.generation,
                slow_operation,
            ),
        )
        await started.wait()
        current = await asyncio.wait_for(
            registry.binding_for_endpoint(bound.endpoint.key),
            timeout=0.1,
        )
        assert current is not None
        release.set()
        assert await operation is True

    asyncio.run(scenario())


def test_binding_move_publishes_complete_empty_and_current_snapshots() -> None:
    async def scenario() -> None:
        hub = ImStatusHub()
        registry = BindingRegistry(hub)
        subscriber = hub.subscribe()
        bound = await registry.bind(endpoint("user-1"), "conversation-a")
        await subscriber.get()

        await registry.unbind(bound.endpoint.key, bound.generation)
        changed_previous = await subscriber.get()
        rebound = await registry.bind(endpoint("user-1"), "conversation-b")
        moved_here = await subscriber.get()

        assert (await registry.snapshot("conversation-a")).bindings == []
        assert changed_previous.conversation_id == "conversation-a"
        assert changed_previous.snapshot.bindings == []
        assert moved_here.conversation_id == "conversation-b"
        assert moved_here.snapshot.bindings[0].conversation_id == "conversation-b"
        assert moved_here.snapshot.bindings[0].generation == rebound.generation
        assert moved_here.snapshot.revision == 1
        hub.unsubscribe(subscriber)

    asyncio.run(scenario())


def test_binding_registry_clears_on_restart_boundary() -> None:
    async def scenario() -> None:
        registry = BindingRegistry(ImStatusHub())
        await registry.bind(endpoint("user-1"), "conversation-a")
        await registry.clear()

        assert (await registry.snapshot("conversation-a")).bindings == []

    asyncio.run(scenario())


def test_status_hub_coalesces_changes_for_snapshot_reconciliation() -> None:
    async def scenario() -> None:
        hub = ImStatusHub()
        subscriber = hub.subscribe()
        await hub.publish_bindings_changed(await BindingRegistry(hub).snapshot("conversation-a"))
        await hub.publish_bindings_changed(await BindingRegistry(hub).snapshot("conversation-b"))

        event = subscriber.get_nowait()
        assert event.sequence == 2
        assert event.instance_id
        assert event.conversation_id == "conversation-b"
        assert event.snapshot.conversation_id == "conversation-b"
        hub.unsubscribe(subscriber)

    asyncio.run(scenario())


def test_binding_wizard_expires_and_rejects_non_positive_ttl(monkeypatch) -> None:
    from app.im import bindings

    wizard = BindingWizardRegistry()
    item = endpoint("user-1")
    current_time = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(bindings, "_now", lambda: current_time)

    with pytest.raises(ValueError, match="positive"):
        wizard.begin(item, timedelta())
    wizard.begin(item, timedelta(microseconds=1))
    monkeypatch.setattr(bindings, "_now", lambda: current_time + timedelta(microseconds=1))
    assert wizard.get(item.key) is None


def test_disabling_a_channel_unbinds_only_its_endpoints() -> None:
    async def scenario() -> None:
        registry = BindingRegistry(ImStatusHub())
        disabled_endpoint = endpoint("user-1", provider="feishu", channel_id="bot-a")
        other_bot = endpoint("user-2", provider="feishu", channel_id="bot-b")
        other_provider = endpoint("user-3", provider="wecom", channel_id="bot-a")
        await registry.bind(disabled_endpoint, "conversation-a")
        await registry.bind(other_bot, "conversation-a")
        await registry.bind(other_provider, "conversation-b")

        assert await registry.unbind_channel("feishu", "bot-a") == 1
        assert (await registry.snapshot("conversation-a")).bindings[0].endpoint.key == other_bot.key
        assert (await registry.snapshot("conversation-b")).bindings[0].endpoint.key == other_provider.key

    asyncio.run(scenario())


def test_bind_or_transfer_moves_endpoint_and_activates_it() -> None:
    async def scenario() -> None:
        hub = ImStatusHub()
        registry = BindingRegistry(hub)
        subscriber = hub.subscribe()
        endpoint_item = endpoint("user-1")
        old = await registry.bind(endpoint_item, "conversation-a")
        await subscriber.get()

        moved, previous = await registry.bind_or_transfer(
            endpoint_item.model_copy(update={"display_name": "Renamed user"}),
            "conversation-b",
        )
        event = await subscriber.get()

        assert previous == "conversation-a"
        assert moved.conversation_id == "conversation-b"
        assert moved.state == "active"
        assert moved.generation == old.generation + 1
        assert (await registry.snapshot("conversation-a")).bindings == []
        assert (await registry.snapshot("conversation-b")).bindings[0].endpoint.display_name == "Renamed user"
        assert event.conversation_id == "conversation-b"
        hub.unsubscribe(subscriber)

    asyncio.run(scenario())


def test_bind_or_transfer_uses_channel_in_endpoint_identity() -> None:
    async def scenario() -> None:
        registry = BindingRegistry(ImStatusHub())
        first, second = endpoint("user-1", channel_id="bot-a"), endpoint("user-1", channel_id="bot-b")

        first_binding, first_previous = await registry.bind_or_transfer(first, "conversation-a")
        second_binding, second_previous = await registry.bind_or_transfer(second, "conversation-a")

        assert first_previous is None
        assert second_previous is None
        assert first_binding.endpoint.key != second_binding.endpoint.key
        assert len((await registry.snapshot("conversation-a")).bindings) == 2

    asyncio.run(scenario())


def test_binding_registry_refreshes_display_metadata_without_rebinding() -> None:
    async def scenario() -> None:
        hub = ImStatusHub()
        registry = BindingRegistry(hub)
        subscriber = hub.subscribe()
        original = endpoint("user-1")
        bound = await registry.bind(original, "conversation-a")
        await subscriber.get()
        renamed = original.model_copy(update={"display_name": "飞书 · 张三"})

        assert await registry.refresh_endpoint(renamed) is True
        changed = await subscriber.get()
        current = await registry.binding_for_endpoint(original.key)
        assert current is not None
        assert current.generation == bound.generation
        assert current.endpoint.display_name == "飞书 · 张三"
        assert changed.snapshot.bindings[0].endpoint.display_name == "飞书 · 张三"
        hub.unsubscribe(subscriber)

    asyncio.run(scenario())
