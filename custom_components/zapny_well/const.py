"""Constants of the Zapny Well integration."""

from __future__ import annotations

from enum import StrEnum
from typing import NamedTuple

DOMAIN = "zapny_well"
# Used until version 0.6
FORMER_DOMAIN = "well_management"
CONF_FORMER_ENTRY = "former_entry"
STORAGE_VERSION = 1
MANUFACTURER = "Zapny"
MODEL = "Zapny Well"

SUBENTRY_WELL = "well"


class SystemType(StrEnum):
    """Where the water comes from."""

    WELL = "well"
    WELL_RESERVOIR = "well_reservoir"
    RAIN = "rain"


CONF_TYPE = "type"

# Parts of a system
PART_WELL = "well"
PART_RESERVOIR = "reservoir"
PART_OUTLET = "outlet"

# Sections of the dialogs
CONF_GAUGE = "gauge"
CONF_PUMP = "pump"
CONF_PROTECTION = "protection"
CONF_SETTINGS = "settings"

# Sprinklers and valves behind the pump that serves the garden
CONF_CONSUMERS = "consumers"

# Irrigation
CONF_IRRIGATION = "irrigation"
CONF_USE = "use"
CONF_RAIN = "rain"
CONF_WET = "wet"
CONF_WEATHER = "weather"

# Gauge
CONF_LEVEL = "level"
CONF_LEVEL_TYPE = "level_type"
CONF_HEIGHT = "height"
CONF_LOW_FLOAT = "low_float"
CONF_LOW_STATE = "low_state"
CONF_HIGH_FLOAT = "high_float"
CONF_HIGH_STATE = "high_state"

LEVEL_COLUMN = "column"
LEVEL_FROM_TOP = "from_top"

# Pump
CONF_SWITCH = "switch"
CONF_DRY_PROTECTED = "dry_protected"
CONF_SELF_STOPPING = "self_stopping"
CONF_FLOW = "flow"
CONF_TOTAL = "total"
CONF_POWER = "power"

# Well
CONF_DIAMETER = "diameter"
CONF_STRATEGY = "strategy"
CONF_ECONOMY_ENTITY = "economy_entity"

# Reservoir
CONF_VOLUME = "volume"
CONF_FILL_PERCENT = "fill_percent"
CONF_FULL_AT = "full_at"
CONF_EMPTY_AT = "empty_at"
CONF_UNMETERED = "unmetered_inflow"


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
# A guarded pump may serve somebody for hours, so its run time is not limited.
GUARD_PROTECTION = {
    key: item._replace(default=0) if key == "max_run" else item
    for key, item in PROTECTION.items()
    if key != "full_stop_timeout"
}

LEVELS: dict[str, Tunable] = {
    "start_level": Tunable(3, 0, 200, 0.01, "m"),
    "start_offset": Tunable(0.5, 0, 50, 0.01, "m"),
    "stop_level": Tunable(2, 0, 200, 0.01, "m"),
    "min_spread": Tunable(0.5, 0.05, 50, 0.01, "m"),
}

TIMES: dict[str, Tunable] = {
    "timed_run": Tunable(10, 1, 1440, 1, "min", 60),
    "timed_rest": Tunable(60, 1, 10080, 1, "min", 60),
    "float_rest": Tunable(60, 1, 10080, 1, "min", 60),
}

# Low water alarm: a well by metres above the stop level, a reservoir by its volume.
ALARM_MARGIN = Tunable(0.1, 0, 50, 0.01, "m")
ALARM_BAND = 0.1
ALARM_PERCENT = 10
ALARM_BAND_PERCENT = 3

IRRIGATION: dict[str, Tunable] = {
    "forecast_hours": Tunable(12, 1, 72, 1, "h"),
    "forecast_rain": Tunable(5, 0.5, 100, 0.5, "mm"),
    "capacity": Tunable(0, 0, 1000, 1, "L/min"),
}

# How far a reservoir has to recover before its pump may run again.
RESUME_PERCENT = 10
# Water that passed a float without moving it, before the float is suspected.
STUCK_SHARE = 0.15
STUCK_MINIMUM = 50
