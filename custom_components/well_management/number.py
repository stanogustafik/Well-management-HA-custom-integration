"""Numbers of well pumps."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, LEVELS, Tunable
from .entity import PumpEntity, subentry_of
from .logic import Strategy
from .runtime import Pump, System, WellManagementConfigEntry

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
