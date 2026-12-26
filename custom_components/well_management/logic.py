"""Pump decisions, free of Home Assistant so that every rule can be tested alone.

The caller passes what it currently sees and gets back a decision. Time is always an
input. All levels are metres of water column, flows are l/min, durations are seconds.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, fields
from datetime import datetime, time, timedelta
from enum import StrEnum
from typing import Any

DAY = timedelta(hours=24)
SAMPLE_BUCKET = timedelta(minutes=5)
COMMAND_RETRY = timedelta(seconds=60)
COMMAND_ATTEMPTS = 3


class Strategy(StrEnum):
    """How the start and stop levels are found."""

    FIXED = "fixed"
    ADAPTIVE = "adaptive"
    TIMED = "timed"


class Mode(StrEnum):
    """How eagerly the reservoir is filled."""

    ECONOMY = "economy"
    NORMAL = "normal"
    MAXIMUM = "maximum"


class Control(StrEnum):
    """What the integration may do."""

    OFF = "off"
    MONITOR = "monitor"
    ACTIVE = "active"


class ReservoirState(StrEnum):
    """What the reservoir sensors say."""

    FULL = "full"
    PARTIAL = "partial"
    EMPTY = "empty"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


class Status(StrEnum):
    """Why the pump is in its current state."""

    DISABLED = "disabled"
    SWITCH_UNAVAILABLE = "switch_unavailable"
    FAULT = "fault"
    SENSOR_UNAVAILABLE = "sensor_unavailable"
    FLOAT_CONFLICT = "float_conflict"
    LEVEL_LOW = "level_low"
    REST_PERIOD = "rest_period"
    RESERVOIR_FULL = "reservoir_full"
    NO_RESERVOIR = "no_reservoir"
    PUMPING = "pumping"
    MAX_RUN = "max_run"
    TIMED_REST = "timed_rest"
    RETRY_WAIT = "retry_wait"
    MIN_OFF = "min_off"
    START_LIMIT = "start_limit"
    ECONOMY_WAIT = "economy_wait"
    WELL_TOO_LOW = "well_too_low"
    WELL_RECOVERING = "well_recovering"
    CONFIRMING_LEVEL = "confirming_level"
    STARTING = "starting"


class Fault(StrEnum):
    """Problems that keep the pump off until the user resets them."""

    NO_FLOW = "no_flow"
    LEVEL_STALE = "level_stale"
    STOP_FAILED = "stop_failed"


PROBLEM_STATUSES = {
    Status.FAULT,
    Status.SWITCH_UNAVAILABLE,
    Status.SENSOR_UNAVAILABLE,
    Status.FLOAT_CONFLICT,
    Status.RETRY_WAIT,
}


@dataclass
class Settings:
    """Everything the user can tune for one well."""

    strategy: Strategy = Strategy.ADAPTIVE
    control: Control = Control.MONITOR
    mode: Mode = Mode.NORMAL
    start_level: float = 0.0
    start_offset: float = 0.5
    stop_level: float = 0.0
    min_spread: float = 0.5
    economy_reserve: float = 0.0
    # Equal times mean that there is no rest period.
    rest_start: time = time(0)
    rest_end: time = time(0)
    timed_run: float = 600
    timed_rest: float = 3600
    start_delay: float = 60
    min_off: float = 600
    max_starts_per_hour: int = 4
    max_run: float = 21600
    no_flow_delay: float = 120
    level_stale: float = 1800
    retries: int = 3
    retry_wait: float = 1800
    full_stop_timeout: float = 900
    sensor_grace: float = 60
    min_flow: float = 0.1
    min_power: float = 50

    @property
    def uses_level(self) -> bool:
        """Return whether the pump may only run with a known level."""
        return self.strategy is not Strategy.TIMED


@dataclass(frozen=True)
class Inputs:
    """What is seen at one moment. None means unknown or not configured."""

    now: datetime
    switch_on: bool | None = None
    level: float | None = None
    level_reported: datetime | None = None
    flow: float | None = None
    power: float | None = None
    # None: this well fills no reservoir.
    reservoir: ReservoirState | None = None
    stored: float | None = None
    # None: no economy condition is configured.
    economy_allowed: bool | None = None


@dataclass(frozen=True)
class Decision:
    """The outcome of one evaluation."""

    status: Status
    # The state the pump should have; None leaves it as it is.
    want: bool | None = None
    # The command to send now, if any.
    command: bool | None = None
    until: datetime | None = None


@dataclass
class State:
    """Memory between evaluations. It is stored across restarts."""

    fault: Fault | None = None
    failures: int = 0
    run_failed: bool = False
    retry_at: datetime | None = None
    switch_on: bool | None = None
    on_since: datetime | None = None
    off_since: datetime | None = None
    flow_seen: datetime | None = None
    full_since: datetime | None = None
    above_since: datetime | None = None
    missing_since: datetime | None = None
    commanded: bool | None = None
    commanded_at: datetime | None = None
    attempts: int = 0
    starts: list[datetime] = field(default_factory=list)
    samples: deque[tuple[datetime, float]] = field(default_factory=deque)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        result: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if item.name == "samples":
                value = [[when.isoformat(), level] for when, level in value]
            elif item.name == "starts":
                value = [when.isoformat() for when in value]
            elif isinstance(value, datetime):
                value = value.isoformat()
            result[item.name] = value
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> State:
        """Restore a copy made by as_dict."""
        state = cls()
        parse = datetime.fromisoformat
        for item in fields(cls):
            if (value := data.get(item.name)) is None:
                continue
            if item.name == "samples":
                value = deque((parse(when), float(level)) for when, level in value)
            elif item.name == "starts":
                value = [parse(when) for when in value]
            elif item.name == "fault":
                value = Fault(value)
            elif isinstance(value, str):
                value = parse(value)
            setattr(state, item.name, value)
        return state


def in_window(now: time, start: time, end: time) -> bool:
    """Return whether a time is in a daily window, which may cross midnight."""
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


class WellLogic:
    """Decides when the pump of one well may run."""

    def __init__(self, settings: Settings, state: State | None = None) -> None:
        """Set up the logic."""
        self.settings = settings
        self.state = state or State()

    # --- Derived values -------------------------------------------------------

    @property
    def max_level(self) -> float | None:
        """Return the highest level of the last 24 hours."""
        return max((level for _, level in self.state.samples), default=None)

    @property
    def start_level(self) -> float | None:
        """Return the level above which the pump may start."""
        cfg = self.settings
        if cfg.strategy is Strategy.TIMED:
            return None
        lowest = cfg.stop_level + cfg.min_spread
        if cfg.mode is Mode.MAXIMUM:
            # Water flows into a well faster while its level is low.
            return lowest
        if cfg.strategy is Strategy.FIXED:
            return max(cfg.start_level, lowest)
        if (highest := self.max_level) is None:
            return None
        return max(highest - cfg.start_offset, lowest)

    def is_pumping(self, seen: Inputs) -> bool | None:
        """Return whether water is moved, or None when nothing measures it."""
        if seen.flow is not None:
            return seen.flow >= self.settings.min_flow
        if seen.power is not None:
            return seen.power >= self.settings.min_power
        return None

    def reset(self) -> None:
        """Forget faults and failed attempts."""
        state = self.state
        state.fault = state.retry_at = None
        state.failures = state.attempts = 0
        state.run_failed = False
        state.commanded = state.commanded_at = None

    # --- Evaluation -----------------------------------------------------------

    def evaluate(self, seen: Inputs) -> Decision:
        """Apply the rules to what is seen now."""
        self._observe(seen)
        if self.settings.control is Control.OFF:
            self.state.commanded = None
            return Decision(Status.DISABLED)
        if seen.switch_on is None:
            return Decision(Status.SWITCH_UNAVAILABLE)
        if self.settings.control is Control.ACTIVE:
            self._check_stopped(seen)
        status, want, until = self._decide(seen)
        command = None
        if self.settings.control is Control.ACTIVE:
            command = self._command(seen, want)
            if self.state.fault and status is not Status.FAULT:
                status = Status.FAULT
        return Decision(status, want, command, until)

    def _observe(self, seen: Inputs) -> None:
        state, now = self.state, seen.now
        if seen.switch_on is not None and seen.switch_on != state.switch_on:
            if seen.switch_on:
                state.on_since = state.flow_seen = now
                state.run_failed = False
                state.starts.append(now)
            elif state.switch_on:
                state.off_since = now
                ran = now - (state.on_since or now)
                if not state.run_failed and ran >= self._seconds("no_flow_delay"):
                    state.failures = 0
            state.switch_on = seen.switch_on
        state.starts = [t for t in state.starts if now - t < timedelta(hours=1)]

        # A closed inlet valve stops the flow, which is no sign of a dry well.
        if self.is_pumping(seen) or seen.reservoir is ReservoirState.FULL:
            state.flow_seen = now

        if seen.reservoir is ReservoirState.FULL:
            state.full_since = state.full_since or now
        else:
            state.full_since = None

        if seen.level is not None:
            if state.samples and now - state.samples[-1][0] < SAMPLE_BUCKET:
                when, level = state.samples[-1]
                state.samples[-1] = (when, max(level, seen.level))
            else:
                state.samples.append((now, seen.level))
        while state.samples and now - state.samples[0][0] > DAY:
            state.samples.popleft()

        start = self.start_level
        if seen.level is None or start is None or seen.level < start:
            state.above_since = None
        else:
            state.above_since = state.above_since or now

    def _seconds(self, name: str) -> timedelta:
        return timedelta(seconds=getattr(self.settings, name))

    def _level_is_stale(self, seen: Inputs) -> bool:
        """Return whether the level stopped reporting while the pump runs.

        A resting well may keep the same level for hours, so this is checked only
        while pumping, when the level has to change.
        """
        cfg, state = self.settings, self.state
        if not (cfg.uses_level and cfg.level_stale and seen.level_reported):
            return False
        since = max(seen.level_reported, state.on_since or seen.level_reported)
        return seen.now - since >= self._seconds("level_stale")

    def _fail_run(self, now: datetime, fault: Fault) -> None:
        """Count one failed run, once, and lock the pump after too many."""
        state = self.state
        if state.run_failed:
            return
        state.run_failed = True
        state.failures += 1
        state.retry_at = now + self._seconds("retry_wait")
        if state.failures > self.settings.retries:
            state.fault = fault

    def _sensors_missing(self, seen: Inputs) -> bool:
        return (self.settings.uses_level and seen.level is None) or (
            seen.reservoir is ReservoirState.UNKNOWN
        )

    def _decide(self, seen: Inputs) -> tuple[Status, bool | None, datetime | None]:
        cfg, state, now = self.settings, self.state, seen.now
        running = seen.switch_on

        if running and seen.reservoir is not ReservoirState.FULL:
            quiet = now - (state.flow_seen or now)
            if seen.flow is not None and quiet >= self._seconds("no_flow_delay"):
                self._fail_run(now, Fault.NO_FLOW)
        if running and self._level_is_stale(seen):
            self._fail_run(now, Fault.LEVEL_STALE)

        if state.fault:
            return Status.FAULT, False, None

        if self._sensors_missing(seen):
            state.missing_since = state.missing_since or now
            until = state.missing_since + self._seconds("sensor_grace")
            if running and now < until:
                return Status.SENSOR_UNAVAILABLE, None, until
            return Status.SENSOR_UNAVAILABLE, False, None
        state.missing_since = None

        if seen.reservoir is ReservoirState.CONFLICT:
            return Status.FLOAT_CONFLICT, False, None
        if cfg.uses_level and seen.level < cfg.stop_level:
            return Status.LEVEL_LOW, False, None
        if in_window(now.time(), cfg.rest_start, cfg.rest_end):
            end = now.replace(
                hour=cfg.rest_end.hour,
                minute=cfg.rest_end.minute,
                second=cfg.rest_end.second,
                microsecond=0,
            )
            if end <= now:
                end += timedelta(days=1)
            return Status.REST_PERIOD, False, end
        if seen.reservoir is ReservoirState.FULL:
            # Let the inlet valve close and the pump stop by itself first.
            until = (state.full_since or now) + self._seconds("full_stop_timeout")
            if running and self.is_pumping(seen) and now < until:
                return Status.RESERVOIR_FULL, None, until
            return Status.RESERVOIR_FULL, False, None
        waiting = state.retry_at is not None and now < state.retry_at
        if waiting or (running and state.run_failed):
            return Status.RETRY_WAIT, False, state.retry_at
        if running:
            return self._decide_running(now)
        return self._decide_stopped(seen)

    def _decide_running(
        self, now: datetime
    ) -> tuple[Status, bool | None, datetime | None]:
        cfg, state = self.settings, self.state
        ran = now - (state.on_since or now)
        if cfg.strategy is Strategy.TIMED and ran >= self._seconds("timed_run"):
            return Status.TIMED_REST, False, None
        if cfg.max_run and ran >= self._seconds("max_run"):
            return Status.MAX_RUN, False, None
        return Status.PUMPING, True, None

    def _decide_stopped(
        self, seen: Inputs
    ) -> tuple[Status, bool | None, datetime | None]:
        cfg, state, now = self.settings, self.state, seen.now
        if seen.reservoir is None:
            return Status.NO_RESERVOIR, False, None
        if state.off_since:
            if cfg.strategy is Strategy.TIMED:
                until = state.off_since + self._seconds("timed_rest")
                if now < until:
                    return Status.TIMED_REST, False, until
            until = state.off_since + self._seconds("min_off")
            if now < until:
                return Status.MIN_OFF, False, until
        if 0 < cfg.max_starts_per_hour <= len(state.starts):
            until = state.starts[-cfg.max_starts_per_hour] + timedelta(hours=1)
            return Status.START_LIMIT, False, until
        if cfg.mode is Mode.ECONOMY and (
            seen.economy_allowed is False
            or (
                seen.reservoir is not ReservoirState.EMPTY
                and cfg.economy_reserve
                and seen.stored is not None
                and seen.stored >= cfg.economy_reserve
            )
        ):
            return Status.ECONOMY_WAIT, False, None
        if cfg.uses_level:
            start, highest = self.start_level, self.max_level
            if (
                cfg.strategy is Strategy.ADAPTIVE
                and highest is not None
                and start > highest
            ):
                return Status.WELL_TOO_LOW, False, None
            if state.above_since is None:
                return Status.WELL_RECOVERING, False, None
            until = state.above_since + self._seconds("start_delay")
            if now < until:
                return Status.CONFIRMING_LEVEL, False, until
        return Status.STARTING, True, None

    # --- Commands -------------------------------------------------------------

    def _check_stopped(self, seen: Inputs) -> None:
        """Notice a pump that keeps working although it was told to stop."""
        state = self.state
        if state.commanded is not False:
            return
        if not seen.switch_on and not self.is_pumping(seen):
            state.attempts = 0
        elif state.attempts >= COMMAND_ATTEMPTS and (
            seen.now - state.commanded_at >= COMMAND_RETRY
        ):
            state.fault = Fault.STOP_FAILED

    def _command(self, seen: Inputs, want: bool | None) -> bool | None:
        state, now = self.state, seen.now
        if want is None:
            return None
        if want == seen.switch_on:
            if want:
                state.commanded, state.attempts = True, 0
                return None
            # The switch says off. Repeat the command if our own stop had no effect.
            if state.commanded is not False or not self.is_pumping(seen):
                return None
        if state.commanded is want and now - state.commanded_at < COMMAND_RETRY:
            return None
        state.attempts = state.attempts + 1 if state.commanded is want else 1
        state.commanded, state.commanded_at = want, now
        return want
