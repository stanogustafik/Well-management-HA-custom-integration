"""Actions that change the irrigation plan."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import WEEKDAYS
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .const import DOMAIN
from .irrigation import Irrigation

ENTRY = {vol.Required("config_entry"): cv.string}
ZONE = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("minutes"): vol.All(vol.Coerce(float), vol.Range(min=0, max=600)),
        vol.Optional("order", default=1): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=99)
        ),
    }
)
SAVE = {
    **ENTRY,
    vol.Optional("program"): cv.string,
    vol.Required("name"): vol.All(cv.string, vol.Length(min=1, max=60)),
    vol.Required("start"): cv.time,
    vol.Required("days"): cv.weekdays,
    vol.Required("zones"): vol.All(cv.ensure_list, [ZONE]),
}


def _irrigation(call: ServiceCall) -> Irrigation:
    entry = call.hass.config_entries.async_get_entry(call.data["config_entry"])
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
        or entry.runtime_data.irrigation is None
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_irrigation"
        )
    return entry.runtime_data.irrigation


async def _save_program(call: ServiceCall) -> ServiceResponse:
    days = [WEEKDAYS.index(day) for day in call.data["days"]]
    return {"program": _irrigation(call).save_program({**call.data, "days": days})}


async def _delete_program(call: ServiceCall) -> None:
    _irrigation(call).delete_program(call.data["program"])


async def _run_program(call: ServiceCall) -> None:
    _irrigation(call).run_program(call.data["program"])


async def _stop(call: ServiceCall) -> None:
    _irrigation(call).stop()


async def _next_step(call: ServiceCall) -> None:
    _irrigation(call).next_step()


async def _skip_program(call: ServiceCall) -> None:
    data = call.data
    _irrigation(call).skip_program(data["program"], data["date"], data["skip"])


async def _set_flow(call: ServiceCall) -> None:
    _irrigation(call).set_flow(call.data["zone"], call.data.get("flow"))


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    program = {**ENTRY, vol.Required("program"): cv.string}
    skip = {
        **program,
        vol.Required("date"): cv.date,
        vol.Optional("skip", default=True): cv.boolean,
    }
    flow = {
        **ENTRY,
        vol.Required("zone"): cv.entity_id,
        vol.Optional("flow"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1000)),
    }
    hass.services.async_register(
        DOMAIN,
        "save_program",
        _save_program,
        vol.Schema(SAVE),
        supports_response=SupportsResponse.OPTIONAL,
    )
    for name, action, schema in (
        ("delete_program", _delete_program, program),
        ("run_program", _run_program, program),
        ("stop_irrigation", _stop, ENTRY),
        ("next_step", _next_step, ENTRY),
        ("skip_program", _skip_program, skip),
        ("set_flow", _set_flow, flow),
    ):
        hass.services.async_register(DOMAIN, name, action, vol.Schema(schema))
