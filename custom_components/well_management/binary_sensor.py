"""Binary sensors of wells, reservoirs and pumps."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PlaceEntity, PumpEntity, subentry_of
from .logic import PROBLEM_STATUSES
from .runtime import Reservoir, WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    system = entry.runtime_data
    for place in system.places:
        entities: list[BinarySensorEntity] = [Problem(system, place, "problem")]
        if place.signals:
            entities.append(LowWater(system, place, "low_water"))
        if place.pump:
            entities.append(Pumping(system, place.pump, "pumping"))
        if isinstance(place, Reservoir) and place.wells:
            entities.append(Filling(system, place, "filling"))
        async_add_entities(entities, config_subentry_id=subentry_of(system, place))


class Pumping(PumpEntity, BinarySensorEntity):
    """On while water is really moved, not merely while the switch is on."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.pump.pumping


class Problem(PlaceEntity, BinarySensorEntity):
    """On while the sensors or the pump of a place need attention."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        """Return the state."""
        if self.place.gauge.suspects or self.place.lost:
            return True
        pump = self.place.pump
        return bool(pump and pump.decision and pump.decision.status in PROBLEM_STATUSES)


class LowWater(PlaceEntity, BinarySensorEntity):
    """On while water is low and the alarm for it is turned on."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.place.low_water


class Filling(PlaceEntity, BinarySensorEntity):
    """On while a well moves water into the reservoir."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    place: Reservoir

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.place.filling
