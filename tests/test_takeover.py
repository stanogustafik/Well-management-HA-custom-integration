"""Tests of moving a system from the former domain."""

from copy import deepcopy

from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
    mock_platform,
)

from custom_components.zapny_well.const import DOMAIN, FORMER_DOMAIN

from .test_init import BOTH, WELL, setup_system

IDS = [
    ("sensor", "well_status", "well", None),
    ("sensor", "reservoir_stored", "reservoir", None),
    ("sensor", "second_status", "second", "second"),
]


@pytest.fixture
def loaded():
    """Tell whether the former system runs."""
    return []


@pytest.fixture
async def former(hass, hass_storage, loaded):
    """Set up a system of the former domain."""

    async def unload(hass, entry):
        loaded.remove(entry.entry_id)
        return True

    mock_integration(
        hass,
        MockModule(FORMER_DOMAIN, async_unload_entry=unload),
    )
    mock_platform(hass, f"{FORMER_DOMAIN}.config_flow", None)

    def add(entry_id="old", title="Garden"):
        entry = MockConfigEntry(
            domain=FORMER_DOMAIN,
            title=title,
            version=2,
            entry_id=entry_id,
            data=deepcopy(BOTH),
            subentries_data=[
                ConfigSubentryData(
                    data=deepcopy(WELL),
                    subentry_id="second",
                    subentry_type="well",
                    title="Second",
                    unique_id=None,
                )
            ],
        )
        entry.add_to_hass(hass)
        hass_storage[f"{FORMER_DOMAIN}.{entry_id}"] = {
            "version": 1,
            "minor_version": 1,
            "key": f"{FORMER_DOMAIN}.{entry_id}",
            "data": {"close_consumers": True},
        }
        for platform, key, place, subentry in IDS:
            device = dr.async_get(hass).async_get_or_create(
                config_entry_id=entry_id,
                config_subentry_id=subentry,
                identifiers={(FORMER_DOMAIN, f"{entry_id}_{place}")},
            )
            er.async_get(hass).async_get_or_create(
                platform,
                FORMER_DOMAIN,
                f"{entry_id}_{key}",
                config_entry=entry,
                config_subentry_id=subentry,
                device_id=device.id,
                suggested_object_id=f"my_{entry_id}_{key}",
            )
            hass.states.async_set(f"sensor.my_{entry_id}_{key}", "unavailable")
        return entry

    return add


async def start(hass, choice):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    assert (result["type"], result["step_id"]) == (FlowResultType.MENU, "former")
    result = await flow.async_configure(result["flow_id"], {"next_step_id": choice})
    await hass.async_block_till_done()
    return result


async def test_everything_moves(hass, hass_storage, former, loaded):
    # Creates the sources
    other = await setup_system(hass, BOTH, title="Other")
    assert await hass.config_entries.async_remove(other.entry_id)
    entry = former()
    entry.mock_state(hass, ConfigEntryState.LOADED)
    loaded.append(entry.entry_id)
    entities, devices = er.async_get(hass), dr.async_get(hass)
    before = {key: entities.async_get(f"sensor.my_old_{key}") for _, key, _, _ in IDS}
    devices.async_update_device(before["well_status"].device_id, name_by_user="Mine")
    entities.async_update_entity("sensor.my_old_well_status", name="My status")

    result = await start(hass, "take_over")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    new = result["result"]
    assert new.state is ConfigEntryState.LOADED
    assert new.title == "Garden"
    assert dict(new.data) == BOTH
    assert list(new.subentries) == ["second"]
    assert loaded == []
    assert hass.config_entries.async_entries(FORMER_DOMAIN) == []
    for _, key, place, subentry in IDS:
        entity = entities.async_get(f"sensor.my_old_{key}")
        assert entity.id == before[key].id
        assert entity.device_id == before[key].device_id
        assert entity.platform == DOMAIN
        assert entity.unique_id == f"{new.entry_id}_{key}"
        assert entity.config_entry_id == new.entry_id
        assert entity.config_subentry_id == subentry
        device = devices.async_get(entity.device_id)
        assert device.identifiers == {(DOMAIN, f"{new.entry_id}_{place}")}
        assert device.config_entries == {new.entry_id}
        assert hass.states.get(entity.entity_id).state != "unavailable"
    assert entities.async_get("sensor.my_old_well_status").name == "My status"
    assert devices.async_get(before["well_status"].device_id).name_by_user == "Mine"
    assert new.runtime_data.close_consumers
    assert f"{FORMER_DOMAIN}.old" not in hass_storage

    # Nothing is left to take over.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM


async def test_all_systems_move_even_if_not_loaded(hass, former):
    former("old", "Garden")
    former("older", "Cottage")
    await start(hass, "take_over")
    entries = hass.config_entries.async_entries(DOMAIN)
    assert {entry.title for entry in entries} == {"Garden", "Cottage"}
    assert hass.config_entries.async_entries(FORMER_DOMAIN) == []


async def test_new_system_leaves_the_former_alone(hass, former):
    entry = former()
    result = await start(hass, "new")
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    assert hass.config_entries.async_entries(FORMER_DOMAIN) == [entry]


async def test_waits_until_the_former_stops(hass, former):
    entry = former()
    entry.mock_state(hass, ConfigEntryState.FAILED_UNLOAD)
    result = await start(hass, "take_over")
    new = result["result"]
    assert new.state is ConfigEntryState.SETUP_RETRY
    assert hass.config_entries.async_entries(FORMER_DOMAIN) == [entry]

    # The failure left everything as it was, so the next try succeeds.
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    assert await hass.config_entries.async_reload(new.entry_id)
    assert hass.config_entries.async_entries(FORMER_DOMAIN) == []
    assert "former_entry" not in new.data
