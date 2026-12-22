"""Cron semantics and scheduler behaviour for scheduled tasks.

Golden expectations below were produced offline with croniter for the plain UTC cases
(DST cases come from the documented zone rules), so the tests keep an independent
oracle without adding a runtime or CI dependency.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import schedules as schedules_module
from app.models import RunStatus, ScheduleRunStatus, SCHEDULE_CAPABILITY_REFS
from app.schedules import (
    CATCH_UP_WINDOW,
    CronExpression,
    FAILURE_DISABLE_THRESHOLD,
    ScheduleScheduler,
    parse_cron,
    scheduled_explicit_agent,
)
from app.store import Store
from app.web_access import WEB_ACCESS_CAPABILITY
from app.web_research import WEB_RESEARCH_CAPABILITY

UTC_ZONE = ZoneInfo("UTC")
SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")


def test_scheduled_prompt_resolves_explicit_delegate_agent():
    refs = ("agent:researcher", "agent:writer")

    assert scheduled_explicit_agent("请让 @writer 先整理资料", refs, "delegate") == "writer"
    assert scheduled_explicit_agent("请让 @unknown 整理资料", refs, "delegate") is None
    assert scheduled_explicit_agent("请让 @writer 整理资料", refs, "direct") is None


def at(text: str, zone: ZoneInfo = UTC_ZONE) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=zone)


def next_run(expression: str, after: str, zone: ZoneInfo = UTC_ZONE) -> str:
    return CronExpression(expression).next_after(at(after, zone), zone).isoformat()


# --- capability references stay pinned to the modules that serve them -------------


def test_the_runtime_ships_an_iana_time_zone_database():
    """A missing zone database is what broke the first packaged build.

    Windows has no system tz database, so `zoneinfo` only works when `tzdata` is
    installed (declared in `backend/pyproject.toml` and collected into the sidecar by
    `scripts/build-sidecar.py`). Without it every task disables itself with
    "Unknown time zone".
    """

    assert datetime(2026, 1, 1, tzinfo=ZoneInfo("Asia/Shanghai")).utcoffset() == timedelta(hours=8)
    assert datetime(2026, 1, 1, tzinfo=ZoneInfo("America/New_York")).utcoffset() == timedelta(hours=-5)


def test_schedule_capability_refs_match_the_capability_modules():
    assert set(SCHEDULE_CAPABILITY_REFS) == {
        WEB_ACCESS_CAPABILITY, WEB_RESEARCH_CAPABILITY,
    }


# --- expression parsing -----------------------------------------------------------


@pytest.mark.parametrize(
    "expression, message",
    [
        ("", "exactly 5 fields"),
        ("* * * *", "exactly 5 fields"),
        ("* * * * * *", "must have 5 fields"),
        ("0 0 0 1 1 1", "must have 5 fields"),
        ("@daily", "Macros"),
        ("TZ=UTC 0 9 * * *", "time zone prefix"),
        ("0 9 * * L", "not supported"),
        ("0 9 * * 1#2", "not supported"),
        ("0 9 ? * *", "not supported"),
        ("0 9 W * *", "not supported"),
        ("*/0 * * * *", "not a valid step"),
        ("60 * * * *", "minute: must be between 0 and 59"),
        ("* 24 * * *", "hour: must be between 0 and 23"),
        ("* * 0 * *", "day of month: must be between 1 and 31"),
        ("* * * 13 *", "month: must be between 1 and 12"),
        ("* * * * 8", "day of week: must be between 0 to 7"),
        ("* * * * MONDAY", "is not supported"),
        ("5-1 * * * *", "must be between"),
        ("a * * * *", "is not a number"),
    ],
)
def test_invalid_expressions_name_the_field(expression: str, message: str):
    with pytest.raises(ValueError, match=message):
        CronExpression(expression)


def test_three_letter_names_are_accepted_and_equivalent_to_numbers():
    assert CronExpression("0 9 * * MON-FRI")._weekdays == CronExpression("0 9 * * 1-5")._weekdays
    assert CronExpression("0 0 1 JAN *")._months == CronExpression("0 0 1 1 *")._months
    assert next_run("0 9 * * mon-fri", "2026-09-26T00:00:00") == "2026-09-28T09:00:00+00:00"


def test_sunday_can_be_written_as_zero_or_seven():
    assert next_run("0 9 * * 0", "2026-09-22T00:00:00") == next_run("0 9 * * 7", "2026-09-22T00:00:00")
    assert next_run("0 9 * * 7", "2026-09-22T00:00:00") == "2026-09-27T09:00:00+00:00"


# --- next occurrence --------------------------------------------------------------


@pytest.mark.parametrize(
    "expression, after, expected",
    [
        # croniter golden values, UTC.
        ("*/15 * * * *", "2026-09-22T10:07:00", "2026-09-22T10:15:00+00:00"),
        ("*/15 * * * *", "2026-09-22T10:45:00", "2026-09-22T11:00:00+00:00"),
        ("30 8 * * *", "2026-09-22T23:00:00", "2026-09-23T08:30:00+00:00"),
        ("0 9 * * 1-5", "2026-09-26T10:00:00", "2026-09-28T09:00:00+00:00"),
        ("0 0 1 * *", "2026-09-22T00:00:00", "2026-10-01T00:00:00+00:00"),
        ("0 0 29 2 *", "2026-03-01T00:00:00", "2028-02-29T00:00:00+00:00"),
        ("0 6,18 * * *", "2026-09-22T07:00:00", "2026-09-22T18:00:00+00:00"),
        ("0 9-17/4 * * *", "2026-09-22T09:30:00", "2026-09-22T13:00:00+00:00"),
        ("45 23 31 12 *", "2026-01-01T00:00:00", "2026-12-31T23:45:00+00:00"),
    ],
)
def test_next_occurrence_matches_the_reference(expression: str, after: str, expected: str):
    assert next_run(expression, after) == expected


def test_day_of_month_and_day_of_week_are_ored_when_both_are_restricted():
    expression = CronExpression("0 12 1 * MON")
    # 2026-09-22 is a Tuesday, so the next match is Monday 2026-09-28 (weekday branch).
    assert next_run("0 12 1 * MON", "2026-09-22T00:00:00") == "2026-09-28T12:00:00+00:00"
    # Past that Monday, the day-of-month branch matches: 2026-10-01 is the first.
    assert next_run("0 12 1 * MON", "2026-09-28T13:00:00") == "2026-10-01T12:00:00+00:00"
    assert expression.matches(at("2026-09-01T12:00:00"))  # day of month
    assert expression.matches(at("2026-09-28T12:00:00"))  # Monday


def test_a_star_day_of_month_does_not_and_with_the_weekday_field():
    # The historical Vixie bug ANDs "*" with the weekday; POSIX does not.
    assert next_run("0 12 * * MON", "2026-09-22T00:00:00") == "2026-09-28T12:00:00+00:00"


def test_next_occurrence_is_strictly_after_the_given_instant():
    expression = CronExpression("0 9 * * *")
    first = expression.next_after(at("2026-09-22T09:00:00"), UTC_ZONE)
    assert first.isoformat() == "2026-09-23T09:00:00+00:00"


def test_impossible_expression_terminates_with_an_error():
    with pytest.raises(ValueError, match="no occurrence within 50 years"):
        parse_cron("0 0 31 2 *", UTC_ZONE)


def test_time_zone_is_used_for_evaluation():
    # 09:00 in Shanghai is 01:00 UTC.
    assert next_run("0 9 * * *", "2026-01-01T00:30:00", SHANGHAI) == "2026-01-01T01:00:00+00:00"
    # Same expression, same instant, different zone: the instant differs.
    assert next_run("0 9 * * *", "2026-01-01T00:30:00", UTC_ZONE) == "2026-01-01T09:00:00+00:00"


# --- daylight saving transitions --------------------------------------------------


def test_spring_forward_gap_carries_the_wall_clock_time_to_the_next_instant():
    # US DST starts 2026-03-08: 02:00 local jumps to 03:00, so 02:30 becomes 03:30 EDT.
    assert next_run("30 2 * * *", "2026-03-08T00:00:00", NEW_YORK) == "2026-03-08T07:30:00+00:00"
    # The following day is a normal 02:30 EDT.
    assert next_run("30 2 * * *", "2026-03-08T07:30:00", NEW_YORK) == "2026-03-09T06:30:00+00:00"


def test_fall_back_repeated_wall_clock_time_fires_once():
    # US DST ends 2026-11-01: 02:00 local falls back to 01:00, so 01:30 happens twice
    # (05:30Z in EDT and 06:30Z in EST). The task fires once, at the first of the two.
    expression = CronExpression("30 1 * * *")
    assert expression.next_after(at("2026-11-01T00:00:00"), NEW_YORK).isoformat() == "2026-11-01T05:30:00+00:00"
    assert expression.next_after(at("2026-11-01T05:30:00"), NEW_YORK).isoformat() == "2026-11-02T06:30:00+00:00"


# --- scheduler --------------------------------------------------------------------


class FakeClock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, delta: timedelta) -> None:
        self.moment += delta


class FakeStarter:
    """Stands in for service.start and records what the scheduler asked for."""

    def __init__(self, conversation_ids: set[str], error: Exception | None = None) -> None:
        self.conversation_ids = conversation_ids
        self.error = error
        self.calls: list[tuple[str, str, tuple[str, ...], dict[str, object]]] = []
        self.next_id = 1

    async def __call__(self, conversation_id: str, content: str, *, capability_refs: tuple[str, ...] = (), **kwargs):
        self.calls.append((conversation_id, content, capability_refs, kwargs))
        if self.error is not None:
            raise self.error
        if conversation_id not in self.conversation_ids:
            raise KeyError("Conversation not found")
        from app.models import Run, RunStatus

        run = Run(
            id=f"run-{self.next_id}",
            conversation_id=conversation_id,
            trigger_message_id="message-1",
            sequence=self.next_id,
            status=RunStatus.QUEUED,
        )
        self.next_id += 1
        return run


def make_store(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    return store, project, conversation


def make_schedule(store, project, conversation, *, cron="0 9 * * *", next_run_at=None, **kwargs):
    moment = datetime.now(UTC) + timedelta(hours=1)
    return store.create_schedule(
        project_id=project.id,
        conversation_id=conversation.id,
        name=kwargs.pop("name", "Daily report"),
        prompt=kwargs.pop("prompt", "Summarize yesterday"),
        cron=cron,
        timezone=kwargs.pop("timezone", "UTC"),
        next_run_at=(next_run_at or moment).isoformat(),
        **kwargs,
    )


def test_scheduler_ignores_legacy_non_web_builtin_capabilities(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    due = datetime.now(UTC) - timedelta(seconds=5)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    with store.transaction() as conn:
        conn.execute(
            "UPDATE schedules SET capability_refs_json = ? WHERE id = ?",
            ('["builtin:image-generation","builtin:web-access"]', schedule.id),
        )
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(due + timedelta(seconds=5)))

    assert asyncio.run(scheduler.tick()) == [schedule.id]
    assert starter.calls == [(conversation.id, "Summarize yesterday", ("builtin:web-access",), {})]


def test_update_schedule_can_clear_agent_mode_explicitly(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    schedule = make_schedule(
        store,
        project,
        conversation,
        capability_refs=("agent:writer",),
        agent_mode="delegate",
    )

    updated = store.update_schedule(schedule.id, agent_mode=None, clear_agent_mode=True)

    assert updated.agent_mode is None
    assert updated.capability_refs == ["agent:writer"]


def test_tick_starts_a_due_task_once_and_advances_it(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    due = datetime.now(UTC) - timedelta(seconds=5)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(due + timedelta(seconds=5)))

    assert asyncio.run(scheduler.tick()) == [schedule.id]
    assert starter.calls == [(conversation.id, "Summarize yesterday", (), {})]

    updated = store.schedule(schedule.id)
    assert updated.last_status is ScheduleRunStatus.STARTED
    assert updated.last_run_id == "run-1"
    assert updated.next_run_at > due
    assert updated.consecutive_failures == 0

    # The same tick again must not start a second Run.
    assert asyncio.run(scheduler.tick()) == []
    assert len(starter.calls) == 1


def test_tick_passes_the_task_skill_and_agent_mode_into_the_run(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    due = datetime.now(UTC) - timedelta(seconds=5)
    schedule = make_schedule(
        store,
        project,
        conversation,
        next_run_at=due,
        capability_refs=("agent:writer", WEB_RESEARCH_CAPABILITY),
        agent_mode="direct",
        skill_ref="project/daily-summary",
    )
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(due + timedelta(seconds=5)))

    assert asyncio.run(scheduler.tick()) == [schedule.id]
    assert starter.calls == [(
        conversation.id,
        "/skill project/daily-summary\nSummarize yesterday",
        ("agent:writer", WEB_RESEARCH_CAPABILITY),
        {"agent_mode": "direct"},
    )]


def test_tick_reports_a_catch_up_run_when_the_app_was_closed(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    due = now - timedelta(hours=2)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == [schedule.id]
    updated = store.schedule(schedule.id)
    assert updated.last_status is ScheduleRunStatus.MISSED
    assert updated.last_error is None


def test_occurrence_older_than_the_catch_up_window_is_skipped(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    due = now - CATCH_UP_WINDOW - timedelta(hours=1)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    assert starter.calls == []
    updated = store.schedule(schedule.id)
    assert updated.last_status is ScheduleRunStatus.SKIPPED
    assert "24 hours" in (updated.last_error or "")
    # It still advances, so the next tick has nothing to do.
    assert updated.next_run_at > now


def test_task_without_catch_up_skips_a_late_occurrence(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    due = now - timedelta(hours=1)
    schedule = make_schedule(store, project, conversation, next_run_at=due, catch_up=False)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    updated = store.schedule(schedule.id)
    assert updated.last_status is ScheduleRunStatus.SKIPPED
    assert "does not catch up" in (updated.last_error or "")


def test_occurrence_is_skipped_while_the_previous_run_is_active(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    due = now - timedelta(seconds=30)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    _message, run = store.begin_run(conversation.id, "previous round", {})
    store.mark_run(run.id, RunStatus.RUNNING)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    assert starter.calls == []
    updated = store.schedule(schedule.id)
    assert updated.last_status is ScheduleRunStatus.SKIPPED
    assert "still going" in (updated.last_error or "")

    # Once the previous Run is terminal, the next occurrence runs normally.
    store.mark_run(run.id, RunStatus.SUCCEEDED)
    later = store.schedule(schedule.id)
    assert later.next_run_at > now
    store.update_schedule(schedule.id, next_run_at=(now - timedelta(seconds=1)).isoformat())
    assert asyncio.run(scheduler.tick()) == [schedule.id]
    assert len(starter.calls) == 1


def test_start_failure_is_recorded_and_the_task_disables_itself(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now - timedelta(seconds=30))
    starter = FakeStarter({conversation.id}, error=RuntimeError("Model profile is not configured"))
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    for attempt in range(FAILURE_DISABLE_THRESHOLD):
        store.update_schedule(schedule.id, next_run_at=(now - timedelta(seconds=1)).isoformat(), enabled=True)
        assert asyncio.run(scheduler.tick()) == []
        current = store.schedule(schedule.id)
        assert current.last_status is ScheduleRunStatus.ERROR
        assert current.consecutive_failures == attempt + 1

    assert store.schedule(schedule.id).enabled is False

    # A disabled task is not due, so a stalled model profile cannot hot-loop.
    assert store.due_schedules(datetime.now(UTC).isoformat()) == []


def test_missing_chat_disables_the_task(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now - timedelta(seconds=30))
    starter = FakeStarter(conversation_ids=set())  # every conversation is gone
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    updated = store.schedule(schedule.id)
    assert updated.enabled is False
    assert updated.last_status is ScheduleRunStatus.ERROR
    assert "no longer exists" in (updated.last_error or "")


def test_stored_expression_that_cannot_be_evaluated_disables_the_task(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now - timedelta(seconds=30))
    store.conn.execute("UPDATE schedules SET cron = ? WHERE id = ?", ("0 0 31 2 *", schedule.id))
    store.conn.commit()
    scheduler = ScheduleScheduler(store, FakeStarter({conversation.id}), clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    updated = store.schedule(schedule.id)
    assert updated.enabled is False
    assert "no occurrence within 50 years" in (updated.last_error or "")


def test_unknown_time_zone_disables_the_task(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now - timedelta(seconds=30))
    store.conn.execute("UPDATE schedules SET timezone = ? WHERE id = ?", ("Mars/Olympus", schedule.id))
    store.conn.commit()
    scheduler = ScheduleScheduler(store, FakeStarter({conversation.id}), clock=FakeClock(now))

    assert asyncio.run(scheduler.tick()) == []
    assert store.schedule(schedule.id).enabled is False


def test_second_claimer_loses_the_occurrence(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now - timedelta(seconds=30))
    starter = FakeStarter({conversation.id})
    first = ScheduleScheduler(store, starter, clock=FakeClock(now))
    second = ScheduleScheduler(store, starter, clock=FakeClock(now))

    assert asyncio.run(first.tick()) == [schedule.id]
    # The second instance read the same due row before the first claim landed.
    claimed = store.claim_schedule_run(
        schedule.id,
        expected_next_run_at=schedule.next_run_at.isoformat(),
        next_run_at=schedule.next_run_at.isoformat(),
        claimed_at=now.isoformat(),
    )
    assert claimed is False
    assert asyncio.run(second.tick()) == []
    assert len(starter.calls) == 1


def test_recover_claimed_schedules_marks_interrupted_attempts(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    schedule = make_schedule(store, project, conversation, next_run_at=now)
    assert store.claim_schedule_run(
        schedule.id,
        expected_next_run_at=schedule.next_run_at.isoformat(),
        next_run_at=(now + timedelta(days=1)).isoformat(),
        claimed_at=now.isoformat(),
    )
    assert store.schedule(schedule.id).last_status is ScheduleRunStatus.STARTING

    assert store.recover_claimed_schedules() == 1
    recovered = store.schedule(schedule.id)
    assert recovered.last_status is ScheduleRunStatus.INTERRUPTED
    assert "restarted" in (recovered.last_error or "")


def test_disabled_task_is_never_due(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    make_schedule(store, project, conversation, next_run_at=datetime.now(UTC) - timedelta(hours=1), enabled=False)
    assert store.due_schedules(datetime.now(UTC).isoformat()) == []


def test_capability_refs_are_validated_and_survive_a_round_trip(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    schedule = make_schedule(
        store,
        project,
        conversation,
        capability_refs=(WEB_ACCESS_CAPABILITY, WEB_RESEARCH_CAPABILITY, "mcp:project:research", "agent:writer"),
        agent_mode="direct",
        skill_ref="project/daily-summary",
    )
    assert schedule.capability_refs == [WEB_ACCESS_CAPABILITY, WEB_RESEARCH_CAPABILITY, "mcp:project:research", "agent:writer"]
    assert schedule.agent_mode == "direct"
    assert schedule.skill_ref == "project/daily-summary"
    cleared = store.update_schedule(schedule.id, capability_refs=(), agent_mode=None, skill_ref="")
    assert cleared.capability_refs == []
    assert cleared.agent_mode is None
    assert cleared.skill_ref is None
    with pytest.raises(ValueError, match="Unsupported scheduled task capability"):
        make_schedule(store, project, conversation, capability_refs=("unknown:server",))
    with pytest.raises(ValueError, match="exactly one Agent"):
        make_schedule(store, project, store.create_conversation(project.id), capability_refs=("agent:one", "agent:two"), agent_mode="direct")


def test_time_zone_must_be_known(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    with pytest.raises(ValueError, match="Unknown time zone"):
        make_schedule(store, project, conversation, timezone="Mars/Olympus")


def test_a_project_cannot_accumulate_unbounded_tasks(tmp_path: Path):
    from app.store import MAX_SCHEDULES_PER_PROJECT

    store, project, conversation = make_store(tmp_path)
    # One task per chat, so a project fills up one chat at a time.
    for index in range(MAX_SCHEDULES_PER_PROJECT):
        make_schedule(store, project, store.create_conversation(project.id), name=f"Task {index}")

    with pytest.raises(ValueError, match="at most 50 scheduled tasks"):
        make_schedule(store, project, store.create_conversation(project.id), name="One too many")

    # Deleting one frees a slot again.
    store.delete_schedule(store.schedules(project.id)[0].id)
    assert make_schedule(store, project, store.create_conversation(project.id), name="Replacement").name == "Replacement"


def test_scheduler_loop_survives_a_failing_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store, project, conversation = make_store(tmp_path)
    clock = FakeClock(datetime.now(UTC))
    scheduler = ScheduleScheduler(
        store,
        FakeStarter({conversation.id}),
        tick_seconds=0.01,
        clock=clock,
    )
    calls = {"count": 0}
    original = scheduler.tick

    async def flaky_tick():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("boom")
        return await original()

    monkeypatch.setattr(scheduler, "tick", flaky_tick)

    async def run_briefly():
        scheduler.start()
        await asyncio.sleep(0.05)
        await scheduler.stop()

    asyncio.run(run_briefly())
    assert calls["count"] >= 2
    assert scheduler.is_running is False

def test_archiving_a_chat_pauses_its_task(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    due = datetime.now(UTC) - timedelta(seconds=5)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(due + timedelta(seconds=5)))

    store.archive_conversation(conversation.id)

    paused = store.schedule(schedule.id)
    assert paused.enabled is False
    # The occurrence was dropped, not consumed: nothing ran while it was archived.
    assert paused.next_run_at == due
    assert store.conversation_is_live(conversation.id) is False
    assert asyncio.run(scheduler.tick()) == []
    assert starter.calls == []

    # Restoring is not the same as re-enabling: the task is still off.
    store.restore_conversation(conversation.id)
    assert store.conversation_is_live(conversation.id) is True
    assert store.schedule(schedule.id).enabled is False

    store.set_schedule_enabled(schedule.id, True)
    assert asyncio.run(scheduler.tick()) == [schedule.id]
    assert starter.calls == [(conversation.id, "Summarize yesterday", (), {})]


def test_a_task_left_enabled_on_an_archived_chat_is_turned_off_by_the_tick(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    due = datetime.now(UTC) - timedelta(seconds=5)
    schedule = make_schedule(store, project, conversation, next_run_at=due)
    starter = FakeStarter({conversation.id})
    scheduler = ScheduleScheduler(store, starter, clock=FakeClock(due + timedelta(seconds=5)))
    store.archive_conversation(conversation.id)
    # Writing `enabled` directly is what the HTTP layer refuses; the tick is the
    # backstop for that and for data written before the rule existed.
    store.set_schedule_enabled(schedule.id, True)

    assert asyncio.run(scheduler.tick()) == []
    assert starter.calls == []
    updated = store.schedule(schedule.id)
    assert updated.enabled is False
    assert "archived" in (updated.last_error or "")


def test_archiving_or_removing_a_project_pauses_its_tasks(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    schedule = make_schedule(store, project, conversation)

    store.archive_project(project.id)
    assert store.schedule(schedule.id).enabled is False
    assert store.conversation_is_live(conversation.id) is False

    store.restore_project(project.id)
    assert store.conversation_is_live(conversation.id) is True

    store.remove_project(project.id)
    assert store.conversation_is_live(conversation.id) is False
    store.restore_project_to_list(project.id)
    assert store.conversation_is_live(conversation.id) is True


def test_deleting_a_chat_or_a_project_takes_its_tasks_with_it(tmp_path: Path):
    store, project, conversation = make_store(tmp_path)
    make_schedule(store, project, conversation)

    store.delete_conversation(conversation.id)
    assert store.schedules() == []

    second_workspace = tmp_path / "second"
    second_workspace.mkdir()
    second_project = store.open_project(str(second_workspace))
    for name in ("Second task", "Third task"):
        make_schedule(store, second_project, store.create_conversation(second_project.id), name=name)
    assert len(store.schedules()) == 2

    store.delete_project(second_project.id)
    # A task whose chat is gone has nowhere to run, so it does not outlive it.
    assert store.schedules() == []
