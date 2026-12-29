"""Plans irrigation, free of Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any


@dataclass
class Program:
    """Zones that are watered on certain days from a certain time.

    Each zone is a mapping with "entity_id", "minutes" and "order". Zones with the same
    order run together.
    """

    id: str
    name: str
    start: str
    days: list[int]
    zones: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)

    def steps(self, known: Iterable[str]) -> list[dict[str, int]]:
        """Return the seconds for each zone, step by step. Removed zones are left out."""
        known = {*known}
        steps: dict[int, dict[str, int]] = {}
        for zone in self.zones:
            if zone["entity_id"] in known and zone["minutes"] > 0:
                step = steps.setdefault(zone["order"], {})
                step[zone["entity_id"]] = round(zone["minutes"] * 60)
        return [steps[order] for order in sorted(steps)]

    def at(self, day: date, now: datetime) -> datetime:
        """Return when the program starts on a day, in the time zone of now."""
        return datetime.combine(day, time.fromisoformat(self.start), now.tzinfo)


def skip_key(program_id: str, day: date) -> str:
    """Return how a single skipped start is remembered."""
    return f"{program_id}|{day.isoformat()}"


def find_due(
    programs: Iterable[Program], since: datetime, now: datetime
) -> list[tuple[Program, datetime]]:
    """Return the starts after one moment up to another, at most a day back."""
    since = max(since, now - timedelta(days=1))
    found = []
    for program in programs:
        for back in (1, 0):
            day = now.date() - timedelta(days=back)
            at = program.at(day, now)
            if day.weekday() in program.days and since < at <= now:
                found.append((program, at))
    return sorted(found, key=lambda item: item[1])


def find_next(
    programs: Iterable[Program], skipped: Iterable[str], now: datetime
) -> tuple[Program, datetime] | None:
    """Return the next start that is not skipped."""
    skipped = {*skipped}
    found = []
    for program in programs:
        for ahead in range(15):
            day = now.date() + timedelta(days=ahead)
            at = program.at(day, now)
            if (
                day.weekday() in program.days
                and at > now
                and skip_key(program.id, day) not in skipped
            ):
                found.append((program, at))
                break
    return min(found, key=lambda item: item[1], default=None)


@dataclass
class Run:
    """A program that is being carried out."""

    program: str
    name: str
    steps: list[dict[str, int]]
    started: str
    step_started: str
    step: int = 0
    manual: bool = False
    # It already rained when the user started this by hand.
    rained: bool = False
    litres: float = 0.0
    # Zones of the current step that the user closed.
    closed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)

    @property
    def _left(self) -> dict[str, int]:
        return {k: v for k, v in self.steps[self.step].items() if k not in self.closed}

    @property
    def step_ends(self) -> datetime:
        """Return when the last zone of the step is done."""
        seconds = max(self._left.values(), default=0)
        return datetime.fromisoformat(self.step_started) + timedelta(seconds=seconds)

    @property
    def ends(self) -> datetime:
        """Return when the last step is done."""
        later = sum(max(step.values()) for step in self.steps[self.step + 1 :])
        return self.step_ends + timedelta(seconds=later)

    def skip_step(self, now: datetime) -> bool:
        """Go to the next step. Return whether there was none."""
        if self.step + 1 >= len(self.steps):
            return True
        self.step += 1
        self.step_started = now.isoformat()
        self.closed = []
        return False

    def advance(self, now: datetime) -> bool:
        """Follow the clock. Return whether everything is done."""
        while not self._left or self.step_ends <= now:
            if self.skip_step(min(self.step_ends, now) if self._left else now):
                return True
        return False

    def wanted(self, now: datetime) -> set[str]:
        """Return the zones that should be open."""
        passed = (now - datetime.fromisoformat(self.step_started)).total_seconds()
        return {zone for zone, seconds in self._left.items() if passed < seconds}


def put_first(steps: list[dict[str, int]], waiting: list[str]) -> list[dict[str, int]]:
    """Begin with the steps of zones that are waiting for water, in their order."""

    def place(step: dict[str, int]) -> int:
        places = [waiting.index(zone) for zone in step if zone in waiting]
        return min(places, default=len(waiting))

    return sorted(steps, key=place)


def still_waiting(
    waiting: list[str], run: Run, now: datetime, reason: str
) -> list[str]:
    """Return the zones that wait for water after a run has ended.

    A zone that got a part of its water goes to the end. Otherwise one that needs more
    than there ever is would keep the others dry.
    """
    is_done = reason == "done"
    later = [] if is_done else [z for step in run.steps[run.step + 1 :] for z in step]
    partly = [] if is_done else sorted(run.wanted(now))
    missed = [*later, *(zone for zone in partly if zone not in later)]
    served = {zone for step in run.steps for zone in step} - {*missed}
    if reason != "water":
        return [zone for zone in waiting if zone not in served]
    left = [zone for zone in waiting if zone not in served and zone not in missed]
    return left + missed


def rain_within(
    forecast: Iterable[Mapping[str, Any]], now: datetime, hours: float, length: float
) -> float | None:
    """Return the forecast rain of the next hours, or None if the amount is missing.

    An entry that lies only partly in the window counts by its share. The length in
    hours is used where the next entry does not tell it.
    """
    until = now + timedelta(hours=hours)
    entries = sorted(
        (datetime.fromisoformat(item["datetime"]), item.get("precipitation"))
        for item in forecast
        if item.get("precipitation") is not None
    )
    if not entries:
        return None
    total = 0.0
    for index, (start, amount) in enumerate(entries):
        end = start + timedelta(hours=length)
        if index + 1 < len(entries):
            end = min(end, entries[index + 1][0])
        shared = (min(end, until) - max(start, now)).total_seconds()
        if shared > 0:
            total += amount * shared / (end - start).total_seconds()
    return total
