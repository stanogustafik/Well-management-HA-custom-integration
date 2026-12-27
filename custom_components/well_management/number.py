"""Numbers of well pumps and of the low water alarms."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ALARM_MARGIN, CONF_WEATHER, DOMAIN, IRRIGATION, LEVELS, Tunable
from .entity import IrrigationEntity, PlaceEntity, PumpEntity, subentry_of
from .irrigation import Irrigation
from .logic import Strategy
from .runtime import Place, Pump, Reservoir, System, WellManagementConfigEntry

PARALLEL_UPDATES = 0

KEYS = {
    Strategy.FIXED: ("start_level", "stop_level", "min_spread"),
    Strategy.ADAPTIVE: ("start_offset", "stop_level", "min_spread"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the numbers."""
    system = entry.runtime_data
    for well in system.wells:
        pump = well.pump
        numbers = [
            SettingNumber(system, pump, name, LEVELS[name])
            for name in KEYS.get(pump.settings.strategy, ())
        ]
        if pump.logic.filling:
            limit = Tunable(0, 0, system.reservoir.usable, 10, UnitOfVolume.LITERS)
            numbers.append(SettingNumber(system, pump, "economy_reserve", limit))
        async_add_entities(numbers, config_subentry_id=subentry_of(system, well))
    if irrigation := system.irrigation:
        async_add_entities(
            IrrigationNumber(irrigation, key, item)
            for key, item in IRRIGATION.items()
            if key == "capacity" or irrigation.config.get(CONF_WEATHER)
        )
    for place in system.places:
        if not place.signals or not place.can_measure_low:
            continue
        key, limit = "alarm_margin", ALARM_MARGIN
        if isinstance(place, Reservoir):
            key = "alarm_volume"
            limit = Tunable(0, 0, place.usable, 10, UnitOfVolume.LITERS)
        async_add_entities(
            [AlarmNumber(system, place, key, limit)],
            config_subentry_id=subentry_of(system, place),
        )


class SettingNumber(PumpEntity, NumberEntity):
    """Changes one setting."""

    _attr_mode = NumberMode.BOX

    def __init__(self, system: System, pump: Pump, key: str, item: Tunable) -> None:
        """Set up the number."""
        super().__init__(system, pump, key)
        self._attr_native_min_value = item.low
        self._attr_native_max_value = item.high
        self._attr_native_step = item.step
        self._attr_native_unit_of_measurement = item.unit

    @property
    def native_value(self) -> float:
        """Return the setting."""
        return getattr(self.pump.settings, self.setting)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        if self.setting == "stop_level" and value <= 0:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="stop_level_zero"
            )
        self.system.async_set(self.pump, self.setting, value)


class AlarmNumber(PlaceEntity, NumberEntity):
    """Changes when the low water alarm is raised."""

    _attr_mode = NumberMode.BOX

    def __init__(self, system: System, place: Place, key: str, item: Tunable) -> None:
        """Set up the number."""
        super().__init__(system, place, key)
        self._attr_native_min_value = item.low
        self._attr_native_max_value = item.high
        self._attr_native_step = item.step
        self._attr_native_unit_of_measurement = item.unit

    @property
    def native_value(self) -> float:
        """Return the limit."""
        return self.place.alarm_limit

    async def async_set_native_value(self, value: float) -> None:
        """Change the limit."""
        self.system.async_set_alarm(self.place, "limit", value)


class IrrigationNumber(IrrigationEntity, NumberEntity):
    """Changes one limit of the irrigation."""

    _attr_mode = NumberMode.BOX

    def __init__(self, irrigation: Irrigation, key: str, item: Tunable) -> None:
        """Set up the number."""
        super().__init__(irrigation, key)
        self._attr_native_min_value = item.low
        self._attr_native_max_value = item.high
        self._attr_native_step = item.step
        self._attr_native_unit_of_measurement = item.unit

    @property
    def native_value(self) -> float:
        """Return the limit."""
        return getattr(self.irrigation.options, self.key)

    async def async_set_native_value(self, value: float) -> None:
        """Change the limit."""
        self.irrigation.set_option(self.key, value)
