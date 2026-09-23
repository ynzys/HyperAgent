from __future__ import annotations

import asyncio
from datetime import timedelta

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

    assert first.key == renamed.key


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


def test_binding_wizard_expires_and_rejects_non_positive_ttl() -> None:
    wizard = BindingWizardRegistry()
    item = endpoint("user-1")

    with pytest.raises(ValueError, match="positive"):
        wizard.begin(item, timedelta())
    wizard.begin(item, timedelta(microseconds=1))
    assert wizard.get(item.key) is None
