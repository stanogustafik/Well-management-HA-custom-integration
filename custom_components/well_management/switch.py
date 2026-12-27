"""Switches that leave a broken sensor out."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import PlaceEntity, subentry_of
from .gauge import Signal
from .runtime import Place, System, WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the switches."""
    system = entry.runtime_data
    for place in system.places:
        if len(place.signals) > 1:
            async_add_entities(
                [IgnoreSensor(system, place, signal) for signal in place.signals],
                config_subentry_id=subentry_of(system, place),
            )


class IgnoreSensor(PlaceEntity, SwitchEntity):
    """On while a sensor is left out."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, system: System, place: Place, signal: Signal) -> None:
        """Set up the switch."""
        super().__init__(system, place, f"ignore_{signal}")
        self._signal = signal

    @property
    def is_on(self) -> bool:
        """Return whether the sensor is ignored."""
        return self._signal in self.place.gauge.ignored

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Ignore the sensor, unless the pump would lose its protection."""
        if not self.place.may_ignore(self._signal):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="last_sensor"
            )
        self.system.async_ignore(self.place, self._signal, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Use the sensor again."""
        self.system.async_ignore(self.place, self._signal, False)
