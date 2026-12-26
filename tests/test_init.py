"""Tests with a running Home Assistant."""

from datetime import timedelta
from types import MappingProxyType

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.well_management.const import DOMAIN, PROTECTION

RESERVOIR = {
    "volume": 2000,
    "fill_percent": 85,
    "full_float": "binary_sensor.top",
    "full_state": "off",
    "empty_float": "binary_sensor.bottom",
    "empty_state": "on",
    "full_at": 95,
    "empty_at": 5,
    "outlet_flow": "sensor.out",
}
WELL = {
    "reservoir": "res",
    "pump": "input_boolean.pump",
    "strategy": "adaptive",
    "level": "sensor.level",
    "level_type": "column",
    "flow": "sensor.in",
    "protection": {key: item.default for key, item in PROTECTION.items()},
    "settings": {
        "start_offset": 0.5,
        "stop_level": 4.5,
        "min_spread": 0.5,
        "rest_start": "00:00:00",
        "rest_end": "00:00:00",
    },
}


def subentry(kind, key, data):
    return ConfigSubentryData(
        data=MappingProxyType(data),
        subentry_id=key,
        subentry_type=kind,
        title=key.title(),
        unique_id=None,
    )


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up a well that fills a partly full reservoir."""
    await async_setup_component(hass, "homeassistant", {})
    await async_setup_component(hass, "input_boolean", {"input_boolean": {"pump": {}}})
    hass.states.async_set("sensor.level", "710", {"unit_of_measurement": "cm"})
    hass.states.async_set("sensor.in", "0", {"unit_of_measurement": "L/min"})
    hass.states.async_set("sensor.out", "0", {"unit_of_measurement": "m³/h"})
    hass.states.async_set("binary_sensor.top", "off")
    hass.states.async_set("binary_sensor.bottom", "off")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Well Management",
        subentries_data=[
            subentry("reservoir", "res", RESERVOIR),
            subentry("well", "well", WELL),
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity(hass, platform, key):
    result = er.async_get(hass).async_get_entity_id(platform, DOMAIN, key)
    assert result, key
    return result


def value(hass, platform, key):
    return hass.states.get(entity(hass, platform, key)).state


async def advance(hass, freezer, seconds):
    for _ in range(0, seconds, 10):
        freezer.tick(timedelta(seconds=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def select(hass, key, option):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity(hass, "select", key), "option": option},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_monitor_only_is_the_default(hass, entry, freezer):
    assert value(hass, "select", "well_control") == "monitor"
    assert value(hass, "sensor", "well_status") == "reservoir_full"
    assert value(hass, "sensor", "res_stored") == "1700.0"
    assert float(value(hass, "sensor", "well_max_level")) == pytest.approx(7.1)
    assert float(value(hass, "sensor", "well_effective_start")) == pytest.approx(6.6)
    status = hass.states.get(entity(hass, "sensor", "well_status"))
    assert status.attributes["water_level"] == pytest.approx(7.1)
    assert status.attributes["reservoir_id"] == "res"
    hass.states.async_set("binary_sensor.top", "on")
    await advance(hass, freezer, 120)
    assert value(hass, "sensor", "well_status") == "starting"
    assert hass.states.is_state("input_boolean.pump", "off")


async def test_active_control_fills_the_reservoir(
    hass, entry, freezer: FrozenDateTimeFactory
):
    await select(hass, "well_control", "active")
    hass.states.async_set("binary_sensor.top", "on")
    hass.states.async_set("sensor.out", "0.6", {"unit_of_measurement": "m³/h"})
    await advance(hass, freezer, 80)
    assert hass.states.is_state("input_boolean.pump", "on")
    assert float(value(hass, "sensor", "res_outflow")) == pytest.approx(10)
    hass.states.async_set("sensor.in", "4", {"unit_of_measurement": "L/min"})
    before = float(value(hass, "sensor", "res_stored"))
    await advance(hass, freezer, 60)
    assert value(hass, "binary_sensor", "well_pumping") == "on"
    assert value(hass, "binary_sensor", "res_filling") == "on"
    assert float(value(hass, "sensor", "res_stored")) == pytest.approx(before - 6)
    assert float(value(hass, "sensor", "well_water_today")) == pytest.approx(4)

    hass.states.async_set("sensor.level", "449", {"unit_of_measurement": "cm"})
    await hass.async_block_till_done()
    assert hass.states.is_state("input_boolean.pump", "off")
    assert value(hass, "sensor", "well_status") in ("level_low",)


@pytest.mark.parametrize("how", ["unload", "stop"])
async def test_pump_is_not_left_unsupervised(hass, entry, freezer, how):
    await select(hass, "well_control", "active")
    hass.states.async_set("binary_sensor.top", "on")
    await advance(hass, freezer, 80)
    assert hass.states.is_state("input_boolean.pump", "on")
    if how == "unload":
        assert await hass.config_entries.async_unload(entry.entry_id)
    else:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert hass.states.is_state("input_boolean.pump", "off")


async def test_monitor_only_never_touches_a_running_pump(hass, entry, freezer):
    await hass.services.async_call(
        "input_boolean", "turn_on", {"entity_id": "input_boolean.pump"}, blocking=True
    )
    hass.states.async_set("sensor.level", "100", {"unit_of_measurement": "cm"})
    await advance(hass, freezer, 30)
    assert value(hass, "sensor", "well_status") == "level_low"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.is_state("input_boolean.pump", "on")


async def test_settings_survive_a_reload(hass, entry):
    await select(hass, "well_control", "active")
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity(hass, "number", "well_stop_level"), "value": 4.2},
        blocking=True,
    )
    await hass.services.async_call(
        "time",
        "set_value",
        {"entity_id": entity(hass, "time", "well_rest_start"), "time": "23:00:00"},
        blocking=True,
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, "number", "well_stop_level") == "4.2"
    assert value(hass, "time", "well_rest_start") == "23:00:00"
    assert value(hass, "select", "well_control") == "active"
    assert float(value(hass, "sensor", "well_max_level")) == pytest.approx(7.1)


async def test_fault_raises_an_issue_until_reset(hass, entry, freezer):
    await select(hass, "well_control", "active")
    entry.runtime_data.wells["well"].settings.retries = 0
    hass.states.async_set("binary_sensor.top", "on")
    await advance(hass, freezer, 240)
    assert value(hass, "sensor", "well_status") == "fault"
    assert value(hass, "binary_sensor", "well_problem") == "on"
    assert hass.states.is_state("input_boolean.pump", "off")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "fault_well")
    assert issue.translation_key == "fault_no_flow"
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity(hass, "button", "well_reset_fault")},
        blocking=True,
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, "fault_well") is None


async def test_contradicting_floats(hass, entry):
    hass.states.async_set("binary_sensor.bottom", "on")
    await hass.async_block_till_done()
    assert value(hass, "sensor", "res_reservoir_state") == "conflict"
    hass.states.async_set("binary_sensor.top", "unavailable")
    await hass.async_block_till_done()
    assert value(hass, "sensor", "res_reservoir_state") == "unknown"


async def test_state_is_saved_while_running(hass, entry, freezer, hass_storage):
    hass_storage.clear()
    await advance(hass, freezer, 400)
    saved = hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]
    assert saved["res"]["balance"]["stored"] == 1700
    assert saved["well"]["state"]["samples"]
