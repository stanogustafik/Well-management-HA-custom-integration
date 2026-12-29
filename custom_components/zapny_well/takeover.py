"""Take over systems that were set up under the former domain of the integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    OperationNotAllowed,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import CONF_FORMER_ENTRY, DOMAIN, FORMER_DOMAIN, STORAGE_VERSION


def former_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return the systems that nobody has taken over yet."""
    taken = {
        entry.data.get(CONF_FORMER_ENTRY)
        for entry in hass.config_entries.async_entries(DOMAIN)
    }
    return [
        entry
        for entry in hass.config_entries.async_entries(FORMER_DOMAIN)
        if entry.version == 2
        and entry.source != SOURCE_IGNORE
        and entry.entry_id not in taken
    ]


def new_entry(former: ConfigEntry) -> Mapping[str, Any]:
    """Return what the new entry starts with. Setting it up moves the rest."""
    return {
        "title": former.title,
        "data": {**former.data, CONF_FORMER_ENTRY: former.entry_id},
        # The ids of the wells are part of the ids of their entities.
        "subentries": [item.as_dict() for item in former.subentries.values()],
    }


async def async_take_over(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Move stored data, devices and entities. After a failure it can run again."""
    former_id = entry.data[CONF_FORMER_ENTRY]
    if former := hass.config_entries.async_get_entry(former_id):
        # Two controllers must never use the same pump.
        try:
            unloaded = await hass.config_entries.async_unload(former_id)
        except OperationNotAllowed as err:
            raise ConfigEntryNotReady("The former entry is still busy") from err
        if not unloaded:
            raise ConfigEntryNotReady("The former entry could not be unloaded")
        old = Store[dict[str, Any]](
            hass, STORAGE_VERSION, f"{FORMER_DOMAIN}.{former_id}"
        )
        if saved := await old.async_load():
            new = Store[dict[str, Any]](
                hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
            )
            await new.async_save(saved)
        _move_registries(hass, former, entry)
        await hass.config_entries.async_remove(former_id)
        await old.async_remove()
    data = {key: value for key, value in entry.data.items() if key != CONF_FORMER_ENTRY}
    hass.config_entries.async_update_entry(entry, data=data)


def _move_registries(
    hass: HomeAssistant, former: ConfigEntry, entry: ConfigEntry
) -> None:
    """Keep entity IDs, history, names, areas and automations."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)

    def renamed(unique_id: str) -> str:
        return entry.entry_id + unique_id.removeprefix(former.entry_id)

    moved = dr.async_entries_for_config_entry(devices, former.entry_id)
    for device in moved:
        for subentry_id in device.config_entries_subentries[former.entry_id]:
            devices.async_update_device(
                device.id,
                add_config_entry_id=entry.entry_id,
                add_config_subentry_id=subentry_id,
            )
        devices.async_update_device(
            device.id,
            new_identifiers={
                (DOMAIN, renamed(key)) if domain == FORMER_DOMAIN else (domain, key)
                for domain, key in device.identifiers
            },
        )
    for entity in er.async_entries_for_config_entry(entities, former.entry_id):
        # Only entities without a state can move. An unloaded one is "unavailable".
        hass.states.async_remove(entity.entity_id)
        entities.async_update_entity_platform(
            entity.entity_id,
            DOMAIN,
            new_config_entry_id=entry.entry_id,
            new_config_subentry_id=entity.config_subentry_id,
            new_unique_id=renamed(entity.unique_id),
        )
    for device in moved:
        devices.async_update_device(device.id, remove_config_entry_id=former.entry_id)
