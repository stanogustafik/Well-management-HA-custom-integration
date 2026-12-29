"""Dialogs to add and change water systems."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    SOURCE_IMPORT,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_NAME,
    PERCENTAGE,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)
from homeassistant.util.unit_conversion import (
    DistanceConverter,
    PowerConverter,
    VolumeConverter,
    VolumeFlowRateConverter,
)
import voluptuous as vol

from . import const as c
from .logic import Strategy
from .runtime import Pump
from .takeover import former_entries, new_entry
from .units import find_unit, is_known


def _number(item: c.Tunable) -> NumberSelector:
    config = NumberSelectorConfig(
        min=item.low, max=item.high, step=item.step, mode=NumberSelectorMode.BOX
    )
    if item.unit:
        config["unit_of_measurement"] = item.unit
    return NumberSelector(config)


def _entity(domain: str | list[str]) -> EntitySelector:
    # No device class: home-made sensors often have none and would not be offered.
    return EntitySelector(EntitySelectorConfig(domain=domain))


METERS = {
    c.CONF_FLOW: VolumeFlowRateConverter,
    c.CONF_TOTAL: VolumeConverter,
    c.CONF_POWER: PowerConverter,
}


def _pump_error(hass: HomeAssistant, pump: Mapping[str, Any]) -> str | None:
    """Return why a meter of the pump cannot be understood."""
    for key, converter in METERS.items():
        if key in pump and not is_known(hass.states.get(pump[key]), converter):
            return f"{key}_unit"
    return None


def _choice(options: list[str], key: str, as_list: bool = False) -> SelectSelector:
    mode = SelectSelectorMode.LIST if as_list else SelectSelectorMode.DROPDOWN
    return SelectSelector(
        SelectSelectorConfig(options=options, translation_key=key, mode=mode)
    )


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

    def section(self, key: str) -> _Form:
        return _Form(self.values.get(key, {}))


FLOAT = ["binary_sensor", "input_boolean"]
SWITCH = ["switch", "input_boolean"]
WEATHER = "weather"
CONSUMER = ["switch", "valve", "input_boolean"]
STATES = [STATE_ON, STATE_OFF]


def _gauge_section(form: _Form) -> section:
    inner = form.section(c.CONF_GAUGE)
    return section(
        vol.Schema(
            {
                inner.optional(c.CONF_LEVEL): _entity("sensor"),
                inner.required(c.CONF_LEVEL_TYPE, c.LEVEL_COLUMN): _choice(
                    [c.LEVEL_COLUMN, c.LEVEL_FROM_TOP], "level_type"
                ),
                inner.optional(c.CONF_HEIGHT): _number(
                    c.Tunable(0, 0.1, 500, 0.01, "m")
                ),
                inner.optional(c.CONF_LOW_FLOAT): _entity(FLOAT),
                inner.required(c.CONF_LOW_STATE, STATE_ON): _choice(
                    STATES, "float_state"
                ),
                inner.optional(c.CONF_HIGH_FLOAT): _entity(FLOAT),
                inner.required(c.CONF_HIGH_STATE, STATE_ON): _choice(
                    STATES, "float_state"
                ),
            }
        ),
        {"collapsed": False},
    )


def _pump_section(form: _Form) -> section:
    inner = form.section(c.CONF_PUMP)
    return section(
        vol.Schema(
            {
                inner.optional(c.CONF_SWITCH): _entity(SWITCH),
                inner.required(c.CONF_DRY_PROTECTED, False): BooleanSelector(),
                inner.required(c.CONF_SELF_STOPPING, False): BooleanSelector(),
                inner.optional(c.CONF_FLOW): _entity("sensor"),
                inner.optional(c.CONF_TOTAL): _entity("sensor"),
                inner.optional(c.CONF_POWER): _entity("sensor"),
            }
        ),
        {"collapsed": False},
    )


def _protection_section(form: _Form, table: Mapping[str, c.Tunable]) -> section:
    inner = form.section(c.CONF_PROTECTION)
    return section(vol.Schema(inner.numbers(table)), {"collapsed": True})


class _WellSteps:
    """The steps of a well, shared by a new system and an additional well."""

    _part: dict[str, Any]
    _fills: bool

    def _step(self, step_id: str) -> dict[str, str]:
        """Return the placeholders for the title of a step."""
        return {}

    def _name_field(self, form: _Form) -> dict[vol.Marker, Any]:
        """Return the field for the name of the well, if it needs one."""
        raise NotImplementedError

    def _gauge_error(self, gauge: Mapping[str, Any], litres: bool) -> str | None:
        """Return why the numeric sensor cannot be understood."""
        if not (entity_id := gauge.get(c.CONF_LEVEL)):
            return None
        state = self.hass.states.get(entity_id)
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
        height = gauge.get(c.CONF_HEIGHT)
        if gauge[c.CONF_LEVEL_TYPE] == c.LEVEL_FROM_TOP and not height:
            return "height_required"
        if unit == PERCENTAGE or (unit and find_unit(unit, VolumeConverter)):
            if unit == PERCENTAGE:
                return None if litres or height else "height_required"
            known = litres or self._part.get(c.CONF_DIAMETER)
            return None if known else "diameter_required"
        if litres and not height:
            return "height_required"
        if unit is None or unit in DistanceConverter.VALID_UNITS:
            return None
        return "unknown_unit"

    async def async_step_well(self, user_input: dict[str, Any] | None = None) -> Any:
        """Ask for the sensors and the pump."""
        error = None
        if user_input is not None:
            kept = (c.CONF_STRATEGY, c.CONF_SETTINGS, c.CONF_PROTECTION)
            old = {key: self._part[key] for key in kept if key in self._part}
            self._part = {**old, **user_input}
            gauge, pump = user_input[c.CONF_GAUGE], user_input[c.CONF_PUMP]
            entities = (
                gauge.get(c.CONF_LEVEL),
                gauge.get(c.CONF_LOW_FLOAT),
                *(pump.get(key) for key in (c.CONF_SWITCH, c.CONF_FLOW, c.CONF_POWER)),
            )
            if not any(entities):
                error = "nothing_chosen"
            elif gauge.get(c.CONF_HIGH_FLOAT) and not any(entities[:2]):
                error = "low_required"
            else:
                error = self._gauge_error(gauge, litres=False) or _pump_error(
                    self.hass, pump
                )
            if error is None:
                return await self.async_step_strategy()

        form = _Form(self._part)
        schema = {
            **self._name_field(form),
            vol.Required(c.CONF_GAUGE): _gauge_section(form),
            vol.Required(c.CONF_PUMP): _pump_section(form),
            form.optional(c.CONF_DIAMETER): _number(c.Tunable(0, 0.05, 20, 0.01, "m")),
        }
        return self.async_show_form(
            step_id="well",
            data_schema=vol.Schema(schema),
            description_placeholders=self._step("well"),
            errors={"base": error} if error else {},
        )

    async def async_step_strategy(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Ask how the levels are found, if there is a choice."""
        gauge = self._part[c.CONF_GAUGE]
        if user_input is not None:
            self._part[c.CONF_STRATEGY] = user_input[c.CONF_STRATEGY]
            return await self.async_step_levels()
        if gauge.get(c.CONF_LEVEL):
            default = Strategy.ADAPTIVE if self._fills else Strategy.FIXED
            current = self._part.get(c.CONF_STRATEGY)
            options = [Strategy.ADAPTIVE, Strategy.FIXED]
            form = _Form({c.CONF_STRATEGY: current if current in options else default})
            return self.async_show_form(
                step_id="strategy",
                description_placeholders=self._step("strategy"),
                data_schema=vol.Schema(
                    {
                        form.required(c.CONF_STRATEGY): _choice(
                            [*options], "strategy", as_list=True
                        )
                    }
                ),
            )
        if gauge.get(c.CONF_LOW_FLOAT):
            strategy = Strategy.FLOATS
        elif self._fills and self._part[c.CONF_PUMP].get(c.CONF_SWITCH):
            strategy = Strategy.TIMED
        else:
            strategy = Strategy.NONE
        self._part[c.CONF_STRATEGY] = str(strategy)
        return await self.async_step_levels()

    async def async_step_levels(self, user_input: dict[str, Any] | None = None) -> Any:
        """Ask when the pump starts and stops."""
        strategy = self._part[c.CONF_STRATEGY]
        switchable = bool(self._part[c.CONF_PUMP].get(c.CONF_SWITCH))
        numeric = strategy in (Strategy.FIXED, Strategy.ADAPTIVE)
        if not switchable and not numeric:
            self._part[c.CONF_SETTINGS] = {}
            return await self._well_done()
        errors: dict[str, str] = {}
        if user_input is not None:
            if numeric and user_input["stop_level"] <= 0:
                errors["stop_level"] = "stop_level_zero"
            elif strategy == Strategy.FIXED and (
                user_input["start_level"]
                < user_input["stop_level"] + user_input["min_spread"]
            ):
                errors["start_level"] = "start_too_low"
            else:
                for key in (c.CONF_ECONOMY_ENTITY, c.CONF_PROTECTION):
                    self._part.pop(key, None)
                    if key in user_input:
                        self._part[key] = user_input.pop(key)
                self._part[c.CONF_SETTINGS] = user_input
                return await self._well_done()

        gauge = self._part[c.CONF_GAUGE]
        settings = {**self._part.get(c.CONF_SETTINGS, {}), **self._live_settings()}
        form = _Form(user_input or {**self._part, **settings})
        fields: dict[vol.Marker, Any] = {}
        if numeric:
            start = "start_level" if strategy == Strategy.FIXED else "start_offset"
            fields = {
                form.required(start, c.LEVELS[start].default): _number(c.LEVELS[start]),
                # No default: a wrong guess could let the pump run dry.
                form.required("stop_level"): _number(c.LEVELS["stop_level"]),
                form.required("min_spread", c.LEVELS["min_spread"].default): _number(
                    c.LEVELS["min_spread"]
                ),
            }
        if switchable:
            times = []
            if strategy == Strategy.TIMED:
                times = ["timed_run", "timed_rest"]
            elif gauge.get(c.CONF_LOW_FLOAT) and not gauge.get(c.CONF_HIGH_FLOAT):
                times = ["float_rest"]
            fields |= form.numbers({key: c.TIMES[key] for key in times})
            fields[form.required("rest_start", "00:00:00")] = TimeSelector()
            fields[form.required("rest_end", "00:00:00")] = TimeSelector()
            if self._fills:
                fields[form.optional(c.CONF_ECONOMY_ENTITY)] = _entity(
                    ["binary_sensor", "input_boolean", "schedule", "switch"]
                )
            fields[vol.Required(c.CONF_PROTECTION)] = _protection_section(
                form, c.PROTECTION if self._fills else c.GUARD_PROTECTION
            )
        return self.async_show_form(
            step_id="levels",
            data_schema=vol.Schema(fields),
            description_placeholders=self._step("levels"),
            errors=errors,
        )

    def _live_pump(self) -> Pump | None:
        """Return the running pump of the well that is being changed."""
        return None

    def _live_settings(self) -> dict[str, Any]:
        """Return the settings in use, including changes made by entities."""
        pump = self._live_pump()
        return pump.runtime_settings if pump else {}

    async def _well_done(self) -> Any:
        raise NotImplementedError


class ZapnyWellConfigFlow(_WellSteps, ConfigFlow, domain=c.DOMAIN):
    """Add or change a water system."""

    VERSION = 2

    def __init__(self) -> None:
        """Set up the dialog."""
        self._title = ""
        self._data: dict[str, Any] = {}
        self._part = {}

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Let more than one well fill a reservoir."""
        if config_entry.data.get(c.CONF_TYPE) == c.SystemType.WELL_RESERVOIR:
            return {c.SUBENTRY_WELL: WellSubentryFlow}
        return {}

    @property
    def _fills(self) -> bool:
        return self._data[c.CONF_TYPE] == c.SystemType.WELL_RESERVOIR

    @property
    def _changing(self) -> bool:
        return self.source == "reconfigure"

    def _step(self, step_id: str) -> dict[str, str]:
        """Tell how far the user is. Until the well is known, assume a level sensor."""
        if self._changing:
            return {"step": ""}
        steps = ["user"]
        if self._data[c.CONF_TYPE] != c.SystemType.RAIN:
            well = self._data.get(c.PART_WELL, self._part)
            numeric = step_id == "well" or bool(well[c.CONF_GAUGE].get(c.CONF_LEVEL))
            steps.append("well")
            if numeric:
                steps.append("strategy")
            if numeric or well[c.CONF_PUMP].get(c.CONF_SWITCH):
                steps.append("levels")
        if self._data[c.CONF_TYPE] != c.SystemType.WELL:
            steps += ["reservoir", "outlet"]
        steps.append("consumers")
        return {"step": f" ({steps.index(step_id) + 1}/{len(steps)})"}

    def _name_field(self, form: _Form) -> dict[vol.Marker, Any]:
        """A well that is its own storage is simply named after the system."""
        return {form.optional(CONF_NAME): TextSelector()} if self._fills else {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask where the water comes from."""
        if user_input is not None:
            self._title = user_input[CONF_NAME]
            self._data = {c.CONF_TYPE: user_input[c.CONF_TYPE]}
            if user_input[c.CONF_TYPE] == c.SystemType.RAIN:
                return await self.async_step_reservoir()
            return await self.async_step_well()
        if former_entries(self.hass):
            return await self.async_step_former()
        return await self.async_step_new()

    async def async_step_former(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to keep what the user already has."""
        return self.async_show_menu(step_id="former", menu_options=["take_over", "new"])

    async def async_step_take_over(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Move all systems of the former domain, each to an entry of its own."""
        if not (entries := former_entries(self.hass)):
            return await self.async_step_new()
        for former in entries[1:]:
            self.hass.async_create_task(
                self.hass.config_entries.flow.async_init(
                    c.DOMAIN,
                    context={"source": SOURCE_IMPORT},
                    data=former.entry_id,
                )
            )
        return self.async_create_entry(**new_entry(entries[0]))

    async def async_step_import(self, import_data: str) -> ConfigFlowResult:
        """Move one system of the former domain."""
        for former in former_entries(self.hass):
            if former.entry_id == import_data:
                return self.async_create_entry(**new_entry(former))
        return self.async_abort(reason="unknown")

    async def async_step_new(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the first form."""
        form = _Form({})
        schema = {
            form.required(CONF_NAME): TextSelector(),
            form.required(c.CONF_TYPE): _choice(
                [*c.SystemType], "system_type", as_list=True
            ),
        }
        return self.async_show_form(step_id="user", data_schema=vol.Schema(schema))

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which part to change."""
        self._data = dict(self._get_reconfigure_entry().data)
        menu = {
            c.SystemType.WELL: ["change_well", "change_consumers", "change_irrigation"],
            c.SystemType.WELL_RESERVOIR: [
                "change_well",
                "change_reservoir",
                "change_outlet",
                "change_consumers",
                "change_irrigation",
            ],
            c.SystemType.RAIN: [
                "change_reservoir",
                "change_outlet",
                "change_consumers",
                "change_irrigation",
            ],
        }[self._data[c.CONF_TYPE]]
        if not self._data.get(c.CONF_CONSUMERS):
            menu.remove("change_irrigation")
        return self.async_show_menu(step_id="reconfigure", menu_options=menu)

    async def async_step_change_well(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the well."""
        self._part = dict(self._data[c.PART_WELL])
        return await self.async_step_well()

    async def async_step_change_reservoir(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the reservoir."""
        self._part = dict(self._data[c.PART_RESERVOIR])
        return await self.async_step_reservoir()

    async def async_step_change_outlet(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the pump behind the reservoir."""
        self._part = dict(self._data.get(c.PART_OUTLET, {}))
        return await self.async_step_outlet()

    async def async_step_change_consumers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the consumers."""
        return await self.async_step_consumers()

    async def async_step_change_irrigation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the irrigation."""
        return await self.async_step_irrigation()

    def _live_pump(self) -> Pump | None:
        if not self._changing:
            return None
        entry = self._get_reconfigure_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return None
        return next(
            (
                pump
                for pump in entry.runtime_data.pumps
                if pump.place.key == c.PART_WELL
            ),
            None,
        )

    async def _well_done(self) -> ConfigFlowResult:
        if pump := self._live_pump():
            system = self._get_reconfigure_entry().runtime_data
            system.async_apply_form(pump, self._part[c.CONF_SETTINGS])
        self._data[c.PART_WELL] = self._part
        self._part = {}
        if self._changing:
            return self._finish()
        if self._fills:
            return await self.async_step_reservoir()
        return await self.async_step_consumers()

    def _reservoir_error(self, gauge: Mapping[str, Any]) -> str | None:
        """Return what is missing for the pumps of this system."""
        level, low, high = (
            gauge.get(key)
            for key in (c.CONF_LEVEL, c.CONF_LOW_FLOAT, c.CONF_HIGH_FLOAT)
        )
        if not (level or low or high):
            return "no_gauge"
        pumps = []
        if self._fills:
            pumps = [self._data[c.PART_WELL]]
            if self._changing:
                entry = self._get_reconfigure_entry()
                pumps += [item.data for item in entry.subentries.values()]
        filled = any(pump[c.CONF_PUMP].get(c.CONF_SWITCH) for pump in pumps)
        if filled and not (level or high):
            return "no_full_detection"
        return self._gauge_error(gauge, litres=True)

    async def async_step_reservoir(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the reservoir and its sensors."""
        error = None
        if user_input is not None:
            self._part = user_input
            error = self._reservoir_error(user_input[c.CONF_GAUGE])
            if (
                user_input[c.CONF_EMPTY_AT] + c.RESUME_PERCENT
                >= (user_input[c.CONF_FULL_AT])
            ):
                error = "empty_above_full"
            if error is None:
                self._data[c.PART_RESERVOIR] = {
                    c.CONF_UNMETERED: not self._fills,
                    **user_input,
                }
                self._part = {}
                if self._changing:
                    return self._finish()
                return await self.async_step_outlet()

        form = _Form(self._part)
        percent = c.Tunable(0, 0, 100, 1, "%")
        schema = {
            form.required(c.CONF_VOLUME): _number(c.Tunable(0, 1, 1000000, 1, "L")),
            form.required(c.CONF_FILL_PERCENT, 100): _number(percent._replace(low=1)),
        }
        if self._fills:
            schema[form.required(c.CONF_UNMETERED, False)] = BooleanSelector()
        schema |= {
            vol.Required(c.CONF_GAUGE): _gauge_section(form),
            form.required(c.CONF_FULL_AT, 95): _number(percent),
            form.required(c.CONF_EMPTY_AT, 5): _number(percent),
        }
        return self.async_show_form(
            step_id="reservoir",
            data_schema=vol.Schema(schema),
            description_placeholders=self._step("reservoir"),
            errors={"base": error} if error else {},
        )

    async def async_step_outlet(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the pump that takes water out of the reservoir."""
        error = None
        if user_input is not None:
            if (error := _pump_error(self.hass, user_input[c.CONF_PUMP])) is None:
                self._data[c.PART_OUTLET] = user_input
                self._part = {}
                if self._changing:
                    return self._finish()
                return await self.async_step_consumers()
            self._part = user_input
        form = _Form(self._part)
        schema = {
            vol.Required(c.CONF_PUMP): _pump_section(form),
            vol.Required(c.CONF_PROTECTION): _protection_section(
                form, c.GUARD_PROTECTION
            ),
        }
        return self.async_show_form(
            step_id="outlet",
            data_schema=vol.Schema(schema),
            description_placeholders=self._step("outlet"),
            errors={"base": error} if error else {},
        )

    async def async_step_consumers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the sprinklers and valves."""
        error = None
        values: Mapping[str, Any] = self._data
        if user_input is not None:
            parts = [self._data.get(key, {}) for key in (c.PART_WELL, c.PART_OUTLET)]
            if self._changing:
                entry = self._get_reconfigure_entry()
                parts += [item.data for item in entry.subentries.values()]
            pumps = {part.get(c.CONF_PUMP, {}).get(c.CONF_SWITCH) for part in parts}
            if not pumps & {*user_input.get(c.CONF_CONSUMERS, [])}:
                self._data[c.CONF_CONSUMERS] = user_input.get(c.CONF_CONSUMERS, [])
                if self._changing or not self._data[c.CONF_CONSUMERS]:
                    return self._finish()
                return await self.async_step_irrigation()
            error, values = "consumer_is_pump", user_input
        config = EntitySelectorConfig(domain=CONSUMER, multiple=True)
        schema = {_Form(values).optional(c.CONF_CONSUMERS): EntitySelector(config)}
        return self.async_show_form(
            step_id="consumers",
            data_schema=vol.Schema(schema),
            description_placeholders=self._step("consumers"),
            errors={"base": error} if error else {},
        )

    async def async_step_irrigation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to water by a plan, and what tells the weather."""
        if user_input is not None:
            self._data[c.CONF_IRRIGATION] = user_input
            return self._finish()
        form = _Form(self._data.get(c.CONF_IRRIGATION, {}))
        rain = EntitySelector(
            EntitySelectorConfig(
                filter=[
                    {"domain": FLOAT},
                    # Not the total of the day, which stays above zero after the rain.
                    {"domain": "sensor", "device_class": "precipitation_intensity"},
                ]
            )
        )
        schema = {
            form.required(c.CONF_USE, False): BooleanSelector(),
            form.optional(c.CONF_RAIN): rain,
            form.optional(c.CONF_WET): _entity(FLOAT),
            form.optional(c.CONF_WEATHER): _entity(WEATHER),
        }
        return self.async_show_form(
            step_id="irrigation", data_schema=vol.Schema(schema)
        )

    def _finish(self) -> ConfigFlowResult:
        if not self._changing:
            return self.async_create_entry(title=self._title, data=self._data)
        # The update listener reloads the entry.
        self.hass.config_entries.async_update_entry(
            self._get_reconfigure_entry(), data=self._data
        )
        return self.async_abort(reason="reconfigure_successful")


class WellSubentryFlow(_WellSteps, ConfigSubentryFlow):
    """Add or change another well that fills the same reservoir."""

    _fills = True

    def __init__(self) -> None:
        """Set up the dialog."""
        self._part = {}

    def _name_field(self, form: _Form) -> dict[vol.Marker, Any]:
        """Later the name is changed like that of any other entry."""
        if self.source != "user":
            return {}
        return {form.required(CONF_NAME): TextSelector()}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a well."""
        return await self.async_step_well()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a well."""
        self._part = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_well()

    def _live_pump(self) -> Pump | None:
        entry = self._get_entry()
        if self.source != "reconfigure" or entry.state is not ConfigEntryState.LOADED:
            return None
        key = self._get_reconfigure_subentry().subentry_id
        return next(
            (pump for pump in entry.runtime_data.pumps if pump.place.key == key), None
        )

    async def _well_done(self) -> SubentryFlowResult:
        if self.source == "reconfigure":
            if pump := self._live_pump():
                system = self._get_entry().runtime_data
                system.async_apply_form(pump, self._part[c.CONF_SETTINGS])
            return self.async_update_and_abort(
                self._get_entry(), self._get_reconfigure_subentry(), data=self._part
            )
        gauge = self._get_entry().data[c.PART_RESERVOIR][c.CONF_GAUGE]
        full = gauge.get(c.CONF_LEVEL) or gauge.get(c.CONF_HIGH_FLOAT)
        if self._part[c.CONF_PUMP].get(c.CONF_SWITCH) and not full:
            return self.async_abort(reason="no_full_detection")
        name = self._part.pop(CONF_NAME)
        return self.async_create_entry(title=name, data=self._part)
