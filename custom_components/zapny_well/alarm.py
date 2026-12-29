"""Notices low water, free of Home Assistant."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class Alarm:
    """Memory about the low water alarm of one place."""

    enabled: bool = True
    # Set by the user: litres for a reservoir, metres above the stop level for a well.
    limit: float | None = None
    raised: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy."""
        return asdict(self)

    def update(
        self, dry: bool | None, value: float | None, limit: float, band: float
    ) -> bool | None:
        """Return whether water is low, or None if nothing can tell.

        Once raised, the alarm stays until the value is clearly above the limit.
        """
        if not self.enabled:
            self.raised = False
            return False
        if dry is None and value is None:
            return None
        if self.raised:
            limit += band
        self.raised = bool(dry) or (value is not None and value <= limit)
        return self.raised
