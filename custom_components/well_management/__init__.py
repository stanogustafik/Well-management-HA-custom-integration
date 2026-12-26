"""Manage wells, their pumps and reservoirs."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .runtime import System, WellManagementConfigEntry

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.TIME,
]


async def async_setup_entry(
    hass: HomeAssistant, entry: WellManagementConfigEntry
) -> bool:
    """Set up the system."""
    system = System(hass, entry)
    await system.async_load()
    entry.runtime_data = system
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    system.async_start()
    return True


async def _async_reload(hass: HomeAssistant, entry: WellManagementConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: WellManagementConfigEntry
) -> bool:
    """Unload the system."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()
    return unloaded


async def async_remove_entry(
    hass: HomeAssistant, entry: WellManagementConfigEntry
) -> None:
    """Delete the stored data."""
    await System(hass, entry).async_remove()
