"""Buttons of pumps."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    """Create the buttons."""
    system = entry.runtime_data
    for pump in system.pumps:
        if pump.switch:
            async_add_entities(
                [ResetFault(system, pump, "reset_fault")],
                config_subentry_id=subentry_of(system, pump.place),
            )


class ResetFault(PumpEntity, ButtonEntity):
    """Lets the pump run again after a fault."""

    async def async_press(self) -> None:
        """Clear the fault."""
        self.system.async_reset(self.pump)
