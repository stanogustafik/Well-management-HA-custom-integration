"""Tests with a running Home Assistant."""

from copy import deepcopy
from datetime import timedelta
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.well_management.const import (
    DOMAIN,
    GUARD_PROTECTION,
    PROTECTION,
)

GAUGE = {"level_type": "column", "low_state": "on", "high_state": "on"}
PUMP = {"dry_protected": False, "self_stopping": False}
WELL = {
    "gauge": {**GAUGE, "level": "sensor.level"},
    "pump": {**PUMP, "switch": "input_boolean.pump", "flow": "sensor.in"},
    "strategy": "adaptive",
    "settings": {
        "start_offset": 0.5,
        "stop_level": 4.5,
        "min_spread": 0.5,
        "rest_start": "00:00:00",
        "rest_end": "00:00:00",
    },
    "protection": {key: item.default for key, item in PROTECTION.items()},
}
RESERVOIR = {
    "volume": 2000,
    "fill_percent": 85,
    "unmetered_inflow": False,
    "gauge": {
        **GAUGE,
        "low_float": "binary_sensor.bottom",
        "high_float": "binary_sensor.top",
        "high_state": "off",
    },
    "full_at": 95,
    "empty_at": 5,
}
OUTLET = {
    "pump": {**PUMP, "flow": "sensor.out"},
    "protection": {key: item.default for key, item in GUARD_PROTECTION.items()},
}
GUARDED_WELL = {
    **WELL,
    "strategy": "fixed",
    "diameter": 1.0,
    "settings": {
        "start_level": 2.0,
        "stop_level": 1.0,
        "min_spread": 0.5,
        "rest_start": "00:00:00",
        "rest_end": "00:00:00",
    },
    "protection": OUTLET["protection"],
}


async def setup_system(hass, data, subentries=(), title="Garden"):
    """Create the sources and set up one system."""
    await async_setup_component(hass, "homeassistant", {})
    await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"pump": {}, "outlet": {}}}
    )
    hass.states.async_set("sensor.level", "710", {"unit_of_measurement": "cm"})
    hass.states.async_set("sensor.in", "0", {"unit_of_measurement": "L/min"})
    hass.states.async_set("sensor.out", "0", {"unit_of_measurement": "m³/h"})
    hass.states.async_set("binary_sensor.top", "off")
    hass.states.async_set("binary_sensor.bottom", "off")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title,
        version=2,
        entry_id="sys",
        data=deepcopy(data),
        subentries_data=[
            ConfigSubentryData(
                data=MappingProxyType(deepcopy(item)),
                subentry_id=key,
                subentry_type="well",
                title=key.title(),
                unique_id=None,
            )
            for key, item in subentries
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


BOTH = {
    "type": "well_reservoir",
    "well": WELL,
    "reservoir": RESERVOIR,
    "outlet": OUTLET,
}


@pytest.fixture
async def entry(hass):
    """Set up a well that fills a full reservoir."""
    return await setup_system(hass, BOTH)


def entity(hass, platform, key):
    result = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"sys_{key}")
    assert result, key
    return result


def value(hass, platform, key):
    return hass.states.get(entity(hass, platform, key)).state


async def put(hass, entity_id, state):
    old = hass.states.get(entity_id)
    hass.states.async_set(entity_id, state, old.attributes)
    await hass.async_block_till_done()


async def advance(hass, freezer, seconds):
    for _ in range(0, seconds, 10):
        freezer.tick(timedelta(seconds=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def call(hass, platform, service, key, **data):
    await hass.services.async_call(
        platform,
        service,
        {"entity_id": entity(hass, platform, key), **data},
        blocking=True,
    )
    await hass.async_block_till_done()


async def control(hass, key, option):
    await call(hass, "select", "select_option", key, option=option)


async def switch_on(hass, entity_id):
    await hass.services.async_call(
        "input_boolean", "turn_on", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()


def issue(hass, name):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"sys_{name}")


async def test_monitor_only_is_the_default(hass, entry, freezer):
    assert value(hass, "select", "well_control") == "monitor"
    assert value(hass, "sensor", "well_status") == "reservoir_full"
    assert value(hass, "sensor", "reservoir_stored") == "1700.0"
    assert float(value(hass, "sensor", "well_max_level")) == pytest.approx(7.1)
    assert float(value(hass, "sensor", "well_effective_start")) == pytest.approx(6.6)
    status = hass.states.get(entity(hass, "sensor", "well_status"))
    assert status.attributes["water_level"] == pytest.approx(7.1)
    assert status.attributes["system_id"] == "sys"
    names = {device.name for device in dr.async_get(hass).devices.values()}
    assert names == {"Garden well", "Garden reservoir"}
    await put(hass, "binary_sensor.top", "on")
    await advance(hass, freezer, 120)
    assert value(hass, "sensor", "well_status") == "starting"
    assert hass.states.is_state("input_boolean.pump", "off")


async def test_active_control_fills_the_reservoir(hass, entry, freezer):
    await control(hass, "well_control", "active")
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "sensor.out", "0.6")
    await advance(hass, freezer, 80)
    assert hass.states.is_state("input_boolean.pump", "on")
    assert float(value(hass, "sensor", "reservoir_outflow")) == pytest.approx(10)
    assert value(hass, "sensor", "reservoir_outlet_status") == "pumping"
    await put(hass, "sensor.in", "4")
    before = float(value(hass, "sensor", "reservoir_stored"))
    await advance(hass, freezer, 60)
    assert value(hass, "binary_sensor", "well_pumping") == "on"
    assert value(hass, "binary_sensor", "reservoir_filling") == "on"
    after = float(value(hass, "sensor", "reservoir_stored"))
    assert after == pytest.approx(before - 6)
    assert float(value(hass, "sensor", "well_water_today")) == pytest.approx(4)

    await put(hass, "sensor.level", "449")
    assert hass.states.is_state("input_boolean.pump", "off")
    assert value(hass, "sensor", "well_status") == "level_low"


@pytest.mark.parametrize("how", ["unload", "stop"])
async def test_pump_is_not_left_unsupervised(hass, entry, freezer, how):
    await control(hass, "well_control", "active")
    await put(hass, "binary_sensor.top", "on")
    await advance(hass, freezer, 80)
    assert hass.states.is_state("input_boolean.pump", "on")
    if how == "unload":
        assert await hass.config_entries.async_unload(entry.entry_id)
    else:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert hass.states.is_state("input_boolean.pump", "off")


async def test_monitor_only_never_touches_a_running_pump(hass, entry, freezer):
    await switch_on(hass, "input_boolean.pump")
    await put(hass, "sensor.level", "100")
    await advance(hass, freezer, 130)
    assert value(hass, "sensor", "well_status") == "level_low"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.is_state("input_boolean.pump", "on")


async def test_settings_survive_a_reload(hass, entry):
    await control(hass, "well_control", "active")
    await call(hass, "number", "set_value", "well_stop_level", value=4.2)
    await call(hass, "time", "set_value", "well_rest_start", time="23:00:00")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, "number", "well_stop_level") == "4.2"
    assert value(hass, "time", "well_rest_start") == "23:00:00"
    assert value(hass, "select", "well_control") == "active"
    assert float(value(hass, "sensor", "well_max_level")) == pytest.approx(7.1)


async def test_fault_raises_an_issue_until_reset(hass, entry, freezer):
    await control(hass, "well_control", "active")
    entry.runtime_data.wells[0].pump.settings.retries = 0
    await put(hass, "binary_sensor.top", "on")
    await advance(hass, freezer, 240)
    assert value(hass, "sensor", "well_status") == "fault"
    assert value(hass, "binary_sensor", "well_problem") == "on"
    assert hass.states.is_state("input_boolean.pump", "off")
    assert issue(hass, "fault_well").translation_key == "fault_no_flow"
    await call(hass, "button", "press", "well_reset_fault")
    assert issue(hass, "fault_well") is None


async def test_full_and_dry_reservoir_is_reported(hass, entry, freezer):
    """The example: the reservoir claims to be full and dry at the same time."""
    await control(hass, "well_control", "active")
    await put(hass, "binary_sensor.bottom", "on")
    assert value(hass, "sensor", "reservoir_reservoir_state") == "conflict"
    assert issue(hass, "conflict_reservoir") is None
    await advance(hass, freezer, 130)
    found = issue(hass, "conflict_reservoir")
    assert found.translation_key == "conflict_reservoir_unknown"
    assert value(hass, "binary_sensor", "reservoir_problem") == "on"
    assert value(hass, "sensor", "well_status") == "sensor_conflict"

    # The inlet must know when the reservoir is full, so that float has to stay.
    with pytest.raises(ServiceValidationError):
        await call(hass, "switch", "turn_on", "reservoir_ignore_high")
    await call(hass, "switch", "turn_on", "reservoir_ignore_low")
    assert issue(hass, "conflict_reservoir") is None
    assert value(hass, "sensor", "reservoir_reservoir_state") == "full"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, "switch", "reservoir_ignore_low") == "on"
    await call(hass, "switch", "turn_off", "reservoir_ignore_low")
    assert value(hass, "sensor", "reservoir_reservoir_state") == "conflict"


async def test_stuck_full_float_is_found_by_the_meters(hass, entry, freezer):
    await put(hass, "sensor.out", "6")
    await advance(hass, freezer, 180)
    assert issue(hass, "conflict_reservoir") is None
    await advance(hass, freezer, 150)
    found = issue(hass, "conflict_reservoir")
    assert found.translation_key == "conflict_reservoir_high"


async def test_number_against_two_floats(hass, freezer):
    data = deepcopy(BOTH)
    data["reservoir"]["gauge"]["level"] = "sensor.tank"
    hass.states.async_set("sensor.tank", "5.5", {"unit_of_measurement": "%"})
    await setup_system(hass, data)
    await advance(hass, freezer, 130)
    found = issue(hass, "conflict_reservoir")
    assert found.translation_key == "conflict_reservoir_level"
    await call(hass, "switch", "turn_on", "reservoir_ignore_level")
    assert value(hass, "sensor", "reservoir_reservoir_state") == "full"
    assert value(hass, "sensor", "reservoir_stored") == "1700.0"


async def test_nonsense_number_leaves_the_floats_in_charge(hass, freezer):
    data = deepcopy(BOTH)
    data["reservoir"]["gauge"]["level"] = "sensor.tank"
    hass.states.async_set("sensor.tank", "-40", {"unit_of_measurement": "%"})
    await setup_system(hass, data)
    await control(hass, "well_control", "active")
    await put(hass, "binary_sensor.top", "on")
    await advance(hass, freezer, 130)
    found = issue(hass, "conflict_reservoir")
    assert found.translation_key == "conflict_reservoir_level"
    assert value(hass, "sensor", "reservoir_reservoir_state") == "partial"
    assert hass.states.is_state("input_boolean.pump", "on")
    await put(hass, "binary_sensor.top", "off")
    assert hass.states.is_state("input_boolean.pump", "off")


async def test_well_that_is_its_own_storage(hass, freezer):
    data = {"type": "well", "well": deepcopy(GUARDED_WELL)}
    data["well"]["pump"]["self_stopping"] = True
    entry = await setup_system(hass, data)
    assert len(dr.async_get(hass).devices) == 1
    assert next(iter(dr.async_get(hass).devices.values())).name == "Garden"
    assert float(value(hass, "sensor", "well_stored")) == pytest.approx(5576, abs=1)
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id("select", DOMAIN, "sys_well_mode")
    await control(hass, "well_control", "active")
    await advance(hass, freezer, 300)
    assert hass.states.is_state("input_boolean.pump", "off")
    await switch_on(hass, "input_boolean.pump")
    await advance(hass, freezer, 300)
    # Idle at the closed tap for as long as it takes.
    assert hass.states.is_state("input_boolean.pump", "on")
    await put(hass, "sensor.level", "90")
    await advance(hass, freezer, 130)
    assert hass.states.is_state("input_boolean.pump", "off")
    await put(hass, "sensor.level", "210")
    await advance(hass, freezer, 700)
    assert hass.states.is_state("input_boolean.pump", "on")

    # After a restart the house gets its water back.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.is_state("input_boolean.pump", "off")
    await advance(hass, freezer, 700)
    assert hass.states.is_state("input_boolean.pump", "on")


async def test_rain_reservoir_guards_its_pump(hass, freezer):
    data = {
        "type": "rain",
        "reservoir": {**deepcopy(RESERVOIR), "unmetered_inflow": True},
        "outlet": deepcopy(OUTLET),
    }
    data["outlet"]["pump"]["switch"] = "input_boolean.outlet"
    await setup_system(hass, data)
    await put(hass, "binary_sensor.top", "on")
    assert value(hass, "sensor", "reservoir_stored") == "unknown"
    await control(hass, "reservoir_outlet_control", "active")
    await switch_on(hass, "input_boolean.outlet")
    await put(hass, "sensor.out", "1")
    await advance(hass, freezer, 60)
    assert hass.states.is_state("input_boolean.outlet", "on")
    assert value(hass, "sensor", "reservoir_outlet_status") == "pumping"
    await put(hass, "binary_sensor.bottom", "on")
    assert hass.states.is_state("input_boolean.outlet", "off")
    assert value(hass, "sensor", "reservoir_outlet_status") == "level_low"


async def test_two_wells_fill_one_reservoir(hass, freezer):
    second = deepcopy(WELL)
    second["pump"] = {**PUMP, "switch": "input_boolean.outlet", "flow": "sensor.in"}
    await setup_system(hass, BOTH, [("second", second)])
    await control(hass, "second_control", "active")
    await put(hass, "binary_sensor.top", "on")
    await advance(hass, freezer, 80)
    assert hass.states.is_state("input_boolean.outlet", "on")
    assert hass.states.is_state("input_boolean.pump", "off")
    names = {device.name for device in dr.async_get(hass).devices.values()}
    assert names == {"Garden well", "Garden reservoir", "Second"}


async def test_state_is_saved_while_running(hass, entry, freezer, hass_storage):
    hass_storage.clear()
    await advance(hass, freezer, 400)
    saved = hass_storage[f"{DOMAIN}.sys"]["data"]
    assert saved["reservoir"]["balance"]["stored"] == 1700
    assert saved["pump_well"]["state"]["samples"]


async def test_first_version_has_to_be_added_again(hass):
    old = MockConfigEntry(domain=DOMAIN, version=1, data={})
    old.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(old.entry_id)
    assert old.state is ConfigEntryState.MIGRATION_ERROR
    await hass.config_entries.async_remove(old.entry_id)


VALVES = {**BOTH, "consumers": ["input_boolean.outlet", "valve.lawn"]}


async def test_low_float_raises_the_alarm(hass, entry, freezer):
    assert value(hass, "binary_sensor", "reservoir_low_water") == "off"
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "binary_sensor.bottom", "on")
    assert value(hass, "binary_sensor", "reservoir_low_water") == "on"
    await call(hass, "switch", "turn_off", "reservoir_alarm")
    assert value(hass, "binary_sensor", "reservoir_low_water") == "off"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, "switch", "reservoir_alarm") == "off"
    await call(hass, "switch", "turn_on", "reservoir_alarm")
    assert value(hass, "binary_sensor", "reservoir_low_water") == "on"


async def test_little_stored_water_raises_the_alarm(hass, entry, freezer):
    # The reservoir is full, so 1700 l are known to be in it.
    assert value(hass, "number", "reservoir_alarm_volume") == "170.0"
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "sensor.out", "1.2")
    await advance(hass, freezer, 600)
    assert value(hass, "binary_sensor", "reservoir_low_water") == "off"
    await call(hass, "number", "set_value", "reservoir_alarm_volume", value=1600)
    assert value(hass, "binary_sensor", "reservoir_low_water") == "on"


async def test_well_alarm_is_near_the_stop_level(hass, entry, freezer):
    await call(hass, "number", "set_value", "well_alarm_margin", value=0.2)
    for level, state in ((475, "off"), (470, "on"), (479, "on"), (481, "off")):
        # Slowly, because a sudden jump would be taken for a faulty sensor.
        await advance(hass, freezer, 70)
        await put(hass, "sensor.level", str(level))
        await advance(hass, freezer, 130)
        assert value(hass, "binary_sensor", "well_low_water") == state, level


@pytest.fixture
async def valves(hass):
    """Set up a system with two open consumers and record commands for the valve."""
    calls = async_mock_service(hass, "valve", "close_valve")
    await setup_system(hass, VALVES)
    hass.states.async_set("valve.lawn", "open")
    await switch_on(hass, "input_boolean.outlet")
    return calls


async def test_consumers_are_left_alone_by_default(hass, valves, freezer):
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 120)
    assert not valves
    assert hass.states.get("input_boolean.outlet").state == "on"


async def test_consumers_are_closed_without_water(hass, valves, freezer):
    await call(hass, "switch", "turn_on", "reservoir_close_consumers")
    sensor = entity(hass, "sensor", "reservoir_reservoir_state")
    await put(hass, "binary_sensor.top", "on")
    # A float that bobs for a moment closes nothing.
    await put(hass, "binary_sensor.bottom", "on")
    await put(hass, "binary_sensor.bottom", "off")
    await advance(hass, freezer, 30)
    assert not valves
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 20)
    assert hass.states.get("input_boolean.outlet").state == "off"
    assert hass.states.get(sensor).attributes["consumers_locked"] is True
    # The valve does not react, so the command is repeated, but not all the time.
    assert len(valves) == 1
    await advance(hass, freezer, 60)
    assert len(valves) == 2
    hass.states.async_set("valve.lawn", "closed")
    # Opening one again while there is no water does not help.
    await switch_on(hass, "input_boolean.outlet")
    assert hass.states.get("input_boolean.outlet").state == "off"
    await put(hass, "binary_sensor.bottom", "off")
    await switch_on(hass, "input_boolean.outlet")
    await advance(hass, freezer, 120)
    assert hass.states.get("input_boolean.outlet").state == "on"
    assert hass.states.get(sensor).attributes["consumers_locked"] is False
    assert len(valves) == 2


async def test_doubtful_sensors_close_nothing(hass, valves, freezer):
    await call(hass, "switch", "turn_on", "reservoir_close_consumers")
    # Full and dry at once.
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 200)
    assert not valves
    assert hass.states.get("input_boolean.outlet").state == "on"


async def test_consumers_of_a_well_without_reservoir(hass, freezer):
    data = {"type": "well", "well": GUARDED_WELL, "consumers": ["input_boolean.outlet"]}
    await setup_system(hass, data)
    await call(hass, "switch", "turn_on", "well_close_consumers")
    await switch_on(hass, "input_boolean.outlet")
    for level in ("300", "150"):
        await put(hass, "sensor.level", level)
        await advance(hass, freezer, 200)
    assert hass.states.get("input_boolean.outlet").state == "on"
    await put(hass, "sensor.level", "95")
    await advance(hass, freezer, 200)
    assert hass.states.get("input_boolean.outlet").state == "off"
