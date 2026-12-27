"""Switches of wells and reservoirs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_RAIN, CONF_WEATHER, CONF_WET, DOMAIN
from .entity import IrrigationEntity, PlaceEntity, subentry_of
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
        entities: list[SwitchEntity] = []
        if len(place.signals) > 1:
            entities += [
                IgnoreSensor(system, place, signal) for signal in place.signals
            ]
        if place.signals:
            entities.append(AlarmSwitch(system, place, "alarm"))
        if place is system.source and place.signals and system.consumers:
            entities.append(CloseConsumers(system, place, "close_consumers"))
        async_add_entities(entities, config_subentry_id=subentry_of(system, place))
    if irrigation := system.irrigation:
        config = irrigation.config
        keys = ["enabled", "check_water"]
        keys += ["skip_rain", "stop_rain"] if config.get(CONF_RAIN) else []
        keys += ["skip_wet"] if config.get(CONF_WET) else []
        keys += ["skip_forecast"] if config.get(CONF_WEATHER) else []
        async_add_entities(IrrigationSwitch(irrigation, key) for key in keys)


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


class AlarmSwitch(PlaceEntity, SwitchEntity):
    """On while the user wants to know about low water."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        """Return whether the alarm is turned on."""
        return self.place.alarm.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the alarm on."""
        self.system.async_set_alarm(self.place, "enabled", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the alarm off."""
        self.system.async_set_alarm(self.place, "enabled", False)


class CloseConsumers(PlaceEntity, SwitchEntity):
    """On while sprinklers and valves are closed when there is no water."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        """Return whether the protection is turned on."""
        return self.system.close_consumers

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Close consumers when there is no water."""
        self.system.async_set_close_consumers(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Leave consumers alone."""
        self.system.async_set_close_consumers(False)


class IrrigationSwitch(IrrigationEntity, SwitchEntity):
    """Turns the irrigation or one of its conditions on and off."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        """Return the option."""
        return getattr(self.irrigation.options, self.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the option on."""
        self.irrigation.set_option(self.key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the option off."""
        self.irrigation.set_option(self.key, False)
