"""Numbers of wells."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, LEVELS, Tunable
from .entity import WellEntity
from .logic import Strategy
from .runtime import System, Well, WellManagementConfigEntry

PARALLEL_UPDATES = 0

KEYS = {
    Strategy.FIXED: ("start_level", "stop_level", "min_spread"),
    Strategy.ADAPTIVE: ("start_offset", "stop_level", "min_spread"),
    Strategy.TIMED: (),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the numbers."""
    system = entry.runtime_data
    for key, well in system.wells.items():
        numbers = [
            SettingNumber(system, well, name, LEVELS[name])
            for name in KEYS[well.settings.strategy]
        ]
        if well.reservoir:
            volume = well.reservoir.usable
            numbers.append(
                SettingNumber(
                    system,
                    well,
                    "economy_reserve",
                    Tunable(0, 0, volume, 10, UnitOfVolume.LITERS),
                )
            )
        async_add_entities(numbers, config_subentry_id=key)


class SettingNumber(WellEntity, NumberEntity):
    """Changes one setting."""

    _attr_mode = NumberMode.BOX

    def __init__(self, system: System, well: Well, key: str, item: Tunable) -> None:
        """Set up the number."""
        super().__init__(system, well, key)
        self._key = key
        self._attr_native_min_value = item.low
        self._attr_native_max_value = item.high
        self._attr_native_step = item.step
        self._attr_native_unit_of_measurement = item.unit

    @property
    def native_value(self) -> float:
        """Return the setting."""
        return getattr(self.well.settings, self._key)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        if self._key == "stop_level" and value <= 0:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="stop_level_zero"
            )
        self.system.async_set(self.well, self._key, value)
