"""Dialogs to add and change wells and reservoirs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, STATE_OFF, STATE_ON
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TimeSelector,
)
import voluptuous as vol

from . import const as c
from .logic import Strategy
from .runtime import Well


def _number(item: c.Tunable) -> NumberSelector:
    config = NumberSelectorConfig(
        min=item.low, max=item.high, step=item.step, mode=NumberSelectorMode.BOX
    )
    if item.unit:
        config["unit_of_measurement"] = item.unit
    return NumberSelector(config)


def _entity(domain: str | list[str], device_class: str | list[str] | None = None):
    config = EntitySelectorConfig(domain=domain)
    if device_class:
        config["device_class"] = device_class
    return EntitySelector(config)


def _choice(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=options, translation_key=key))


class _Form:
    """Builds fields that show the current values."""

    def __init__(self, values: Mapping[str, Any]) -> None:
        self.values = values

    def required(self, key: str, default: Any = vol.UNDEFINED) -> vol.Required:
        return vol.Required(key, default=self.values.get(key, default))

    def optional(self, key: str) -> vol.Optional:
        # A suggestion, unlike a default, can be cleared by the user.
        return vol.Optional(key, description={"suggested_value": self.values.get(key)})

    def numbers(self, table: Mapping[str, c.Tunable]) -> dict[vol.Marker, Any]:
        return {
            self.required(key, item.default): _number(item)
            for key, item in table.items()
        }


class WellManagementConfigFlow(ConfigFlow, domain=c.DOMAIN):
    """Create the single config entry."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the set-up; everything else is added to the entry."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Well Management", data={})

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return what can be added."""
        return {
            c.SUBENTRY_RESERVOIR: ReservoirFlow,
            c.SUBENTRY_WELL: WellFlow,
        }


class _PartFlow(ConfigSubentryFlow):
    """What the dialogs have in common."""

    _name: str
    _data: dict[str, Any]

    def _current(self) -> dict[str, Any]:
        """Return the values to start from."""
        if self.source != "reconfigure":
            return {}
        subentry = self._get_reconfigure_subentry()
        return {CONF_NAME: subentry.title, **subentry.data}

    def _finish(self) -> SubentryFlowResult:
        if self.source == "reconfigure":
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=self._name,
                data=self._data,
            )
        return self.async_create_entry(title=self._name, data=self._data)


class ReservoirFlow(_PartFlow):
    """Add or change a reservoir."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for everything at once."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (
                user_input.get(c.CONF_FULL_FLOAT)
                or user_input.get(c.CONF_RESERVOIR_LEVEL)
            ):
                errors["base"] = "no_full_detection"
            elif user_input[c.CONF_EMPTY_AT] >= user_input[c.CONF_FULL_AT]:
                errors[c.CONF_EMPTY_AT] = "empty_above_full"
            else:
                self._name = user_input.pop(CONF_NAME)
                self._data = user_input
                return self._finish()

        form = _Form(user_input or self._current())
        percent = c.Tunable(0, 0, 100, 1, "%")
        states = [STATE_ON, STATE_OFF]
        schema = {
            form.required(CONF_NAME): TextSelector(),
            form.required(c.CONF_VOLUME): _number(c.Tunable(0, 1, 1000000, 1, "L")),
            form.required(c.CONF_FILL_PERCENT, 100): _number(percent._replace(low=1)),
            form.optional(c.CONF_FULL_FLOAT): _entity(
                ["binary_sensor", "input_boolean"]
            ),
            form.required(c.CONF_FULL_STATE, STATE_ON): _choice(states, "float_state"),
            form.optional(c.CONF_EMPTY_FLOAT): _entity(
                ["binary_sensor", "input_boolean"]
            ),
            form.required(c.CONF_EMPTY_STATE, STATE_ON): _choice(states, "float_state"),
            form.optional(c.CONF_RESERVOIR_LEVEL): _entity("sensor"),
            form.required(c.CONF_FULL_AT, 95): _number(percent),
            form.required(c.CONF_EMPTY_AT, 5): _number(percent),
            form.optional(c.CONF_OUTLET_FLOW): _entity("sensor", "volume_flow_rate"),
            form.optional(c.CONF_OUTLET_TOTAL): _entity("sensor", ["water", "volume"]),
            form.optional(c.CONF_OUTLET_PUMP): _entity(["switch", "input_boolean"]),
            form.optional(c.CONF_OUTLET_POWER): _entity("sensor", "power"),
        }
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(schema), errors=errors
        )

    async_step_reconfigure = async_step_user


class WellFlow(_PartFlow):
    """Add or change a well."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for the pump and the sensors."""
        entry = self._get_entry()
        reservoirs = [
            SelectOptionDict(value=key, label=subentry.title)
            for key, subentry in entry.subentries.items()
            if subentry.subentry_type == c.SUBENTRY_RESERVOIR
        ]
        if not reservoirs:
            return self.async_abort(reason="no_reservoir")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[c.CONF_STRATEGY] != Strategy.TIMED and not user_input.get(
                c.CONF_LEVEL
            ):
                errors[c.CONF_LEVEL] = "level_required"
            elif user_input[c.CONF_LEVEL_TYPE] == c.LEVEL_FROM_TOP and not (
                user_input.get(c.CONF_WELL_DEPTH)
            ):
                errors[c.CONF_WELL_DEPTH] = "depth_required"
            else:
                self._name = user_input.pop(CONF_NAME)
                self._data = user_input
                return await self.async_step_levels()

        current = user_input or self._current()
        form = _Form(current)
        protection = _Form(current.get(c.CONF_PROTECTION, {}))
        known = {item["value"] for item in reservoirs}
        target = current.get(c.CONF_RESERVOIR)
        schema = {
            form.required(CONF_NAME): TextSelector(),
            vol.Required(
                c.CONF_RESERVOIR,
                default=target if target in known else reservoirs[0]["value"],
            ): SelectSelector(SelectSelectorConfig(options=reservoirs)),
            form.required(c.CONF_PUMP): _entity(["switch", "input_boolean"]),
            form.required(c.CONF_STRATEGY, Strategy.ADAPTIVE): _choice(
                [*Strategy], "strategy"
            ),
            form.optional(c.CONF_LEVEL): _entity("sensor"),
            form.required(c.CONF_LEVEL_TYPE, c.LEVEL_COLUMN): _choice(
                [c.LEVEL_COLUMN, c.LEVEL_FROM_TOP], "level_type"
            ),
            form.optional(c.CONF_WELL_DEPTH): _number(
                c.Tunable(0, 0.1, 500, 0.01, "m")
            ),
            form.optional(c.CONF_FLOW): _entity("sensor", "volume_flow_rate"),
            form.optional(c.CONF_TOTAL): _entity("sensor", ["water", "volume"]),
            form.optional(c.CONF_POWER): _entity("sensor", "power"),
            form.optional(c.CONF_ECONOMY_ENTITY): _entity(
                ["binary_sensor", "input_boolean", "schedule", "switch"]
            ),
            vol.Required(c.CONF_PROTECTION): section(
                vol.Schema(protection.numbers(c.PROTECTION)), {"collapsed": True}
            ),
        }
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(schema), errors=errors
        )

    async_step_reconfigure = async_step_user

    def _current_settings(self) -> dict[str, Any]:
        """Return the settings in use, including changes made by entities."""
        if self.source != "reconfigure":
            return {}
        subentry = self._get_reconfigure_subentry()
        settings = dict(subentry.data.get(c.CONF_SETTINGS, {}))
        if well := self._running_well():
            settings.update(well.runtime_settings)
        return settings

    def _running_well(self) -> Well | None:
        """Return the well that is being changed, if it is loaded."""
        entry = self._get_entry()
        if self.source != "reconfigure" or entry.state is not ConfigEntryState.LOADED:
            return None
        return entry.runtime_data.wells.get(
            self._get_reconfigure_subentry().subentry_id
        )

    async def async_step_levels(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask when the pump starts and stops."""
        strategy = self._data[c.CONF_STRATEGY]
        errors: dict[str, str] = {}
        if user_input is not None:
            if strategy != Strategy.TIMED and user_input["stop_level"] <= 0:
                errors["stop_level"] = "stop_level_zero"
            elif strategy == Strategy.FIXED and (
                user_input["start_level"]
                < user_input["stop_level"] + user_input["min_spread"]
            ):
                errors["start_level"] = "start_too_low"
            else:
                self._data[c.CONF_SETTINGS] = user_input
                if well := self._running_well():
                    well.apply_form(user_input)
                return self._finish()

        form = _Form(user_input or self._current_settings())
        if strategy == Strategy.TIMED:
            fields = form.numbers(c.TIMED)
        else:
            start = "start_level" if strategy == Strategy.FIXED else "start_offset"
            fields = {
                form.required(start, c.LEVELS[start].default): _number(c.LEVELS[start]),
                # No default: a wrong guess could let the pump run dry.
                form.required("stop_level"): _number(c.LEVELS["stop_level"]),
                form.required("min_spread", c.LEVELS["min_spread"].default): _number(
                    c.LEVELS["min_spread"]
                ),
            }
        fields[form.required("rest_start", "00:00:00")] = TimeSelector()
        fields[form.required("rest_end", "00:00:00")] = TimeSelector()
        return self.async_show_form(
            step_id="levels", data_schema=vol.Schema(fields), errors=errors
        )
