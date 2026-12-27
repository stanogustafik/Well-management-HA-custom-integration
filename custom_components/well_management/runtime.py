"""Connects the pump logic to Home Assistant."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, replace
from datetime import datetime, time, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_NAME,
    EVENT_HOMEASSISTANT_STOP,
    PERCENTAGE,
    STATE_OFF,
    STATE_ON,
    UnitOfLength,
    UnitOfPower,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    BaseUnitConverter,
    DistanceConverter,
    PowerConverter,
    VolumeConverter,
    VolumeFlowRateConverter,
)

from . import const as c
from .alarm import Alarm
from .gauge import Gauge, Reading, Side, Signal, judge
from .irrigation import OPEN_STATES, Irrigation
from .logic import (
    Control,
    Decision,
    Inputs,
    Mode,
    PumpLogic,
    Purpose,
    ReservoirState,
    Settings,
    Strategy,
)
from .logic import State as LogicState
from .units import find_unit
from .volume import Balance, Meter

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=10)
# A float that only bobs for a moment must not close the valves.
EMPTY_CONFIRM = timedelta(seconds=10)
CLOSE_AGAIN = timedelta(seconds=60)
# Rare writes spare the storage; important changes are saved at once.
SAVE_DELAY = 300
SAVE_NOW = 1
STORAGE_VERSION = 1

type WellManagementConfigEntry = ConfigEntry[System]


def _number(state: State | None) -> float | None:
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _read(
    hass: HomeAssistant,
    entity_id: str | None,
    converter: type[BaseUnitConverter],
    unit: str,
) -> float | None:
    """Return the value of a sensor in the given unit."""
    state = hass.states.get(entity_id) if entity_id else None
    if (value := _number(state)) is None:
        return None
    source = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if source is None:
        return value
    if (source := find_unit(source, converter)) is None:
        return None
    return converter.convert(value, source, unit)


def _read_switch(hass: HomeAssistant, entity_id: str | None) -> bool | None:
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state not in (STATE_ON, STATE_OFF):
        return None
    return state.state == STATE_ON


def litres_per_metre(diameter: float | None) -> float | None:
    """Return the litres in one metre of a round well."""
    return math.pi * (diameter / 2) ** 2 * 1000 if diameter else None


class Place:
    """A well or a reservoir: somewhere with a water level."""

    kind: str

    def __init__(
        self,
        hass: HomeAssistant,
        key: str,
        config: Mapping[str, Any],
        saved: Mapping[str, Any],
    ) -> None:
        """Set up the place."""
        self.hass = hass
        self.key = key
        self.config = config
        self.gauge_config: Mapping[str, Any] = config.get(c.CONF_GAUGE, {})
        self.gauge = Gauge(**saved.get("gauge", {}))
        self.gauge.ignored = [
            item for item in self.gauge.ignored if Signal(item) in self.signals
        ]
        self.reading = Reading()
        self.level_reported: datetime | None = None
        self.lost: list[str] = []
        self.pump: Pump | None = None
        self.alarm = Alarm(**saved.get("alarm", {}))
        self.low_water: bool | None = None

    @property
    def signals(self) -> list[Signal]:
        """Return the sensors this place has."""
        found = {
            Signal.LEVEL: c.CONF_LEVEL,
            Signal.LOW: c.CONF_LOW_FLOAT,
            Signal.HIGH: c.CONF_HIGH_FLOAT,
        }
        return [signal for signal, key in found.items() if self.gauge_config.get(key)]

    @property
    def sources(self) -> list[str]:
        """Return the entities that this place depends on."""
        keys = (c.CONF_LEVEL, c.CONF_LOW_FLOAT, c.CONF_HIGH_FLOAT)
        return [self.gauge_config[key] for key in keys if self.gauge_config.get(key)]

    @property
    def height(self) -> float | None:
        """Return the largest possible level."""
        return self.gauge_config.get(c.CONF_HEIGHT)

    @property
    def litres_per_unit(self) -> float | None:
        """Return the litres in one unit of the level."""
        raise NotImplementedError

    @property
    def alarm_limit(self) -> float:
        """Return the limit of the alarm as the user sees it."""
        raise NotImplementedError

    @property
    def can_measure_low(self) -> bool:
        """Return whether a number, not only a float, can raise the alarm."""
        raise NotImplementedError

    @property
    def is_empty(self) -> bool:
        """Return whether there is certainly no water left to use."""
        raise NotImplementedError

    def update_alarm(self) -> None:
        """Find out whether water is low."""
        raise NotImplementedError

    def side(self, level: float) -> Side | None:
        """Return which floats a level clearly speaks against."""
        raise NotImplementedError

    def may_ignore(self, signal: Signal) -> bool:
        """Return whether enough sensors are left without this one."""
        left = {*self.signals} - {Signal(item) for item in self.gauge.ignored}
        return self.is_enough(left - {signal})

    def is_enough(self, left: set[Signal]) -> bool:
        """Return whether these sensors can protect the pumps."""
        raise NotImplementedError

    def _raw_level(self) -> float | None:
        """Return the sensor value in the unit of this place."""
        config = self.gauge_config
        entity_id = config.get(c.CONF_LEVEL)
        state = self.hass.states.get(entity_id) if entity_id else None
        self.level_reported = dt_util.as_local(state.last_reported) if state else None
        if (value := _number(state)) is None:
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit == PERCENTAGE:
            return value * self.height / 100 if self.height else None
        if unit and (volume := find_unit(unit, VolumeConverter)):
            litres = VolumeConverter.convert(value, volume, UnitOfVolume.LITERS)
            return litres / self.litres_per_unit if self.litres_per_unit else None
        if unit in DistanceConverter.VALID_UNITS:
            value = DistanceConverter.convert(value, unit, UnitOfLength.METERS)
        if config.get(c.CONF_LEVEL_TYPE) == c.LEVEL_FROM_TOP:
            return self.height - value if self.height else None
        return value

    def _raw_float(self, entity_key: str, state_key: str) -> bool | None:
        value = _read_switch(self.hass, self.gauge_config.get(entity_key))
        if value is None:
            return None
        return value == (self.gauge_config.get(state_key, STATE_ON) == STATE_ON)

    def read(self, now: datetime) -> None:
        """Read the sensors and look for contradictions."""
        ignored = self.gauge.ignored
        level = self._raw_level()
        low = self._raw_float(c.CONF_LOW_FLOAT, c.CONF_LOW_STATE)
        high = self._raw_float(c.CONF_HIGH_FLOAT, c.CONF_HIGH_STATE)
        values = {Signal.LEVEL: level, Signal.LOW: low, Signal.HIGH: high}
        self.lost = [
            str(signal)
            for signal in self.signals
            if values[signal] is None and signal not in ignored
        ]
        if Signal.LEVEL in ignored:
            level = None
        low = None if Signal.LOW in ignored else low
        high = None if Signal.HIGH in ignored else high

        level, nonsense = self.gauge.check_level(now, level, self.height)
        self.reading = Reading(level, low, high)
        suspects = judge(
            self.side(level) if level is not None else None,
            low,
            high,
            self._stuck(low, high),
        )
        if nonsense and not suspects:
            suspects = (Signal.LEVEL,)
        self.gauge.confirm(now, suspects)

    def _stuck(self, low: bool | None, high: bool | None) -> Signal | None:
        return None


class Well(Place):
    """A well. Its level is the height of the water column in metres."""

    kind = c.PART_WELL

    @property
    def litres_per_unit(self) -> float | None:
        """Return the litres in one metre."""
        return litres_per_metre(self.config.get(c.CONF_DIAMETER))

    @property
    def stored(self) -> float | None:
        """Return the litres in the well, if its size is known."""
        if self.reading.level is None or self.litres_per_unit is None:
            return None
        return self.reading.level * self.litres_per_unit

    @property
    def can_measure_low(self) -> bool:
        """Without a stop level there is nothing to compare with."""
        return bool(
            self.pump
            and self.pump.settings.strategy in (Strategy.FIXED, Strategy.ADAPTIVE)
        )

    @property
    def alarm_limit(self) -> float:
        """Return the metres above the stop level."""
        limit = self.alarm.limit
        return c.ALARM_MARGIN.default if limit is None else limit

    @property
    def is_empty(self) -> bool:
        """Return whether the water is down to the stop level."""
        if self.gauge.suspects:
            return False
        level = self.reading.level if self.can_measure_low else None
        return self.reading.low is True or (
            level is not None and level <= self.pump.settings.stop_level
        )

    def update_alarm(self) -> None:
        """Compare the level with the stop level."""
        level, limit = None, 0.0
        if self.can_measure_low:
            level = self.reading.level
            limit = self.pump.settings.stop_level + self.alarm_limit
        self.low_water = self.alarm.update(self.reading.low, level, limit, c.ALARM_BAND)

    def side(self, level: float) -> Side | None:
        """Compare with the stop level, which both floats have to agree with."""
        if not self.can_measure_low:
            return None
        settings = self.pump.settings
        if level < settings.stop_level:
            return Side.LOW
        if level >= settings.stop_level + settings.min_spread:
            return Side.HIGH
        return None

    def is_enough(self, left: set[Signal]) -> bool:
        """Something has to tell when the well runs dry."""
        return bool(left & {Signal.LEVEL, Signal.LOW})


class Reservoir(Place):
    """A reservoir. Its level is metres with a height, otherwise a share of 1."""

    kind = c.PART_RESERVOIR

    def __init__(
        self,
        hass: HomeAssistant,
        key: str,
        config: Mapping[str, Any],
        saved: Mapping[str, Any],
    ) -> None:
        """Set up the reservoir."""
        super().__init__(hass, key, config, saved)
        self.wells: list[Well] = []
        self.state = ReservoirState.UNKNOWN
        self.balance = Balance(**saved.get("balance", {}))

    @property
    def height(self) -> float:
        """Return the largest possible level."""
        return super().height or 1.0

    @property
    def volume(self) -> float:
        """Return the nominal litres."""
        return self.config[c.CONF_VOLUME]

    @property
    def litres_per_unit(self) -> float:
        """Return the litres in one unit of the level."""
        return self.volume / self.height

    @property
    def usable(self) -> float:
        """Return the litres between empty and full."""
        return self.volume * self.config[c.CONF_FILL_PERCENT] / 100

    @property
    def percent(self) -> float | None:
        """Return the measured level in percent."""
        level = self.reading.level
        return None if level is None else level / self.height * 100

    @property
    def stored(self) -> float | None:
        """Return the stored litres."""
        return self.balance.stored

    @property
    def inflow(self) -> float | None:
        """Return the flow from all wells."""
        flows = [well.pump.flow for well in self.wells]
        return None if None in flows or not flows else sum(flows)

    @property
    def outflow(self) -> float | None:
        """Return the flow to the garden."""
        return self.pump.flow if self.pump else None

    @property
    def filling(self) -> bool | None:
        """Return whether a well is moving water into the reservoir."""
        pumping = [well.pump.pumping for well in self.wells]
        if any(pumping):
            return True
        return None if None in pumping or not pumping else False

    @property
    def needs_full(self) -> bool:
        """Return whether a pump of ours could overfill the reservoir."""
        return any(well.pump.settings.has_switch for well in self.wells)

    @property
    def can_measure_low(self) -> bool:
        """Return whether the litres can ever be known."""
        if Signal.LEVEL in self.signals:
            return True
        meters = [self.pump, *(well.pump for well in self.wells)]
        return (
            not self.config.get(c.CONF_UNMETERED)
            and len(meters) > 1
            and all(pump and pump.has_meter for pump in meters)
        )

    @property
    def alarm_limit(self) -> float:
        """Return the litres."""
        limit = self.alarm.limit
        return self.usable * c.ALARM_PERCENT / 100 if limit is None else limit

    @property
    def is_empty(self) -> bool:
        """Return whether the sensors agree that it is empty."""
        return self.state is ReservoirState.EMPTY

    def update_alarm(self) -> None:
        """Compare the stored litres with the limit."""
        dry = self.reading.low
        if self.is_empty:
            dry = True
        self.low_water = self.alarm.update(
            dry,
            self.stored,
            self.alarm_limit,
            self.usable * c.ALARM_BAND_PERCENT / 100,
        )

    def side(self, level: float) -> Side:
        """Compare with the middle between empty and full."""
        middle = (self.config[c.CONF_EMPTY_AT] + self.config[c.CONF_FULL_AT]) / 2
        return Side.LOW if level / self.height * 100 < middle else Side.HIGH

    def is_enough(self, left: set[Signal]) -> bool:
        """The inlet needs to know "full", the outlet needs to know "empty"."""
        if self.needs_full and not left & {Signal.LEVEL, Signal.HIGH}:
            return False
        guards = self.pump and self.pump.settings.strategy is not Strategy.NONE
        if guards and self.pump.settings.has_switch:
            return bool(left & {Signal.LEVEL, Signal.LOW})
        return bool(left)

    def _litres(self) -> tuple[float | None, float | None]:
        """Return the litres in and out since the last step, or None if unmeasured."""
        parts = [well.pump.litres for well in self.wells]
        litres_in = None if None in parts else sum(parts)
        if self.config.get(c.CONF_UNMETERED):
            litres_in = None
        return litres_in, self.pump.litres if self.pump else None

    def _stuck(self, low: bool | None, high: bool | None) -> Signal | None:
        limit = max(self.volume * c.STUCK_SHARE, c.STUCK_MINIMUM)
        return self.gauge.find_stuck(low, high, *self._litres(), limit)

    def read(self, now: datetime) -> None:
        """Read the sensors and advance the water balance."""
        super().read(now)
        percent, reading = self.percent, self.reading
        full = bool(reading.high) or (
            percent is not None and percent >= self.config[c.CONF_FULL_AT]
        )
        empty = bool(reading.low) or (
            percent is not None and percent <= self.config[c.CONF_EMPTY_AT]
        )
        # A number that makes no sense is left out, so the floats can carry on.
        disputed = self.gauge.suspects and not (
            self.gauge.suspects == [Signal.LEVEL] and reading.level is None
        )
        if disputed or (full and empty):
            self.state = ReservoirState.CONFLICT
        elif full:
            self.state = ReservoirState.FULL
        elif empty:
            self.state = ReservoirState.EMPTY
        elif percent is None and reading.high is None and reading.low is None:
            self.state = ReservoirState.UNKNOWN
        else:
            self.state = ReservoirState.PARTIAL

        if percent is not None:
            self.balance.stored = percent * self.volume / 100
        else:
            self.balance.update(self.state, self.usable, *self._litres())

    @property
    def fill_state(self) -> ReservoirState:
        """Return the state for filling, which must never miss "full"."""
        blind = self.percent is None and self.reading.high is None
        if blind and self.state is not ReservoirState.CONFLICT:
            return ReservoirState.UNKNOWN
        return self.state


# Settings that entities change at runtime.
RUNTIME_SETTINGS: dict[str, Callable[[Any], Any]] = {
    "control": Control,
    "mode": Mode,
    "start_level": float,
    "start_offset": float,
    "stop_level": float,
    "min_spread": float,
    "economy_reserve": float,
    "rest_start": time.fromisoformat,
    "rest_end": time.fromisoformat,
}


def _plain(value: Any) -> Any:
    return value.isoformat() if isinstance(value, time) else value


class Pump:
    """One pump with its meter and its logic."""

    def __init__(
        self,
        hass: HomeAssistant,
        place: Place,
        purpose: Purpose,
        config: Mapping[str, Any],
        saved: Mapping[str, Any],
    ) -> None:
        """Set up the pump."""
        self.hass = hass
        self.place = place
        self.config = config
        self.pump_config: Mapping[str, Any] = config.get(c.CONF_PUMP, {})
        self.switch: str | None = self.pump_config.get(c.CONF_SWITCH)
        self.decision: Decision | None = None
        self.flow: float | None = None
        self.power: float | None = None
        self.litres: float | None = None
        self.pumping: bool | None = None
        self.logic = PumpLogic(
            self._load_settings(purpose, saved),
            LogicState.from_dict(saved.get("state", {})),
        )
        self.meter = Meter(**saved.get("meter", {}))
        self.water_today: float = saved.get("water_today", 0.0)
        self.water_day: str | None = saved.get("water_day")
        place.pump = self

    @property
    def key(self) -> str:
        """Return an identifier that is unique in the system."""
        if isinstance(self.place, Reservoir):
            return c.PART_OUTLET
        return self.place.key

    def _load_settings(self, purpose: Purpose, saved: Mapping[str, Any]) -> Settings:
        """Combine the dialog with what was changed at runtime.

        The dialog wins for values that were edited in it since the last start.
        """
        form = self.config.get(c.CONF_SETTINGS, {})
        base = saved.get("base", {})
        guard = purpose is Purpose.GUARD
        values: dict[str, Any] = {
            "purpose": purpose,
            "strategy": Strategy(self.config.get(c.CONF_STRATEGY, Strategy.NONE)),
            "has_switch": bool(self.switch),
            "dry_protected": self.pump_config.get(c.CONF_DRY_PROTECTED, False),
            "self_stopping": self.pump_config.get(c.CONF_SELF_STOPPING, False),
        }
        for table, source in (
            (
                c.GUARD_PROTECTION if guard else c.PROTECTION,
                self.config.get(c.CONF_PROTECTION, {}),
            ),
            (c.TIMES, form),
        ):
            for key, tunable in table.items():
                values[key] = source.get(key, tunable.default) * tunable.factor
        for key in ("retries", "max_starts_per_hour"):
            values[key] = int(values[key])
        current = saved.get("settings", {})
        for key, parse in RUNTIME_SETTINGS.items():
            value = current.get(key)
            if key in form and (value is None or base.get(key) != form[key]):
                value = form[key]
            if value is not None:
                values[key] = parse(value)
        if isinstance(self.place, Reservoir):
            values |= self._reservoir_levels(self.place)
        return Settings(**values)

    @staticmethod
    def _reservoir_levels(place: Reservoir) -> dict[str, Any]:
        """Protect the outlet pump by the limits of the reservoir."""
        signals = {*place.signals}
        if Signal.LEVEL in signals:
            strategy = Strategy.FIXED
        elif Signal.LOW in signals:
            strategy = Strategy.FLOATS
        else:
            strategy = Strategy.NONE
        unit = place.height / 100
        empty = place.config[c.CONF_EMPTY_AT]
        return {
            "strategy": strategy,
            "stop_level": empty * unit,
            "start_level": (empty + c.RESUME_PERCENT) * unit,
            "min_spread": c.RESUME_PERCENT * unit,
            # As soon as the low float is wet again there is water to use.
            "float_rest": 0,
        }

    @property
    def settings(self) -> Settings:
        """Return the current settings."""
        return self.logic.settings

    @property
    def runtime_settings(self) -> dict[str, Any]:
        """Return the settings that entities can change, ready for storage."""
        return {key: _plain(getattr(self.settings, key)) for key in RUNTIME_SETTINGS}

    @property
    def has_meter(self) -> bool:
        """Return whether pumped water is measured."""
        return any(self.pump_config.get(key) for key in (c.CONF_FLOW, c.CONF_TOTAL))

    @property
    def sources(self) -> list[str]:
        """Return the entities that this pump depends on."""
        keys = (c.CONF_SWITCH, c.CONF_FLOW, c.CONF_TOTAL, c.CONF_POWER)
        found = [self.pump_config.get(key) for key in keys]
        found.append(self.config.get(c.CONF_ECONOMY_ENTITY))
        return [entity_id for entity_id in found if entity_id]

    def read(self, now: datetime) -> None:
        """Read the sensors of the pump."""
        hass, config = self.hass, self.pump_config
        self.flow = _read(
            hass,
            config.get(c.CONF_FLOW),
            VolumeFlowRateConverter,
            UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
        )
        self.power = _read(
            hass, config.get(c.CONF_POWER), PowerConverter, UnitOfPower.WATT
        )
        total_id = config.get(c.CONF_TOTAL)
        total = _read(hass, total_id, VolumeConverter, UnitOfVolume.LITERS)
        self.litres = self.meter.advance(now, total, None if total_id else self.flow)
        if not self.has_meter:
            self.litres = None
        if (today := now.date().isoformat()) != self.water_day:
            self.water_day, self.water_today = today, 0.0
        self.water_today += self.litres or 0.0

    def evaluate(self, now: datetime, reservoir: Reservoir | None) -> None:
        """Decide what the pump should do."""
        place, reading = self.place, self.place.reading
        gate = self.config.get(c.CONF_ECONOMY_ENTITY)
        seen = Inputs(
            now=now,
            switch_on=_read_switch(self.hass, self.switch),
            level=reading.level,
            level_reported=place.level_reported,
            low=reading.low,
            # For a reservoir "high" means full, which its outlet need not wait for.
            high=None if isinstance(place, Reservoir) else reading.high,
            flow=self.flow,
            power=self.power,
            economy_allowed=((_read_switch(self.hass, gate) is True) if gate else None),
        )
        if reservoir:
            seen = replace(
                seen, reservoir=reservoir.fill_state, stored=reservoir.stored
            )
        self.pumping = self.logic.is_pumping(seen)
        if self.pumping is None and seen.switch_on is False:
            self.pumping = False
        self.decision = self.logic.evaluate(seen)

    def as_dict(self) -> dict[str, Any]:
        """Return what has to survive a restart."""
        return {
            "base": dict(self.config.get(c.CONF_SETTINGS, {})),
            "settings": self.runtime_settings,
            "state": self.logic.state.as_dict(),
            "meter": asdict(self.meter),
            "water_today": self.water_today,
            "water_day": self.water_day,
        }


class System:
    """One water system: its wells, its reservoir and their pumps."""

    def __init__(self, hass: HomeAssistant, entry: WellManagementConfigEntry) -> None:
        """Set up the system."""
        self.hass = hass
        self.entry = entry
        self.type = c.SystemType(entry.data[c.CONF_TYPE])
        self.wells: list[Well] = []
        self.reservoir: Reservoir | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{c.DOMAIN}.{entry.entry_id}"
        )
        self._listeners: list[CALLBACK_TYPE] = []
        self._save_pending = False
        self._stopped = False
        self.consumers: list[str] = list(entry.data.get(c.CONF_CONSUMERS, []))
        # Whether consumers are closed when there is no water. The user turns it on.
        self.close_consumers = False
        self._empty_since: datetime | None = None
        self._closed_at: dict[str, datetime] = {}
        self.irrigation: Irrigation | None = None
        # Kept while irrigation is turned off in the dialog.
        self._saved_irrigation: dict[str, Any] = {}

    @property
    def source(self) -> Place:
        """Return the place that the garden gets its water from."""
        return self.reservoir or self.wells[0]

    @property
    def consumers_locked(self) -> bool:
        """Return whether consumers are being kept closed."""
        return self.close_consumers and self.is_dry

    @property
    def is_dry(self) -> bool:
        """Return whether the garden has been without water for a moment."""
        return (
            self._empty_since is not None
            and dt_util.now() - self._empty_since >= EMPTY_CONFIRM
        )

    @property
    def places(self) -> Iterator[Place]:
        """Return the wells and the reservoir."""
        yield from self.wells
        if self.reservoir:
            yield self.reservoir

    @property
    def pumps(self) -> Iterator[Pump]:
        """Return all pumps."""
        return (place.pump for place in self.places if place.pump)

    def name(self, place: Place) -> str:
        """Return a name for messages."""
        if place.kind == c.PART_WELL and place.key in self.entry.subentries:
            return self.entry.subentries[place.key].title
        return place.config.get(CONF_NAME) or self.entry.title

    async def async_load(self) -> None:
        """Create the parts from the configuration."""
        saved = await self._store.async_load() or {}
        self.close_consumers = saved.get("close_consumers", False)
        data = self.entry.data
        if c.PART_RESERVOIR in data:
            key = c.PART_RESERVOIR
            self.reservoir = Reservoir(self.hass, key, data[key], saved.get(key, {}))
            outlet = data.get(c.PART_OUTLET, {})
            if any(outlet.get(c.CONF_PUMP, {}).get(key) for key in _PUMP_ENTITIES):
                Pump(
                    self.hass,
                    self.reservoir,
                    Purpose.GUARD,
                    outlet,
                    saved.get("pump_outlet", {}),
                )
        wells = {c.PART_WELL: data[c.PART_WELL]} if c.PART_WELL in data else {}
        wells |= {key: item.data for key, item in self.entry.subentries.items()}
        purpose = Purpose.FILL if self.reservoir else Purpose.GUARD
        for key, config in wells.items():
            well = Well(self.hass, key, config, saved.get(key, {}))
            Pump(self.hass, well, purpose, config, saved.get(f"pump_{key}", {}))
            self.wells.append(well)
            if self.reservoir:
                self.reservoir.wells.append(well)
        self._saved_irrigation = saved.get(c.CONF_IRRIGATION, {})
        irrigation = data.get(c.CONF_IRRIGATION, {})
        if self.consumers and irrigation.get(c.CONF_USE):
            self.irrigation = Irrigation(self, irrigation, self._saved_irrigation)

    @callback
    def async_start(self) -> None:
        """Begin to evaluate as soon as Home Assistant has started."""

        @callback
        def _started(_: HomeAssistant) -> None:
            sources = {
                source
                for part in (*self.places, *self.pumps)
                for source in part.sources
            } | {*self.consumers}
            if self.irrigation:
                sources |= {*self.irrigation.sources}
            self.entry.async_on_unload(
                async_track_state_change_event(self.hass, sources, self._changed)
            )
            self.entry.async_on_unload(
                async_track_time_interval(self.hass, self._changed, TICK)
            )
            self.async_update()

        self.entry.async_on_unload(async_at_started(self.hass, _started))
        self.entry.async_on_unload(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._async_ha_stop)
        )

    @callback
    def _changed(self, _: Any) -> None:
        self.async_update()

    @callback
    def async_update(self) -> None:
        """Read everything, decide and act."""
        if self._stopped:
            return
        now = dt_util.now()
        urgent = False
        for pump in self.pumps:
            pump.read(now)
        for place in self.places:
            before = list(place.gauge.suspects)
            place.read(now)
            urgent |= before != place.gauge.suspects
            self._update_conflict(place)
        for pump in self.pumps:
            before = pump.decision
            fills = pump.settings.purpose is Purpose.FILL
            pump.evaluate(now, self.reservoir if fills else None)
            if before is None or before.status is not pump.decision.status:
                _LOGGER.debug(
                    "%s, %s pump: %s, should be %s",
                    self.name(pump.place),
                    pump.key,
                    pump.decision.status,
                    pump.decision.want,
                )
                urgent = True
            if pump.decision.command is not None:
                self.entry.async_create_task(
                    self.hass, self._async_switch(pump, pump.decision.command)
                )
            self._update_fault(pump)
        for place in self.places:
            place.update_alarm()
        self._protect_consumers(now)
        if self.irrigation:
            urgent |= self.irrigation.update(now)
        self._save(urgent)
        for listener in list(self._listeners):
            listener()

    @callback
    def _protect_consumers(self, now: datetime) -> None:
        """Close whatever is open while there is no water, if the user wants that."""
        if not self.source.is_empty:
            self._empty_since = None
            self._closed_at.clear()
            return
        self._empty_since = self._empty_since or now
        if not self.consumers_locked:
            return
        for entity_id in self.consumers:
            state = self.hass.states.get(entity_id)
            if state is None or state.state not in OPEN_STATES:
                self._closed_at.pop(entity_id, None)
                continue
            last = self._closed_at.get(entity_id)
            if last and now - last < CLOSE_AGAIN:
                continue
            self._closed_at[entity_id] = now
            self.entry.async_create_task(
                self.hass, self.async_move_valve(entity_id, False)
            )

    async def async_move_valve(self, entity_id: str, to_open: bool) -> None:
        """Open or close a consumer."""
        _LOGGER.info("%s %s", "Opening" if to_open else "Closing", entity_id)
        domain = entity_id.split(".")[0]
        if domain == "valve":
            service = "open_valve" if to_open else "close_valve"
        else:
            service = "turn_on" if to_open else "turn_off"
        try:
            await self.hass.services.async_call(
                domain,
                service,
                {ATTR_ENTITY_ID: entity_id},
                blocking=True,
            )
        except HomeAssistantError as err:
            # It is tried again until the consumer obeys.
            _LOGGER.warning("%s did not respond: %s", entity_id, err)

    @callback
    def changed(self) -> None:
        """Save and act on something that the user has changed."""
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_set_alarm(self, place: Place, key: str, value: Any) -> None:
        """Change the alarm of a place."""
        setattr(place.alarm, key, value)
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_set_close_consumers(self, close: bool) -> None:
        """Choose whether consumers are closed when there is no water."""
        self.close_consumers = close
        self._save(urgent=True)
        self.async_update()

    @callback
    def _save(self, urgent: bool = False) -> None:
        # Calling async_delay_save again would postpone a pending write forever.
        if urgent or not self._save_pending:
            self._save_pending = True
            self._store.async_delay_save(self._data, SAVE_NOW if urgent else SAVE_DELAY)

    async def _async_switch(self, pump: Pump, turn_on: bool) -> None:
        _LOGGER.info(
            "%s: turning %s %s (%s)",
            self.name(pump.place),
            pump.switch,
            "on" if turn_on else "off",
            "shutdown" if self._stopped else pump.decision.status,
        )
        try:
            await self.hass.services.async_call(
                "homeassistant",
                "turn_on" if turn_on else "turn_off",
                {ATTR_ENTITY_ID: pump.switch},
                blocking=True,
            )
        except HomeAssistantError as err:
            # The logic notices the missing effect and repeats the command.
            _LOGGER.warning("%s did not respond: %s", pump.switch, err)

    @callback
    def issue(
        self,
        issue_id: str,
        text: str | None,
        placeholders: dict[str, str] | None = None,
    ) -> None:
        """Raise an issue, or clear it if there is no text."""
        issue_id = f"{self.entry.entry_id}_{issue_id}"
        if text is None:
            ir.async_delete_issue(self.hass, c.DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            c.DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=text,
            translation_placeholders=placeholders,
        )

    @callback
    def _update_fault(self, pump: Pump) -> None:
        fault = pump.logic.state.fault
        active = pump.settings.control is Control.ACTIVE
        text = f"fault_{fault}" if fault and active else None
        self.issue(f"fault_{pump.key}", text, {"name": self.name(pump.place)})

    @callback
    def _update_conflict(self, place: Place) -> None:
        suspects = place.gauge.suspects
        text = None
        if suspects:
            text = suspects[0] if len(suspects) == 1 else "unknown"
            text = f"conflict_{place.kind}_{text}"
        self.issue(f"conflict_{place.key}", text, {"name": self.name(place)})

    @callback
    def async_set(self, pump: Pump, key: str, value: Any) -> None:
        """Change a setting at runtime."""
        if key == "control" and value is not pump.settings.control:
            # Problems seen in one control state say nothing about the next.
            pump.logic.reset()
        setattr(pump.settings, key, value)
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_apply_form(self, pump: Pump, form: Mapping[str, Any]) -> None:
        """Take over values that were just confirmed in the dialog."""
        for key, parse in RUNTIME_SETTINGS.items():
            if key in form:
                setattr(pump.settings, key, parse(form[key]))
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_reset(self, pump: Pump) -> None:
        """Clear a fault."""
        pump.logic.reset()
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_ignore(self, place: Place, signal: Signal, ignore: bool) -> None:
        """Leave a sensor out until the user takes it back."""
        ignored = {*place.gauge.ignored} - {str(signal)}
        if ignore:
            ignored.add(str(signal))
        place.gauge.ignored = sorted(ignored)
        # The remaining sensors are judged anew.
        place.gauge.suspects = []
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call the listener after each evaluation."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _data(self) -> dict[str, Any]:
        self._save_pending = False
        data: dict[str, Any] = {
            place.key: {
                "gauge": place.gauge.as_dict(),
                "alarm": place.alarm.as_dict(),
            }
            for place in self.places
        }
        data["close_consumers"] = self.close_consumers
        if self.irrigation:
            self._saved_irrigation = self.irrigation.as_dict()
        data[c.CONF_IRRIGATION] = self._saved_irrigation
        if self.reservoir:
            data[self.reservoir.key]["balance"] = self.reservoir.balance.as_dict()
        return data | {f"pump_{pump.key}": pump.as_dict() for pump in self.pumps}

    async def async_shutdown(self) -> None:
        """Leave no pump running that needs supervision."""
        self._stopped = True
        if self.irrigation:
            await self.irrigation.async_shutdown()
        for pump in self.pumps:
            settings = pump.settings
            guard = settings.purpose is Purpose.GUARD
            if (
                settings.control is not Control.ACTIVE
                or not _read_switch(self.hass, pump.switch)
                # The house may depend on this pump, and it can protect itself.
                or (guard and settings.dry_protected)
            ):
                continue
            pump.logic.state.restore = guard
            await self._async_switch(pump, False)
        await self._store.async_save(self._data())

    async def _async_ha_stop(self, _: Event) -> None:
        await self.async_shutdown()

    async def async_remove(self) -> None:
        """Delete the stored data."""
        await self._store.async_remove()


_PUMP_ENTITIES = (c.CONF_SWITCH, c.CONF_FLOW, c.CONF_TOTAL, c.CONF_POWER)
