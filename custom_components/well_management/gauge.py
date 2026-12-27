"""Judges level sensors and floats, free of Home Assistant.

A place (well or reservoir) can have a numeric sensor, a low float and a high float in
any combination. This module finds out when they contradict each other and, if it can,
which one is the suspect. It never discards a sensor on its own; only the user does.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

CONFIRM = timedelta(minutes=2)
JUMP_WINDOW = timedelta(seconds=60)
JUMP_SHARE = 0.5
STEADY_SHARE = 0.1


class Signal(StrEnum):
    """The sensors of one place."""

    LEVEL = "level"
    LOW = "low"
    HIGH = "high"


class Side(StrEnum):
    """Which float state a number would be impossible with."""

    LOW = "low"
    HIGH = "high"


@dataclass(frozen=True)
class Reading:
    """What can be used after the check. None means not available."""

    level: float | None = None
    # True: the water is below the low float.
    low: bool | None = None
    # True: the water has reached the high float.
    high: bool | None = None


def judge(
    side: Side | None,
    low: bool | None,
    high: bool | None,
    stuck: Signal | None = None,
) -> tuple[Signal, ...]:
    """Return the suspects of a contradiction, or nothing when all fits together."""
    if stuck:
        return (stuck,)
    if high and low:
        if side is Side.LOW:
            return (Signal.HIGH,)
        if side is Side.HIGH:
            return (Signal.LOW,)
        return (Signal.LOW, Signal.HIGH)
    if high and side is Side.LOW:
        # A wet low float is a second witness against the number.
        return (Signal.LEVEL,) if low is False else (Signal.LEVEL, Signal.HIGH)
    if low and side is Side.HIGH:
        return (Signal.LEVEL, Signal.LOW)
    return ()


@dataclass
class Gauge:
    """Memory about the sensors of one place."""

    ignored: list[str] = field(default_factory=list)
    suspects: list[str] = field(default_factory=list)
    changed_at: str | None = None
    accepted: float | None = None
    accepted_at: str | None = None
    candidate: float | None = None
    candidate_at: str | None = None
    # Litres that left since the high float tripped, or came since the low float did.
    drained: float = 0.0
    gained: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)

    def check_level(
        self, now: datetime, value: float | None, height: float | None
    ) -> tuple[float | None, bool]:
        """Return a usable level and whether the sensor reported nonsense."""
        if value is None:
            return None, False
        margin = 0.05 * (height or 1.0)
        if value < -margin or (height and value > height + margin):
            return None, True
        value = max(value, 0.0)
        span = height or max(self.accepted or 0.0, 2.0)
        if (
            self.accepted is not None
            and now - datetime.fromisoformat(self.accepted_at) <= JUMP_WINDOW
            and abs(value - self.accepted) > JUMP_SHARE * span
        ) or self.candidate is not None:
            if (
                self.accepted is not None
                and abs(value - self.accepted) <= STEADY_SHARE * span
            ):
                # Only a spike; the old level is back.
                self.candidate = self.candidate_at = None
            elif (
                self.candidate is None
                or abs(value - self.candidate) > STEADY_SHARE * span
            ):
                self.candidate, self.candidate_at = value, now.isoformat()
                return None, True
            elif now - datetime.fromisoformat(self.candidate_at) < CONFIRM:
                return None, True
            else:
                self.candidate = self.candidate_at = None
        self.accepted, self.accepted_at = value, now.isoformat()
        return value, False

    def find_stuck(
        self,
        low: bool | None,
        high: bool | None,
        inflow: float | None,
        outflow: float | None,
        limit: float,
    ) -> Signal | None:
        """Compare the floats with the water that passed the meters."""
        net = 0.0 if inflow is None or outflow is None else inflow - outflow
        self.drained = max(self.drained - net, 0.0) if high else 0.0
        self.gained = max(self.gained + net, 0.0) if low else 0.0
        if self.drained > limit:
            return Signal.HIGH
        if self.gained > limit:
            return Signal.LOW
        return None

    def confirm(self, now: datetime, suspects: tuple[Signal, ...]) -> list[str]:
        """Return the suspects once they have been the same for a while.

        Waves, or water right at a float, are no fault. The way back takes just as long.
        """
        found = [str(item) for item in suspects]
        if found == self.suspects:
            self.changed_at = None
        elif self.changed_at is None:
            self.changed_at = now.isoformat()
        elif now - datetime.fromisoformat(self.changed_at) >= CONFIRM:
            self.suspects, self.changed_at = found, None
        return self.suspects
