"""Tests of the irrigation with a running Home Assistant."""

from datetime import timedelta

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
import voluptuous as vol

from custom_components.well_management.const import DOMAIN

from .test_init import BOTH, advance, call, entity, issue, put, setup_system, value

ZONES = ["input_boolean.a", "input_boolean.b", "input_boolean.c"]
A, B, C = ZONES
CONFIG = {
    "use": True,
    "rain": "binary_sensor.rain",
    "wet": "binary_sensor.wet",
    "weather": "weather.home",
}
# A Wednesday, in the time zone of the tests.
START = "2026-07-01 04:59:30-07:00"


async def act(hass, service, response=False, **data):
    result = await hass.services.async_call(
        DOMAIN,
        service,
        {"config_entry": "sys", **data},
        blocking=True,
        return_response=response,
    )
    await hass.async_block_till_done()
    return result


async def plan(hass, zones=((A, 10, 1), (B, 5, 1), (C, 20, 2)), start="05:00", **data):
    items = [{"entity_id": z, "minutes": m, "order": o} for z, m, o in zones]
    data = {"name": "Lawns", "start": start, "days": ["wed"], "zones": items, **data}
    return (await act(hass, "save_program", response=True, **data))["program"]


def watered(hass):
    return [zone[-1] for zone in ZONES if hass.states.get(zone).state == "on"]


def info(hass):
    return hass.states.get(entity(hass, "sensor", "irrigation_irrigation")).attributes


@pytest.fixture
def forecast(hass):
    """Provide a weather service."""
    data = []

    async def _answer(request):
        assert request.data["type"] == "hourly"
        return {"weather.home": {"forecast": data}}

    hass.services.async_register(
        "weather", "get_forecasts", _answer, supports_response=SupportsResponse.ONLY
    )
    hass.states.async_set(
        "weather.home", "sunny", {"supported_features": 2, "precipitation_unit": "in"}
    )
    return data


@pytest.fixture
async def system(hass, freezer, forecast):
    """Set up a system with a plan for today at five."""
    freezer.move_to(START)
    hass.states.async_set("binary_sensor.rain", "off")
    hass.states.async_set("binary_sensor.wet", "off")
    await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"a": {}, "b": {}, "c": {}, "pump": {}, "outlet": {}}},
    )
    return await setup_system(hass, {**BOTH, "consumers": ZONES, "irrigation": CONFIG})


async def test_program_runs_by_the_clock(hass, system, freezer):
    await plan(hass)
    assert value(hass, "sensor", "irrigation_next_start") == "2026-07-01T12:00:00+00:00"
    assert watered(hass) == []
    await advance(hass, freezer, 40)
    assert watered(hass) == ["a", "b"]
    assert value(hass, "sensor", "irrigation_irrigation") == "watering"
    await advance(hass, freezer, 5 * 60)
    assert watered(hass) == ["a"]
    await advance(hass, freezer, 5 * 60)
    assert watered(hass) == ["c"]
    assert info(hass)["runs"][0]["ends"] == "2026-07-01T05:30:00-07:00"
    await advance(hass, freezer, 20 * 60)
    assert watered(hass) == []
    assert value(hass, "sensor", "irrigation_irrigation") == "ready"
    assert [item["result"] for item in info(hass)["history"]] == ["done"]
    assert value(hass, "sensor", "irrigation_next_start") == "2026-07-08T12:00:00+00:00"


@pytest.mark.parametrize(
    ("sensor", "switch", "reason"),
    [("rain", "skip_rain", "rain"), ("wet", "skip_wet", "wet")],
)
async def test_weather_prevents_a_start(hass, system, freezer, sensor, switch, reason):
    await plan(hass)
    await plan(hass, start="05:10")
    await put(hass, f"binary_sensor.{sensor}", "on")
    assert info(hass)["blocked"] == reason
    await advance(hass, freezer, 60)
    assert watered(hass) == []
    assert [i["result"] for i in info(hass)["history"]] == [reason]
    await call(hass, "switch", "turn_off", f"irrigation_{switch}")
    await call(hass, "switch", "turn_off", "irrigation_stop_rain")
    await advance(hass, freezer, 600)
    assert watered(hass) == ["a", "b"]


async def test_forecast_prevents_a_start(hass, system, freezer, forecast):
    at = dt_util.now() + timedelta(hours=6)
    forecast.append({"datetime": at.isoformat(), "precipitation": 0.25})
    await plan(hass)
    await advance(hass, freezer, 20 * 60)
    # The forecast of the start is only as old as a quarter of an hour.
    assert info(hass)["expected_rain"] == pytest.approx(6.3, abs=0.1)
    await plan(hass, start="05:21")
    assert info(hass)["blocked"] == "forecast"
    await call(hass, "number", "set_value", "irrigation_forecast_rain", value=8)
    assert info(hass)["blocked"] is None
    await call(hass, "number", "set_value", "irrigation_forecast_rain", value=5)
    await call(hass, "number", "set_value", "irrigation_forecast_hours", value=3)
    assert info(hass)["blocked"] is None


async def test_rain_stops_a_program(hass, system, freezer):
    program = await plan(hass)
    await advance(hass, freezer, 60)
    await put(hass, "binary_sensor.rain", "on")
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "rain"

    # Whoever starts it in the rain means it, but the next rain stops it again.
    await act(hass, "run_program", program=program)
    await advance(hass, freezer, 30)
    assert watered(hass) == ["a", "b"]
    await put(hass, "binary_sensor.rain", "off")
    await put(hass, "binary_sensor.rain", "on")
    assert watered(hass) == []


async def test_no_water_no_irrigation(hass, system, freezer):
    program = await plan(hass)
    await advance(hass, freezer, 60)
    assert watered(hass) == ["a", "b"]
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 20)
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "water"
    with pytest.raises(ServiceValidationError):
        await act(hass, "run_program", program=program)


async def test_little_water_is_no_reason_not_to_start(hass, system, freezer):
    # Full is 1700 litres.
    await plan(hass, zones=((A, 60, 1),))
    await act(hass, "set_flow", zone=A, flow=100)
    assert info(hass)["blocked"] is None
    await advance(hass, freezer, 60)
    assert watered(hass) == ["a"]


async def test_empty_reservoir_prevents_a_start(hass, system, freezer):
    await plan(hass, start="05:01")
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 20)
    assert info(hass)["blocked"] == "water"
    await call(hass, "switch", "turn_off", "irrigation_check_water")
    assert info(hass)["blocked"] is None
    await call(hass, "switch", "turn_on", "irrigation_check_water")
    await advance(hass, freezer, 90)
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "water"


async def test_zone_without_water_is_first_next_time(hass, system, freezer):
    program = await plan(hass, zones=((A, 1, 1), (B, 10, 2), (C, 10, 3)))
    await advance(hass, freezer, 150)
    assert watered(hass) == ["b"]
    await put(hass, "binary_sensor.top", "on")
    await put(hass, "binary_sensor.bottom", "on")
    await advance(hass, freezer, 20)
    assert info(hass)["waiting"] == [C, B]
    assert await hass.config_entries.async_reload("sys")
    await hass.async_block_till_done()
    await put(hass, "binary_sensor.bottom", "off")
    await act(hass, "run_program", program=program)
    assert watered(hass) == ["c"]
    await advance(hass, freezer, 22 * 60)
    assert info(hass)["history"][-1]["result"] == "done"
    assert info(hass)["waiting"] == []


async def test_flow_is_learned_from_a_zone_alone(hass, system, freezer):
    await plan(hass)
    await advance(hass, freezer, 40)
    await put(hass, "sensor.out", "1.2")
    await advance(hass, freezer, 4 * 60)
    zones = {item["entity_id"]: item for item in info(hass)["zones"]}
    assert zones[A]["flow"] is None
    await advance(hass, freezer, 3 * 60)
    zones = {item["entity_id"]: item for item in info(hass)["zones"]}
    assert (zones[A]["flow"], zones[A]["entered"]) == (20, False)
    assert zones[B]["flow"] is None
    assert info(hass)["runs"][0]["litres"] > 100


async def test_user_closes_a_valve_or_moves_on(hass, system, freezer):
    await plan(hass)
    await advance(hass, freezer, 60)
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": A})
    await advance(hass, freezer, 60)
    assert watered(hass) == ["b"]
    await act(hass, "next_step")
    assert watered(hass) == ["c"]
    await call(hass, "button", "press", "irrigation_stop")
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "manual"


async def test_other_open_valves_are_left_alone(hass, system, freezer):
    await plan(hass, zones=((A, 1, 1),))
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": C})
    await advance(hass, freezer, 5 * 60)
    assert watered(hass) == ["c"]


async def test_skipped_and_turned_off(hass, system, freezer):
    program = await plan(hass)
    await act(hass, "skip_program", program=program, date="2026-07-01")
    assert info(hass)["next_start"].startswith("2026-07-08")
    await act(hass, "skip_program", program=program, date="2026-07-01", skip=False)
    assert info(hass)["next_start"].startswith("2026-07-01")
    await call(hass, "switch", "turn_off", "irrigation_enabled")
    assert value(hass, "sensor", "irrigation_irrigation") == "off"
    await advance(hass, freezer, 60)
    assert watered(hass) == []
    # Turning it on does not make up for the start.
    await call(hass, "switch", "turn_on", "irrigation_enabled")
    await advance(hass, freezer, 60)
    assert watered(hass) == []


async def test_programs_can_be_changed(hass, system):
    program = await plan(hass)
    assert await plan(hass, program=program, name="Other") == program
    assert [item["name"] for item in info(hass)["programs"]] == ["Other"]
    with pytest.raises(ServiceValidationError):
        await plan(hass, zones=(("input_boolean.pump", 5, 1),))
    with pytest.raises(ServiceValidationError):
        await plan(hass, program="nothing")
    with pytest.raises(vol.Invalid):
        await plan(hass, days=["someday"])
    with pytest.raises(ServiceValidationError):
        await act(hass, "stop_irrigation", config_entry="nothing")
    await act(hass, "run_program", program=program)
    assert watered(hass) == ["a", "b"]
    await act(hass, "delete_program", program=program)
    assert watered(hass) == []
    assert info(hass)["programs"] == []


async def test_reload_closes_the_valves_and_keeps_the_plan(hass, system, freezer):
    await plan(hass)
    await call(hass, "number", "set_value", "irrigation_capacity", value=30)
    await advance(hass, freezer, 60)
    assert await hass.config_entries.async_reload("sys")
    await hass.async_block_till_done()
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "interrupted"
    assert len(info(hass)["programs"]) == 1
    assert value(hass, "number", "irrigation_capacity") == "30.0"
    await advance(hass, freezer, 60)
    assert watered(hass) == []


async def test_plan_survives_turning_irrigation_off(hass, system):
    await plan(hass)
    for use in (False, True):
        data = {**system.data, "irrigation": {**CONFIG, "use": use}}
        hass.config_entries.async_update_entry(system, data=data)
        await hass.async_block_till_done()
    assert len(info(hass)["programs"]) == 1


async def test_valves_are_closed_after_a_crash(hass, freezer, forecast, hass_storage):
    freezer.move_to(START)
    now = dt_util.now()
    begun = (now - timedelta(hours=1)).isoformat()
    run = {
        "program": "p",
        "name": "Lawns",
        "steps": [{A: 600}],
        "started": begun,
        "step_started": begun,
    }
    hass_storage[f"{DOMAIN}.sys"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.sys",
        "data": {
            "irrigation": {
                "runs": [run],
                "valves": {A: {"commanded": begun, "seen": True, "closing": 0}},
                "checked": begun,
            }
        },
    }
    states = {"a": {"initial": True}, "b": {}, "c": {}, "pump": {}, "outlet": {}}
    await async_setup_component(hass, "input_boolean", {"input_boolean": states})
    assert watered(hass) == ["a"]
    await setup_system(hass, {**BOTH, "consumers": ZONES, "irrigation": CONFIG})
    assert watered(hass) == []
    assert info(hass)["history"][-1]["result"] == "interrupted"


async def test_valve_that_does_not_close_is_reported(hass, forecast, freezer):
    freezer.move_to(START)
    calls = []

    async def _move(request):
        calls.append(request.service)
        if request.service == "open_valve":
            hass.states.async_set("valve.lawn", "open")

    for service in ("open_valve", "close_valve"):
        hass.services.async_register("valve", service, _move)
    hass.states.async_set("valve.lawn", "closed")
    data = {**BOTH, "consumers": ["valve.lawn"], "irrigation": {"use": True}}
    await setup_system(hass, data)
    await plan(hass, zones=(("valve.lawn", 1, 1),))
    await advance(hass, freezer, 60)
    assert calls == ["open_valve"]
    await advance(hass, freezer, 4 * 60)
    assert calls.count("close_valve") > 4
    assert issue(hass, "valve_valve.lawn")
    hass.states.async_set("valve.lawn", "closed")
    await advance(hass, freezer, 10)
    assert not issue(hass, "valve_valve.lawn")
