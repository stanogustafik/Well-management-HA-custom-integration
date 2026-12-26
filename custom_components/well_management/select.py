"""Selects of wells."""

from __future__ import annotations

from enum import StrEnum

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import WellEntity
from .logic import Control, Mode
from .runtime import System, Well, WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the selects."""
    system = entry.runtime_data
    for key, well in system.wells.items():
        async_add_entities(
            [
                SettingSelect(system, well, "control", Control),
                SettingSelect(system, well, "mode", Mode),
            ],
            config_subentry_id=key,
        )


class SettingSelect(WellEntity, SelectEntity):
    """Changes one setting."""

    def __init__(
        self, system: System, well: Well, key: str, options: type[StrEnum]
    ) -> None:
        """Set up the select."""
        super().__init__(system, well, key)
        self._key = key
        self._enum = options
        self._attr_options = [*options]

    @property
    def current_option(self) -> str:
        """Return the setting."""
        return getattr(self.well.settings, self._key)

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        self.system.async_set(self.well, self._key, self._enum(option))
