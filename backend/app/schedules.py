"""Scheduled tasks: cron parsing, next-run computation and the unattended Run loop.

Design of record: `docs/HyperAgent-定时任务设计说明.md` (readable) and
`docs/HyperAgent-定时任务-调研证据.md` (the evidence behind each rule). The rules this
module implements, in one place:

- Five cron fields `minute hour day-of-month month day-of-week`, three-letter names
  allowed, Sunday is `0` or `7`, day-of-month and day-of-week are ORed when both are
  restricted. Seconds, `L`, `W`, `#`, `?` and `@macros` are rejected with a message
  that says so.
- Occurrences are computed as wall-clock times in the task's own time zone and
  returned as UTC instants. A wall-clock time skipped by a DST spring-forward is
  carried to the next valid instant, and a repeated autumn wall-clock time fires only
  once — both fall out of `zoneinfo`'s fold handling, and both are pinned by tests.
- On every tick a due task is claimed with one conditional update, so two Runtime
  instances on the same database can never start the same occurrence. Missed
  occurrences are never replayed as a backlog: at most the most recent one runs, and
  only when it is inside `CATCH_UP_WINDOW`.
- If the previous Run of the same task is still going, the occurrence is skipped
  rather than queued, and the reason is recorded on the task.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .product import LOGGER_NAME

if TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    from .models import Run, Schedule
    from .store import Store

logger = logging.getLogger(f"{LOGGER_NAME}.schedules")


def scheduled_explicit_agent(prompt: str, capability_refs: tuple[str, ...], agent_mode: str | None) -> str | None:
    """Resolve an @Agent mention in a delegated schedule prompt to an explicit Agent."""

    if agent_mode != "delegate":
        return None
    selected_agents = [reference.removeprefix("agent:") for reference in capability_refs if reference.startswith("agent:")]
    for name in selected_agents:
        escaped_name = re.escape(name)
        if re.search(rf"(?:^|\s)@{escaped_name}(?=$|\s|[.,!?，。！？])", prompt, re.IGNORECASE):
            return name
    return None

MINUTE, HOUR, DAY_OF_MONTH, MONTH, DAY_OF_WEEK = range(5)
# Day of week accepts 0-7: both 0 and 7 mean Sunday, normalized after parsing.
FIELD_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
FIELD_NAMES = ("minute", "hour", "day of month", "month", "day of week")
FIELD_HINTS = {DAY_OF_WEEK: "0 to 7, where both 0 and 7 mean Sunday"}

MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
WEEKDAY_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

# How far ahead we are willing to look for the next occurrence. 50 years is what
# croniter uses; it is long enough that only a genuinely impossible expression (for
# example 31 February) can exhaust it.
MAX_SEARCH_DAYS = 366 * 50 + 13

# A missed occurrence older than this is dropped instead of run late.
CATCH_UP_WINDOW = timedelta(hours=24)
# How late an occurrence may start and still be called on time.
ON_TIME_TOLERANCE = timedelta(minutes=5)

# Consecutive start failures after which a task disables itself.
FAILURE_DISABLE_THRESHOLD = 3

DEFAULT_TICK_SECONDS = 30.0


def scheduled_run_prompt(prompt: str, skill_ref: str | None) -> str:
    """Apply the task's selected Skill using the same slash-command path as chat."""

    return f"/skill {skill_ref}\n{prompt}" if skill_ref else prompt

_UNSUPPORTED_SYNTAX = {
    "L": "Quartz/Cloudflare 'L' (last day)",
    "W": "Quartz 'W' (nearest weekday)",
    "#": "Quartz '#' (nth weekday of the month)",
    "?": "Quartz '?' (no specific value)",
}
_MACRO_HINT = "Macros such as @daily are not supported; write the five fields instead"


def _field_int(text: str, kind: int) -> int:
    stripped = text.strip()
    if not stripped.isdigit():
        raise ValueError(f"{FIELD_NAMES[kind]}: '{stripped}' is not a number")
    return int(stripped)


def _substitute_names(field: str, kind: int) -> str:
    names = {MONTH: MONTH_NAMES, DAY_OF_WEEK: WEEKDAY_NAMES}.get(kind)
    if names is None:
        return field
    substituted: list[str] = []
    for part in field.replace("-", " - ").replace(",", " , ").split():
        if part in {"-", ","}:
            substituted.append(part)
            continue
        key = part.lower()
        if key in names:
            substituted.append(str(names[key]))
        elif key.isdigit() or part == "*":
            substituted.append(part)
        else:
            supported = ", ".join(name.upper() for name in names)
            raise ValueError(f"{FIELD_NAMES[kind]}: '{part}' is not supported ({supported})")
    return "".join(substituted)


def _parse_field(field: str, kind: int) -> tuple[int, ...]:
    low, high = FIELD_BOUNDS[kind]
    text_field = _substitute_names(field.strip(), kind)
    values: set[int] = set()
    for part in text_field.split(","):
        text = part.strip()
        if not text:
            raise ValueError(f"{FIELD_NAMES[kind]}: empty value")
        head, separator, step_text = text.partition("/")
        step = 1
        if separator:
            if not step_text.strip().isdigit() or int(step_text) < 1:
                raise ValueError(f"{FIELD_NAMES[kind]}: '{step_text.strip()}' is not a valid step")
            step = int(step_text)
        head = head.strip()
        if head == "*":
            start, end = low, high
        elif "-" in head:
            start_text, _, end_text = head.partition("-")
            start, end = _field_int(start_text, kind), _field_int(end_text, kind)
        else:
            start = _field_int(head, kind)
            # `N/step` without a range counts from N to the end of the field.
            end = high if step > 1 else start
        if start < low or end > high or start > end:
            raise ValueError(
                f"{FIELD_NAMES[kind]}: must be between {FIELD_HINTS.get(kind, f'{low} and {high}')}"
            )
        values.update(range(start, end + 1, step))
    if kind == DAY_OF_WEEK and 7 in values:
        # Sunday is both 0 and 7 in cron; keep one internal spelling.
        values.discard(7)
        values.add(0)
    return tuple(sorted(values))


def _cron_weekday(python_weekday: int) -> int:
    """Python counts Monday as 0; cron counts Sunday as 0."""

    return (python_weekday + 1) % 7


def _reject_unsupported_syntax(expression: str, fields: list[str]) -> None:
    if expression.startswith("@"):
        raise ValueError(_MACRO_HINT)
    if "=" in expression:
        raise ValueError("A cron expression cannot carry a time zone prefix; set the task time zone instead")
    if len(fields) in {6, 7}:
        raise ValueError(
            "A cron expression must have 5 fields (minute hour day-of-month month day-of-week); "
            "seconds and years are not supported"
        )
    if len(fields) != 5:
        raise ValueError("A cron expression must have exactly 5 fields: minute hour day-of-month month day-of-week")
    for kind, field in enumerate(fields):
        for symbol, description in _UNSUPPORTED_SYNTAX.items():
            if symbol in field:
                raise ValueError(f"{FIELD_NAMES[kind]}: {description} is not supported")


class CronExpression:
    """One five-field cron expression, evaluated in a task's own time zone."""

    __slots__ = (
        "expression",
        "_minutes",
        "_hours",
        "_days",
        "_months",
        "_weekdays",
        "_day_restricted",
        "_weekday_restricted",
    )

    def __init__(self, expression: str) -> None:
        self.expression = (expression or "").strip()
        fields = self.expression.split()
        _reject_unsupported_syntax(self.expression, fields)
        self._minutes = _parse_field(fields[MINUTE], MINUTE)
        self._hours = _parse_field(fields[HOUR], HOUR)
        self._days = _parse_field(fields[DAY_OF_MONTH], DAY_OF_MONTH)
        self._months = _parse_field(fields[MONTH], MONTH)
        self._weekdays = _parse_field(fields[DAY_OF_WEEK], DAY_OF_WEEK)
        self._day_restricted = fields[DAY_OF_MONTH].strip() != "*"
        self._weekday_restricted = fields[DAY_OF_WEEK].strip() != "*"

    def __repr__(self) -> str:  # pragma: no cover - diagnostic only
        return f"CronExpression({self.expression!r})"

    def day_matches(self, day: datetime) -> bool:
        """Whether the month / day-of-month / day-of-week fields accept this date."""

        if day.month not in self._months:
            return False
        if not self._day_restricted and not self._weekday_restricted:
            return True
        day_matches = day.day in self._days
        weekday_matches = _cron_weekday(day.weekday()) in self._weekdays
        if self._day_restricted and self._weekday_restricted:
            # POSIX: when both day fields are restricted, either one may match.
            return day_matches or weekday_matches
        return day_matches if self._day_restricted else weekday_matches

    def matches(self, wall_clock: datetime) -> bool:
        return (
            wall_clock.minute in self._minutes
            and wall_clock.hour in self._hours
            and self.day_matches(wall_clock)
        )

    def next_after(self, after: datetime, zone: ZoneInfo) -> datetime:
        """First occurrence strictly after `after`, returned as a UTC instant.

        An occurrence is identified by its wall-clock time and compared by instant:
        a wall-clock time skipped by a spring-forward maps to the instant the gap
        pushes it to (02:30 becomes 03:30 that day), and an autumn wall-clock time
        that happens twice maps to the first of the two, so it fires once.
        """

        start_utc = after if after.tzinfo else after.replace(tzinfo=UTC)
        local_start = start_utc.astimezone(zone)
        day_start = local_start.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        for offset in range(MAX_SEARCH_DAYS):
            day = day_start + timedelta(days=offset)
            if not self.day_matches(day):
                continue
            for hour in self._hours:
                for minute in self._minutes:
                    instant = day.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0).astimezone(UTC)
                    if instant > start_utc:
                        return instant
        raise ValueError(f"'{self.expression}' has no occurrence within 50 years")


def parse_cron(expression: str, zone: ZoneInfo, *, after: datetime | None = None) -> datetime:
    """Validate an expression at save time and return its next occurrence."""

    parsed = CronExpression(expression)
    return parsed.next_after(after or datetime.now(UTC), zone)


StartRun = Callable[..., Awaitable["Run"]]


class ScheduleScheduler:
    """Starts due tasks as ordinary Runs inside the conversation each task owns."""

    def __init__(
        self,
        store: "Store",
        start_run: StartRun,
        *,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._start_run = start_run
        self._tick_seconds = tick_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Recover interrupted claims and start the loop; safe to call twice."""

        if self.is_running:
            return
        self._store.recover_claimed_schedules()
        self._task = asyncio.create_task(self._loop(), name="schedule-scheduler")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None or task.done():
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A scheduler bug must never take the Runtime down with it.
                logger.exception("Scheduled task tick failed")
            await asyncio.sleep(self._tick_seconds)

    async def tick(self) -> list[str]:
        """Start every task that is due now; returns the ids it started."""

        now = self._clock()
        started: list[str] = []
        for schedule in self._store.due_schedules(now.isoformat()):
            if not self._store.conversation_is_live(schedule.conversation_id):
                # Archiving a chat pauses its tasks, so this catches the data written
                # before that rule existed (or by a client that ignored it): the
                # occurrence is dropped rather than consumed, and the task stops.
                self._disable(schedule.id, "The chat this task runs in is archived, so the task was turned off.")
                continue
            try:
                zone = ZoneInfo(schedule.timezone)
                next_run_at = CronExpression(schedule.cron).next_after(now, zone)
            except (ValueError, KeyError) as exc:
                # A stored expression or time zone that cannot be evaluated will never
                # recover on its own, so stop the task and leave the reason on it.
                self._disable(schedule.id, f"Unable to evaluate this task: {exc}")
                continue
            if not self._store.claim_schedule_run(
                schedule.id,
                expected_next_run_at=schedule.next_run_at.isoformat(),
                next_run_at=next_run_at.isoformat(),
                claimed_at=now.isoformat(),
            ):
                # Another Runtime instance claimed this occurrence first.
                continue
            started.extend(await self._run_claimed(schedule, now))
        return started

    async def _run_claimed(self, schedule: "Schedule", now: datetime) -> list[str]:
        """Decide what one claimed occurrence does, and record the outcome."""

        lateness = now - schedule.next_run_at
        if lateness > CATCH_UP_WINDOW:
            self._record(
                schedule.id,
                status="skipped",
                error="Missed while the app was not running, and more than 24 hours have passed since then.",
            )
            logger.info("Scheduled task %s skipped: %.1fh late", schedule.id, lateness.total_seconds() / 3600)
            return []
        if not schedule.catch_up and lateness > ON_TIME_TOLERANCE:
            self._record(
                schedule.id,
                status="skipped",
                error="Missed while the app was not running; this task does not catch up.",
            )
            return []
        if self._store.active_run_for_conversation(schedule.conversation_id) is not None:
            self._record(
                schedule.id,
                status="skipped",
                error="The previous Run of this task was still going, so this occurrence was skipped.",
            )
            logger.info("Scheduled task %s skipped: previous Run still active", schedule.id)
            return []
        status = "missed" if lateness > ON_TIME_TOLERANCE else "started"
        explicit_agent = scheduled_explicit_agent(schedule.prompt, tuple(schedule.capability_refs), schedule.agent_mode)
        try:
            run = await self._start_run(
                schedule.conversation_id,
                scheduled_run_prompt(schedule.prompt, schedule.skill_ref),
                capability_refs=tuple(schedule.capability_refs),
                **({"agent_mode": schedule.agent_mode} if schedule.agent_mode is not None else {}),
                **({"explicit_agent": explicit_agent} if explicit_agent is not None else {}),
            )
        except KeyError as exc:
            self._disable(schedule.id, f"The chat this task runs in no longer exists: {exc}")
            return []
        except Exception as exc:
            logger.warning("Scheduled task %s failed to start: %s", schedule.id, exc)
            updated = self._record(schedule.id, status="error", error=str(exc))
            if updated is not None and updated.consecutive_failures >= FAILURE_DISABLE_THRESHOLD:
                self._store.set_schedule_enabled(schedule.id, False)
                logger.warning(
                    "Scheduled task %s disabled after %d consecutive failures",
                    schedule.id,
                    updated.consecutive_failures,
                )
            return []
        self._record(schedule.id, status=status, run_id=run.id, error=None)
        logger.info(
            "Scheduled task %s started run %s (%s)",
            schedule.id,
            run.id,
            "catch-up" if status == "missed" else "on time",
        )
        return [schedule.id]

    def _record(self, schedule_id: str, *, status: str, error: str | None, run_id: str | None = None):
        try:
            return self._store.complete_schedule_run(schedule_id, run_id=run_id, status=status, error=error)
        except KeyError:
            # The task was deleted while this tick was working on it.
            logger.info("Scheduled task %s disappeared before its outcome was recorded", schedule_id)
            return None

    def _disable(self, schedule_id: str, reason: str) -> None:
        self._record(schedule_id, status="error", error=reason)
        try:
            self._store.set_schedule_enabled(schedule_id, False)
        except KeyError:
            return
        logger.warning("Scheduled task %s disabled: %s", schedule_id, reason)
