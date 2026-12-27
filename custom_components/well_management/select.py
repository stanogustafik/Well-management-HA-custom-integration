"""Selects of pumps."""

from __future__ import annotations

from enum import StrEnum

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PumpEntity, subentry_of
from .logic import Control, Mode
from .runtime import Pump, System, WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the selects."""
    system = entry.runtime_data
    for pump in system.pumps:
        if not pump.switch:
            continue
        entities = [SettingSelect(system, pump, "control", Control)]
        if pump.logic.filling:
            entities.append(SettingSelect(system, pump, "mode", Mode))
        async_add_entities(entities, config_subentry_id=subentry_of(system, pump.place))


class SettingSelect(PumpEntity, SelectEntity):
    """Changes one setting."""

    def __init__(
        self, system: System, pump: Pump, key: str, options: type[StrEnum]
    ) -> None:
        """Set up the select."""
        super().__init__(system, pump, key)
        self._enum = options
        self._attr_options = [*options]

    @property
    def current_option(self) -> str:
        """Return the setting."""
        return getattr(self.pump.settings, self.setting)

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        self.system.async_set(self.pump, self.setting, self._enum(option))
