"""Times of well pumps."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PumpEntity, subentry_of
from .runtime import WellManagementConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the times."""
    system = entry.runtime_data
    for well in system.wells:
        if well.pump.switch:
            async_add_entities(
                [
                    SettingTime(system, well.pump, "rest_start"),
                    SettingTime(system, well.pump, "rest_end"),
                ],
                config_subentry_id=subentry_of(system, well),
            )


class SettingTime(PumpEntity, TimeEntity):
    """Changes one end of the rest period."""

    @property
    def native_value(self) -> time:
        """Return the setting."""
        return getattr(self.pump.settings, self.setting)

    async def async_set_value(self, value: time) -> None:
        """Change the setting."""
        self.system.async_set(self.pump, self.setting, value)
