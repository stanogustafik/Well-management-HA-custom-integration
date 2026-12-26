"""Shared parts of the entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .runtime import Reservoir, System, Well


class SystemEntity(Entity):
    """An entity that follows the evaluations of the system."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, system: System, part: Well | Reservoir, key: str) -> None:
        """Set up the entity."""
        self.system = system
        self._attr_translation_key = key
        self._attr_unique_id = f"{part.subentry.subentry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, part.subentry.subentry_id)},
            name=part.subentry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Follow the system."""
        self.async_on_remove(self.system.async_add_listener(self.async_write_ha_state))


class WellEntity(SystemEntity):
    """An entity of a well."""

    def __init__(self, system: System, well: Well, key: str) -> None:
        """Set up the entity."""
        super().__init__(system, well, key)
        self.well = well


class ReservoirEntity(SystemEntity):
    """An entity of a reservoir."""

    def __init__(self, system: System, reservoir: Reservoir, key: str) -> None:
        """Set up the entity."""
        super().__init__(system, reservoir, key)
        self.reservoir = reservoir
