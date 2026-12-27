"""Manage wells, their pumps and reservoirs."""

from __future__ import annotations

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .runtime import System, WellManagementConfigEntry
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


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


async def async_migrate_entry(
    hass: HomeAssistant, entry: WellManagementConfigEntry
) -> bool:
    """Refuse entries of the first test version, which had another structure."""
    if entry.version == 1:
        _LOGGER.error("Remove Well Management 0.1 and add your water system again")
        return False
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
    if entry.version > 1:
        await System(hass, entry).async_remove()
