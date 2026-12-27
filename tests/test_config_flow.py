"""Tests of the dialogs."""

from copy import deepcopy
import json
from pathlib import Path

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
import pytest

from custom_components.well_management.const import DOMAIN

from .test_init import (
    GUARDED_WELL,
    OUTLET,
    RESERVOIR,
    WELL,
    call,
    value,
)
from .test_init import entry as entry  # noqa: PLC0414  (fixture)

FOLDER = Path("custom_components/well_management")


@pytest.fixture(autouse=True)
def sources(hass):
    hass.states.async_set("sensor.level", "7", {"unit_of_measurement": "m"})


def parts(well):
    """Split a stored well into the answers of the dialog."""
    data = deepcopy(well)
    first = {k: data[k] for k in ("gauge", "pump", "diameter") if k in data}
    levels = {**data["settings"], "protection": data["protection"]}
    return first, {"strategy": data["strategy"]}, levels


async def begin(hass, kind):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    return await flow.async_configure(
        result["flow_id"], {"name": "Garden", "type": kind}
    )


async def answer(hass, result, *steps):
    for step in steps:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], step)
    await hass.async_block_till_done()
    return result


async def test_well_with_reservoir(hass):
    result = await begin(hass, "well_reservoir")
    assert result["step_id"] == "well"
    first, strategy, levels = parts(WELL)
    result = await answer(hass, result, first)
    assert result["step_id"] == "strategy"
    result = await answer(hass, result, strategy, {**levels, "stop_level": 0})
    assert result["errors"] == {"stop_level": "stop_level_zero"}
    result = await answer(hass, result, levels)
    assert result["step_id"] == "reservoir"
    broken = deepcopy(RESERVOIR)
    broken["gauge"].pop("high_float")
    result = await answer(hass, result, broken)
    assert result["errors"] == {"base": "no_full_detection"}
    result = await answer(hass, result, deepcopy(RESERVOIR), deepcopy(OUTLET))
    assert result["step_id"] == "consumers"
    result = await answer(hass, result, {"consumers": ["input_boolean.pump"]})
    assert result["errors"] == {"base": "consumer_is_pump"}
    result = await answer(hass, result, {"consumers": ["valve.lawn"]})
    assert result["step_id"] == "irrigation"
    irrigation = {"use": True, "rain": "binary_sensor.rain", "weather": "weather.home"}
    result = await answer(hass, result, irrigation)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        "irrigation": irrigation,
        "consumers": ["valve.lawn"],
        "type": "well_reservoir",
        "well": WELL,
        "reservoir": RESERVOIR,
        "outlet": OUTLET,
    }
    assert result["result"].runtime_data.reservoir.wells


async def test_titles_tell_the_step(hass):
    def step(result):
        return result["description_placeholders"]["step"]

    result = await begin(hass, "well_reservoir")
    assert step(result) == " (2/7)"
    first, strategy, levels = parts(WELL)
    seen = []
    for answers in (first, strategy, levels, deepcopy(RESERVOIR), deepcopy(OUTLET)):
        result = await answer(hass, result, answers)
        seen.append(step(result))
    assert seen == [" (3/7)", " (4/7)", " (5/7)", " (6/7)", " (7/7)"]
    assert step(await begin(hass, "rain")) == " (2/4)"

    # Without a level sensor there is no choice of the start level.
    first["gauge"] = {**first["gauge"], "low_float": "binary_sensor.low"}
    del first["gauge"]["level"]
    result = await answer(hass, await begin(hass, "well"), first)
    assert (result["step_id"], step(result)) == ("levels", " (3/4)")


async def test_named_well(hass):
    first, strategy, levels = parts(WELL)
    result = await begin(hass, "well_reservoir")
    result = await answer(
        hass,
        result,
        {"name": "Borehole", **first},
        strategy,
        levels,
        deepcopy(RESERVOIR),
        deepcopy(OUTLET),
        {},
    )
    assert result["title"] == "Garden"
    names = {device.name for device in dr.async_get(hass).devices.values()}
    assert names == {"Borehole", "Garden reservoir"}
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "reconfigure", "entry_id": result["result"].entry_id},
    )
    result = await answer(hass, result, {"next_step_id": "change_well"})
    assert result["description_placeholders"] == {"step": ""}


async def test_well_alone_asks_for_no_reservoir(hass):
    result = await begin(hass, "well")
    result = await answer(hass, result, *parts(GUARDED_WELL), {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert set(result["data"]) == {"type", "well", "consumers"}


async def test_rain_asks_for_no_well(hass):
    result = await begin(hass, "rain")
    assert result["step_id"] == "reservoir"
    data = {k: v for k, v in deepcopy(RESERVOIR).items() if k != "unmetered_inflow"}
    data["gauge"].pop("high_float")
    result = await answer(hass, result, data, deepcopy(OUTLET), {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["reservoir"]["unmetered_inflow"] is True


async def test_systems_are_independent(hass):
    for _ in range(2):
        result = await answer(hass, await begin(hass, "well"), *parts(GUARDED_WELL), {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


@pytest.mark.parametrize(
    ("gauge", "unit", "error"),
    [
        ({}, None, "nothing_chosen"),
        ({"high_float": "binary_sensor.top"}, None, "low_required"),
        ({"level": "sensor.level", "level_type": "from_top"}, "m", "height_required"),
        ({"level": "sensor.level"}, "%", "height_required"),
        ({"level": "sensor.level"}, "L", "diameter_required"),
        ({"level": "sensor.level"}, "°C", "unknown_unit"),
    ],
)
async def test_missing_answers(hass, gauge, unit, error):
    hass.states.async_set("sensor.level", "7", {"unit_of_measurement": unit})
    base = {"level_type": "column", "low_state": "on", "high_state": "on"}
    pump = {"dry_protected": False, "self_stopping": False}
    if error == "low_required":
        pump["switch"] = "input_boolean.pump"
    result = await begin(hass, "well")
    result = await answer(hass, result, {"gauge": {**base, **gauge}, "pump": pump})
    assert result["errors"] == {"base": error}


@pytest.mark.parametrize(
    ("key", "unit", "error"),
    [
        ("flow", "l/min", None),
        ("flow", "m3/h", None),
        ("flow", None, None),
        ("flow", "bar", "flow_unit"),
        ("total", "l", None),
        ("total", "kWh", "total_unit"),
        ("power", "W", None),
        ("power", "A", "power_unit"),
    ],
)
async def test_meters_without_device_class(hass, key, unit, error):
    """Home-made sensors have no device class and spell units freely."""
    hass.states.async_set("sensor.meter", "3", {"unit_of_measurement": unit})
    pump = {"dry_protected": True, "self_stopping": True, key: "sensor.meter"}
    first = {**parts(WELL)[0], "pump": pump}
    result = await answer(hass, await begin(hass, "well_reservoir"), first)
    assert result["errors"] == ({"base": error} if error else {}) or (
        error is None and result["step_id"] == "strategy"
    )

    result = await begin(hass, "rain")
    data = {k: v for k, v in deepcopy(RESERVOIR).items() if k != "unmetered_inflow"}
    outlet = {**deepcopy(OUTLET), "pump": pump}
    result = await answer(hass, result, data, outlet)
    if error:
        assert result["errors"] == {"base": error}
    else:
        result = await answer(hass, result, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        found = result["result"].runtime_data.reservoir.pump
        if key == "flow":
            assert found.flow == pytest.approx(50 if unit == "m3/h" else 3)


async def test_well_with_floats_only(hass):
    first, _, levels = parts(WELL)
    first["gauge"].pop("level")
    first["gauge"]["low_float"] = "binary_sensor.low"
    result = await answer(hass, await begin(hass, "well_reservoir"), first)
    assert result["step_id"] == "levels"
    names = {str(key) for key in result["data_schema"].schema}
    assert "float_rest" in names and "stop_level" not in names
    settings = {
        "float_rest": 30,
        "rest_start": "00:00:00",
        "rest_end": "00:00:00",
        "protection": levels["protection"],
    }
    result = await answer(
        hass, result, settings, deepcopy(RESERVOIR), deepcopy(OUTLET), {}
    )
    pump = result["result"].runtime_data.wells[0].pump
    assert pump.settings.strategy == "floats"
    assert pump.settings.float_rest == 1800


async def test_reconfigure_starts_from_current_values(hass, entry):  # noqa: F811
    await call(hass, "number", "set_value", "well_stop_level", value=4.0)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    first, strategy, levels = parts(WELL)
    result = await answer(hass, result, {"next_step_id": "change_well"})
    result = await answer(hass, result, first, strategy)
    shown = {
        str(key): key.default()
        for key in result["data_schema"].schema
        if str(key) in ("stop_level", "start_offset")
    }
    assert shown == {"stop_level": 4.0, "start_offset": 0.5}
    # Going back to the value the dialog had originally must work too.
    result = await answer(hass, result, levels)
    assert result["reason"] == "reconfigure_successful"
    assert value(hass, "number", "well_stop_level") == "4.5"


@pytest.mark.parametrize("part", ["change_reservoir", "change_outlet"])
async def test_reconfigure_other_parts(hass, entry, part):  # noqa: F811
    result = await entry.start_reconfigure_flow(hass)
    data = deepcopy(RESERVOIR if part == "change_reservoir" else OUTLET)
    if part == "change_reservoir":
        data["volume"] = 3000
    result = await answer(hass, result, {"next_step_id": part}, data)
    assert result["reason"] == "reconfigure_successful"
    if part == "change_reservoir":
        assert entry.runtime_data.reservoir.volume == 3000


async def test_consumers_can_be_changed_later(hass, entry):  # noqa: F811
    assert entry.runtime_data.consumers == []
    for answers, stored in (({"consumers": ["switch.a"]}, ["switch.a"]), ({}, [])):
        result = await entry.start_reconfigure_flow(hass)
        menu = {"next_step_id": "change_consumers"}
        result = await answer(hass, result, menu, answers)
        assert result["reason"] == "reconfigure_successful"
        assert entry.runtime_data.consumers == stored


async def test_irrigation_can_be_changed_later(hass, entry):  # noqa: F811
    result = await entry.start_reconfigure_flow(hass)
    assert "change_irrigation" not in result["menu_options"]
    menu = {"next_step_id": "change_consumers"}
    await answer(hass, result, menu, {"consumers": ["switch.a"]})
    for use in (True, False):
        result = await entry.start_reconfigure_flow(hass)
        menu = {"next_step_id": "change_irrigation"}
        result = await answer(hass, result, menu, {"use": use})
        assert result["reason"] == "reconfigure_successful"
        assert bool(entry.runtime_data.irrigation) is use


async def test_additional_well(hass, entry):  # noqa: F811
    flow = hass.config_entries.subentries
    result = await flow.async_init((entry.entry_id, "well"), context={"source": "user"})
    first, strategy, levels = parts(WELL)
    for step in ({"name": "Second", **first}, strategy, levels):
        result = await flow.async_configure(result["flow_id"], step)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert len(entry.runtime_data.wells) == 2
    key = next(iter(entry.subentries))
    result = await entry.start_subentry_reconfigure_flow(hass, key)
    for step in (first, strategy, {**levels, "stop_level": 3}):
        result = await flow.async_configure(result["flow_id"], step)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert value(hass, "number", f"{key}_stop_level") == "3.0"


def test_translations_match():
    def keys(data, path=""):
        if not isinstance(data, dict):
            return {path}
        return set().union(*(keys(v, f"{path}.{k}") for k, v in data.items()))

    texts = [
        json.loads((FOLDER / name).read_text(encoding="utf-8"))
        for name in ("strings.json", "translations/en.json", "translations/sk.json")
    ]
    assert texts[0] == texts[1]
    assert keys(texts[1]) == keys(texts[2])
