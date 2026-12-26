"""Binary sensors of wells and reservoirs."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import ReservoirEntity, WellEntity
from .logic import PROBLEM_STATUSES
from .runtime import WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    system = entry.runtime_data
    for key, well in system.wells.items():
        async_add_entities(
            [Pumping(system, well, "pumping"), Problem(system, well, "problem")],
            config_subentry_id=key,
        )
    for key, reservoir in system.reservoirs.items():
        async_add_entities(
            [Filling(system, reservoir, "filling")], config_subentry_id=key
        )


class Pumping(WellEntity, BinarySensorEntity):
    """On while water is really moved, not merely while the switch is on."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.well.pumping


class Problem(WellEntity, BinarySensorEntity):
    """On while something needs attention."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        if self.well.decision is None:
            return None
        return self.well.decision.status in PROBLEM_STATUSES


class Filling(ReservoirEntity, BinarySensorEntity):
    """On while a well moves water into the reservoir."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.reservoir.filling
