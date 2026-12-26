"""Constants of the Well Management integration."""

from __future__ import annotations

from typing import NamedTuple

DOMAIN = "well_management"

SUBENTRY_WELL = "well"
SUBENTRY_RESERVOIR = "reservoir"

# Well
CONF_RESERVOIR = "reservoir"
CONF_PUMP = "pump"
CONF_STRATEGY = "strategy"
CONF_LEVEL = "level"
CONF_LEVEL_TYPE = "level_type"
CONF_WELL_DEPTH = "well_depth"
CONF_FLOW = "flow"
CONF_TOTAL = "total"
CONF_POWER = "power"
CONF_ECONOMY_ENTITY = "economy_entity"
CONF_SETTINGS = "settings"
CONF_PROTECTION = "protection"

LEVEL_COLUMN = "column"
LEVEL_FROM_TOP = "from_top"

# Reservoir
CONF_FULL_FLOAT = "full_float"
CONF_FULL_STATE = "full_state"
CONF_EMPTY_FLOAT = "empty_float"
CONF_EMPTY_STATE = "empty_state"
CONF_RESERVOIR_LEVEL = "reservoir_level"
CONF_FULL_AT = "full_at"
CONF_EMPTY_AT = "empty_at"
CONF_VOLUME = "volume"
CONF_FILL_PERCENT = "fill_percent"
CONF_OUTLET_FLOW = "outlet_flow"
CONF_OUTLET_TOTAL = "outlet_total"
CONF_OUTLET_PUMP = "outlet_pump"
CONF_OUTLET_POWER = "outlet_power"


class Tunable(NamedTuple):
    """A number in a form. The factor converts it to the unit of the logic."""

    default: float
    low: float
    high: float
    step: float
    unit: str | None
    factor: float = 1


PROTECTION: dict[str, Tunable] = {
    "start_delay": Tunable(60, 0, 3600, 1, "s"),
    "min_off": Tunable(10, 0, 1440, 1, "min", 60),
    "max_starts_per_hour": Tunable(4, 0, 60, 1, None),
    "max_run": Tunable(360, 0, 1440, 1, "min", 60),
    "no_flow_delay": Tunable(120, 10, 3600, 1, "s"),
    "level_stale": Tunable(30, 0, 1440, 1, "min", 60),
    "retries": Tunable(3, 0, 20, 1, None),
    "retry_wait": Tunable(30, 1, 1440, 1, "min", 60),
    "full_stop_timeout": Tunable(15, 0, 240, 1, "min", 60),
    "sensor_grace": Tunable(60, 0, 600, 1, "s"),
    "min_flow": Tunable(0.1, 0.01, 100, 0.01, "L/min"),
    "min_power": Tunable(50, 1, 5000, 1, "W"),
}

LEVELS: dict[str, Tunable] = {
    "start_level": Tunable(3, 0, 200, 0.01, "m"),
    "start_offset": Tunable(0.5, 0, 50, 0.01, "m"),
    "stop_level": Tunable(2, 0, 200, 0.01, "m"),
    "min_spread": Tunable(0.5, 0.05, 50, 0.01, "m"),
}

TIMED: dict[str, Tunable] = {
    "timed_run": Tunable(10, 1, 1440, 1, "min", 60),
    "timed_rest": Tunable(60, 1, 10080, 1, "min", 60),
}
