"""Times of wells."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import WellEntity
from .runtime import WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the times."""
    system = entry.runtime_data
    for key, well in system.wells.items():
        async_add_entities(
            [
                SettingTime(system, well, "rest_start"),
                SettingTime(system, well, "rest_end"),
            ],
            config_subentry_id=key,
        )


class SettingTime(WellEntity, TimeEntity):
    """Changes one end of the rest period."""

    @property
    def native_value(self) -> time:
        """Return the setting."""
        return getattr(self.well.settings, self.translation_key)

    async def async_set_value(self, value: time) -> None:
        """Change the setting."""
        self.system.async_set(self.well, self.translation_key, value)
