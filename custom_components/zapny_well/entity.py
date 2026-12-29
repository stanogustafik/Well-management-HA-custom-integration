"""Shared parts of the entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, MANUFACTURER, MODEL, PART_OUTLET, PART_WELL, SystemType
from .irrigation import Irrigation
from .runtime import Place, Pump, System


class PlaceEntity(Entity):
    """An entity of a well or a reservoir that follows the evaluations."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, system: System, place: Place, key: str) -> None:
        """Set up the entity."""
        self.system = system
        self.place = place
        entry = system.entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{place.key}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{place.key}")},
            entry_type=DeviceEntryType.SERVICE,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )
        if system.type is SystemType.WELL_RESERVOIR and (
            system.name(place) == entry.title
        ):
            # Two devices share the name of the system.
            self._attr_device_info["translation_key"] = place.kind
            self._attr_device_info["translation_placeholders"] = {"name": entry.title}
        else:
            self._attr_device_info["name"] = system.name(place)

    async def async_added_to_hass(self) -> None:
        """Follow the system."""
        self.async_on_remove(self.system.async_add_listener(self.async_write_ha_state))


class PumpEntity(PlaceEntity):
    """An entity of a pump. It belongs to the place the pump takes water from."""

    def __init__(self, system: System, pump: Pump, key: str) -> None:
        """Set up the entity."""
        prefix = "" if pump.place.kind == PART_WELL else f"{PART_OUTLET}_"
        super().__init__(system, pump.place, f"{prefix}{key}")
        self.pump = pump
        self.setting = key


class IrrigationEntity(Entity):
    """An entity of the irrigation. It has a device of its own."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, irrigation: Irrigation, key: str) -> None:
        """Set up the entity."""
        self.irrigation = irrigation
        self.key = key
        entry = irrigation.system.entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_irrigation_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_irrigation")},
            entry_type=DeviceEntryType.SERVICE,
            manufacturer=MANUFACTURER,
            model=MODEL,
            translation_key="irrigation",
            translation_placeholders={"name": entry.title},
        )

    async def async_added_to_hass(self) -> None:
        """Follow the system."""
        system = self.irrigation.system
        self.async_on_remove(system.async_add_listener(self.async_write_ha_state))


def subentry_of(system: System, place: Place) -> str | None:
    """Return the subentry that a place was added with."""
    return place.key if place.key in system.entry.subentries else None
