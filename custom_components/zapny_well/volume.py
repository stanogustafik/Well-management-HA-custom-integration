"""Water balance of a reservoir, free of Home Assistant."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from .logic import ReservoirState

MAX_GAP = timedelta(minutes=10)


@dataclass
class Meter:
    """Turns a meter total or a flow rate into litres since the last call."""

    total: float | None = None
    seen_at: str | None = None

    def advance(
        self, now: datetime, total: float | None, flow: float | None
    ) -> float | None:
        """Return the litres since the last call, or None after a gap.

        A total also covers the time in which nobody looked; a flow rate cannot.
        """
        previous = datetime.fromisoformat(self.seen_at) if self.seen_at else None
        if total is not None:
            before, self.total, self.seen_at = self.total, total, now.isoformat()
            if before is None:
                return 0.0
            # A lower total means that the meter was reset or replaced.
            return max(total - before, 0.0)
        if flow is not None:
            self.seen_at = now.isoformat()
            if previous is None:
                return 0.0
            if now - previous > MAX_GAP:
                return None
            return max(flow, 0.0) * (now - previous).total_seconds() / 60
        if previous is not None and now - previous > MAX_GAP:
            return None
        return 0.0


@dataclass
class Balance:
    """Stored litres. Unknown until a float gives a fixed point."""

    stored: float | None = None

    def update(
        self,
        state: ReservoirState,
        usable: float,
        inflow: float | None,
        outflow: float | None,
    ) -> float | None:
        """Apply one step and return the stored volume."""
        if state is ReservoirState.FULL:
            self.stored = usable
        elif state is ReservoirState.EMPTY:
            self.stored = 0.0
        elif inflow is None or outflow is None:
            self.stored = None
        elif self.stored is not None:
            self.stored = min(max(self.stored + inflow - outflow, 0.0), usable)
        return self.stored

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)
