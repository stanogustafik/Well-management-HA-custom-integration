"""Carries out the irrigation plan."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.components.weather import WeatherEntityFeature
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import DistanceConverter

from . import const as c
from .schedule import Program, Run, find_due, find_next, rain_within, skip_key

if TYPE_CHECKING:
    from .runtime import System

_LOGGER = logging.getLogger(__name__)

# A start that was missed by more than this is not made up for.
LATE = timedelta(minutes=5)
REPEAT = timedelta(seconds=30)
STUCK_AFTER = 4
FORECAST_AGE = timedelta(minutes=15)
FORECAST_RETRY = timedelta(minutes=1)
FORECAST_STALE = timedelta(hours=3)
# The flow of a zone is learned while it runs alone, once the pipes are full.
LEARN_AFTER = timedelta(seconds=60)
LEARN_SAMPLES = 6
HISTORY = 60
SKIPS_KEPT = timedelta(days=8)

# The finest forecast first, with the hours that one entry covers.
FORECASTS = (
    (WeatherEntityFeature.FORECAST_HOURLY, "hourly", 1),
    (WeatherEntityFeature.FORECAST_TWICE_DAILY, "twice_daily", 12),
    (WeatherEntityFeature.FORECAST_DAILY, "daily", 24),
)

OPEN_STATES = (STATE_ON, "open", "opening")
UNKNOWN = (STATE_UNAVAILABLE, STATE_UNKNOWN)


@dataclass
class Options:
    """What the user can change at any time."""

    enabled: bool = True
    skip_rain: bool = True
    stop_rain: bool = True
    skip_wet: bool = True
    skip_forecast: bool = True
    check_water: bool = True
    forecast_hours: float = 12
    forecast_rain: float = 5
    # Litres per minute that the pump can deliver, 0 if not known.
    capacity: float = 0


@dataclass
class Valve:
    """A valve that was opened here and therefore has to be closed here."""

    commanded: str | None = None
    # Whether it was seen open. If it is closed after that, somebody else did it.
    seen: bool = False
    closing: int = 0


class Irrigation:
    """Runs programs with the consumers of a system."""

    def __init__(
        self, system: System, config: Mapping[str, Any], saved: Mapping[str, Any]
    ) -> None:
        """Set up the irrigation."""
        self.system = system
        self.hass = system.hass
        self.config = config
        self.options = Options(**saved.get("options", {}))
        self.programs = [Program(**item) for item in saved.get("programs", [])]
        self.skipped: list[str] = list(saved.get("skipped", []))
        self.history: list[dict[str, Any]] = list(saved.get("history", []))
        self.learned: dict[str, float] = dict(saved.get("learned", {}))
        self.flows: dict[str, float] = dict(saved.get("flows", {}))
        self.valves = {
            key: Valve(**item) for key, item in saved.get("valves", {}).items()
        }
        self.checked = saved.get("checked")
        self.runs: list[Run] = []
        self._forecast: list[dict[str, Any]] = []
        self._forecast_length = 1.0
        self._forecast_at: datetime | None = None
        self._forecast_tried: datetime | None = None
        self._sample: tuple[str, datetime, list[float]] | None = None
        # Home Assistant went down in the middle. The valves are closed at the start.
        for item in saved.get("runs", []):
            self._record(Run(**item), dt_util.now(), "interrupted")

    def as_dict(self) -> dict[str, Any]:
        """Return what has to survive a restart."""
        return {
            "options": asdict(self.options),
            "programs": [item.as_dict() for item in self.programs],
            "skipped": self.skipped,
            "history": self.history,
            "learned": self.learned,
            "flows": self.flows,
            "valves": {key: asdict(item) for key, item in self.valves.items()},
            "checked": self.checked,
            "runs": [item.as_dict() for item in self.runs],
        }

    # --- What is known --------------------------------------------------------

    @property
    def sources(self) -> list[str]:
        """Return the entities to react to."""
        keys = (c.CONF_RAIN, c.CONF_WET)
        return [self.config[key] for key in keys if self.config.get(key)]

    def _read(self, key: str) -> bool | None:
        """Return whether a sensor reports rain or moisture."""
        entity_id = self.config.get(key)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in UNKNOWN:
            return None
        if state.state in (STATE_ON, STATE_OFF):
            return state.state == STATE_ON
        try:
            # A rain gauge that tells the intensity.
            return float(state.state) > 0
        except ValueError:
            return None

    @property
    def raining(self) -> bool | None:
        """Return whether it rains now."""
        return self._read(c.CONF_RAIN)

    @property
    def wet(self) -> bool | None:
        """Return whether the soil is wet."""
        return self._read(c.CONF_WET)

    @property
    def expected_rain(self) -> float | None:
        """Return the millimetres forecast for the chosen hours."""
        now = dt_util.now()
        if self._forecast_at is None or now - self._forecast_at > FORECAST_STALE:
            return None
        rain = rain_within(
            self._forecast, now, self.options.forecast_hours, self._forecast_length
        )
        return None if rain is None else round(rain, 1)

    @property
    def stored(self) -> float | None:
        """Return the litres in the reservoir. A well alone refills by itself."""
        reservoir = self.system.reservoir
        return reservoir.stored if reservoir else None

    def flow_of(self, zone: str) -> float | None:
        """Return the litres per minute of a zone: entered by the user, or learned."""
        return self.flows.get(zone, self.learned.get(zone))

    def litres(self, program: Program) -> float | None:
        """Return the water a program needs, as far as the flows are known."""
        parts = [
            self.flow_of(zone) * seconds / 60
            for step in program.steps(self.system.consumers)
            for zone, seconds in step.items()
            if self.flow_of(zone) is not None
        ]
        return sum(parts) if parts else None

    def blocked(self, program: Program) -> str | None:
        """Return why a program would not start now."""
        options = self.options
        if options.skip_rain and self.raining:
            return "rain"
        if options.skip_wet and self.wet:
            return "wet"
        rain = self.expected_rain
        if options.skip_forecast and rain is not None and rain >= options.forecast_rain:
            return "forecast"
        if self.system.consumers_locked:
            return "water"
        if options.check_water:
            need, stored = self.litres(program), self.stored
            if self.system.is_dry or (
                need is not None and stored is not None and need > stored
            ):
                return "water"
        return None

    @property
    def upcoming(self) -> tuple[Program, datetime] | None:
        """Return the next start."""
        if not self.options.enabled:
            return None
        ready = [item for item in self.programs if item.steps(self.system.consumers)]
        return find_next(ready, self.skipped, dt_util.now())

    def _is_open(self, entity_id: str) -> bool | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in UNKNOWN:
            return None
        return state.state in OPEN_STATES

    # --- Carrying out ---------------------------------------------------------

    @callback
    def update(self, now: datetime) -> bool:
        """Start, continue and stop. Return whether something worth saving happened."""
        before = (len(self.history), len(self.runs), {*self.valves})
        steps = [run.step for run in self.runs]
        self._refresh_forecast(now)
        self._start_due(now)
        pump = self.system.source.pump
        litres = (pump.litres if pump else None) or 0.0
        for run in list(self.runs):
            run.litres += litres / len(self.runs)
            if reason := self._stop_reason(run):
                self._finish(run, now, reason)
            elif run.advance(now):
                self._finish(run, now, "done")
        self._command(now)
        self._learn(now)
        return before != (
            len(self.history),
            len(self.runs),
            {*self.valves},
        ) or steps != [run.step for run in self.runs]

    def _start_due(self, now: datetime) -> None:
        since = datetime.fromisoformat(self.checked) if self.checked else now
        self.checked = now.isoformat()
        oldest = (now - SKIPS_KEPT).date()
        self.skipped = [
            item
            for item in self.skipped
            if date.fromisoformat(item.rsplit("|", 1)[1]) >= oldest
        ]
        if not self.options.enabled:
            return
        for program, at in find_due(self.programs, since, now):
            if not program.steps(self.system.consumers) or any(
                run.program == program.id for run in self.runs
            ):
                continue
            if skip_key(program.id, at.date()) in self.skipped:
                reason = "skipped"
            elif now - at > LATE:
                reason = "missed"
            else:
                reason = self.blocked(program)
            if reason is None:
                self._start(program, now, manual=False)
                continue
            _LOGGER.info("%s is not started: %s", program.name, reason)
            self._remember(program.id, program.name, at, now, None, reason)

    def _start(self, program: Program, now: datetime, manual: bool) -> None:
        _LOGGER.info("Starting %s", program.name)
        self.runs.append(
            Run(
                program=program.id,
                name=program.name,
                steps=program.steps(self.system.consumers),
                started=now.isoformat(),
                step_started=now.isoformat(),
                manual=manual,
                rained=manual and bool(self.raining),
            )
        )

    def _stop_reason(self, run: Run) -> str | None:
        if not self.raining:
            # The next rain counts again.
            run.rained = False
        elif self.options.stop_rain and not run.rained:
            return "rain"
        if self.system.consumers_locked or (
            self.options.check_water and self.system.is_dry
        ):
            return "water"
        return None

    def _finish(self, run: Run, now: datetime, reason: str) -> None:
        _LOGGER.info("Finishing %s: %s", run.name, reason)
        self.runs.remove(run)
        self._record(run, now, reason)

    def _record(self, run: Run, now: datetime, reason: str) -> None:
        started = datetime.fromisoformat(run.started)
        self._remember(run.program, run.name, started, now, run.litres, reason)

    def _remember(
        self,
        program: str,
        name: str,
        started: datetime,
        ended: datetime,
        litres: float | None,
        result: str,
    ) -> None:
        """Add to the history. Without litres the program was not started."""
        pump = self.system.source.pump
        if litres is not None and not (pump and pump.has_meter):
            litres = 0.0
        self.history.append(
            {
                "program": program,
                "name": name,
                "started": started.isoformat(timespec="seconds"),
                "ended": ended.isoformat(timespec="seconds"),
                "ran": litres is not None,
                "litres": round(litres or 0.0),
                "result": result,
            }
        )
        del self.history[:-HISTORY]

    def _command(self, now: datetime) -> None:
        """Open and close valves, and repeat commands that had no effect."""
        wanted = {zone for run in self.runs for zone in run.wanted(now)}
        for zone in wanted:
            is_open, valve = self._is_open(zone), self.valves.get(zone)
            if valve and valve.closing:
                # Wanted again before it was closed.
                self.system.issue(f"valve_{zone}", None)
                valve = None
            if valve is None:
                valve = self.valves[zone] = Valve()
            if is_open:
                valve.seen = True
            elif valve.seen and is_open is False:
                for run in self.runs:
                    if zone in run.steps[run.step]:
                        run.closed.append(zone)
                del self.valves[zone]
            elif self._may_repeat(valve, now):
                self._send(zone, valve, now, True)
        for zone in {*self.valves} - wanted:
            valve = self.valves[zone]
            state = self.hass.states.get(zone)
            gone = state is None and zone not in self.system.consumers
            if self._is_open(zone) is False or gone:
                del self.valves[zone]
                self.system.issue(f"valve_{zone}", None)
                continue
            if not valve.closing:
                valve.commanded = None
            if self._may_repeat(valve, now):
                valve.closing += 1
                self._send(zone, valve, now, False)
                if valve.closing > STUCK_AFTER:
                    name = state.name if state else zone
                    self.system.issue(f"valve_{zone}", "valve_stuck", {"valve": name})

    @staticmethod
    def _may_repeat(valve: Valve, now: datetime) -> bool:
        return (
            valve.commanded is None
            or now - datetime.fromisoformat(valve.commanded) >= REPEAT
        )

    def _send(self, zone: str, valve: Valve, now: datetime, to_open: bool) -> None:
        valve.commanded = now.isoformat()
        self.system.entry.async_create_task(
            self.hass, self.system.async_move_valve(zone, to_open)
        )

    def _learn(self, now: datetime) -> None:
        """Measure the flow of a zone while it is the only one that is open."""
        states = {zone: self._is_open(zone) for zone in self.system.consumers}
        found = [zone for zone, is_open in states.items() if is_open]
        pump = self.system.source.pump
        flow = pump.flow if pump else None
        if len(found) != 1 or None in states.values() or not flow:
            self._sample = None
            return
        if self._sample is None or self._sample[0] != found[0]:
            self._sample = (found[0], now, [])
        zone, since, values = self._sample
        if now - since < LEARN_AFTER:
            return
        values.append(flow)
        if len(values) >= LEARN_SAMPLES:
            self.learned[zone] = round(sorted(values)[len(values) // 2], 1)

    # --- For the card ---------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Return everything that the card shows."""
        now, upcoming = dt_util.now(), self.upcoming
        zones = []
        for zone in self.system.consumers:
            entered = self.flows.get(zone)
            zones.append(
                {
                    "entity_id": zone,
                    "flow": self.flow_of(zone),
                    "entered": entered is not None,
                }
            )
        runs = [
            {
                "program": run.program,
                "name": run.name,
                "started": run.started,
                "steps": run.steps,
                "step": run.step,
                "open": sorted(run.wanted(now)),
                "step_ends": run.step_ends.isoformat(timespec="seconds"),
                "ends": run.ends.isoformat(timespec="seconds"),
                "litres": round(run.litres),
            }
            for run in self.runs
        ]
        oldest = now - SKIPS_KEPT
        return {
            "programs": [item.as_dict() for item in self.programs],
            "skipped": list(self.skipped),
            "zones": zones,
            "runs": runs,
            "history": [
                item
                for item in self.history
                if datetime.fromisoformat(item["started"]) >= oldest
            ],
            "next_program": upcoming[0].id if upcoming else None,
            "next_start": upcoming[1].isoformat() if upcoming else None,
            "blocked": self.blocked(upcoming[0]) if upcoming else None,
            "raining": self.raining,
            "wet": self.wet,
            "expected_rain": self.expected_rain,
            "stored": None if self.stored is None else round(self.stored),
            "rain_sensor": self.config.get(c.CONF_RAIN),
            "wet_sensor": self.config.get(c.CONF_WET),
            "weather": self.config.get(c.CONF_WEATHER),
        }

    # --- Forecast -------------------------------------------------------------

    def _refresh_forecast(self, now: datetime) -> None:
        if not self.config.get(c.CONF_WEATHER):
            return
        if self._forecast_at and now - self._forecast_at < FORECAST_AGE:
            return
        if self._forecast_tried and now - self._forecast_tried < FORECAST_RETRY:
            return
        self._forecast_tried = now
        self.system.entry.async_create_task(self.hass, self._async_fetch(now))

    async def _async_fetch(self, now: datetime) -> None:
        """Ask the weather entity for its forecast."""
        entity_id = self.config[c.CONF_WEATHER]
        state = self.hass.states.get(entity_id)
        if state is None or state.state == STATE_UNAVAILABLE:
            return
        features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)
        found = [(kind, length) for bit, kind, length in FORECASTS if features & bit]
        if not found:
            return
        kind, length = found[0]
        try:
            answer = await self.hass.services.async_call(
                "weather",
                "get_forecasts",
                {ATTR_ENTITY_ID: entity_id, "type": kind},
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.debug("No forecast from %s: %s", entity_id, err)
            return
        entries = [dict(item) for item in answer[entity_id].get("forecast") or []]
        unit = state.attributes.get("precipitation_unit")
        if unit in DistanceConverter.VALID_UNITS and unit != "mm":
            for item in entries:
                if (amount := item.get("precipitation")) is not None:
                    item["precipitation"] = DistanceConverter.convert(
                        amount, unit, "mm"
                    )
        self._forecast, self._forecast_length = entries, length
        self._forecast_at = now

    # --- What the user does ---------------------------------------------------

    def _find(self, program_id: str) -> Program:
        for program in self.programs:
            if program.id == program_id:
                return program
        raise ServiceValidationError(
            translation_domain=c.DOMAIN, translation_key="unknown_program"
        )

    def _check_zone(self, zone: str) -> None:
        if zone not in self.system.consumers:
            raise ServiceValidationError(
                translation_domain=c.DOMAIN,
                translation_key="unknown_zone",
                translation_placeholders={"zone": zone},
            )

    @callback
    def save_program(self, values: Mapping[str, Any]) -> str:
        """Add a program, or replace the one with the same id. Return the id."""
        for zone in values["zones"]:
            self._check_zone(zone["entity_id"])
        old = self._find(values["program"]) if values.get("program") else None
        program = Program(
            id=old.id if old else uuid4().hex[:8],
            name=values["name"],
            start=values["start"].strftime("%H:%M"),
            days=sorted({*values["days"]}),
            zones=[dict(zone) for zone in values["zones"]],
        )
        if old:
            self.programs[self.programs.index(old)] = program
        else:
            self.programs.append(program)
        self.system.changed()
        return program.id

    @callback
    def delete_program(self, program_id: str) -> None:
        """Remove a program, and stop it if it is running."""
        self.programs.remove(self._find(program_id))
        self.stop(program_id)

    @callback
    def run_program(self, program_id: str) -> None:
        """Start a program now, whatever the weather."""
        program = self._find(program_id)
        if not program.steps(self.system.consumers):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="no_zones"
            )
        if self.system.consumers_locked or (
            self.options.check_water and self.system.is_dry
        ):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="no_water"
            )
        if not any(run.program == program_id for run in self.runs):
            self._start(program, dt_util.now(), manual=True)
        self.system.changed()

    @callback
    def stop(self, program_id: str | None = None) -> None:
        """Stop one program or all of them."""
        for run in list(self.runs):
            if program_id in (None, run.program):
                self._finish(run, dt_util.now(), "manual")
        self.system.changed()

    @callback
    def next_step(self) -> None:
        """Go on with the next zones."""
        now = dt_util.now()
        for run in list(self.runs):
            if run.skip_step(now):
                self._finish(run, now, "manual")
        self.system.changed()

    @callback
    def skip_program(self, program_id: str, day: date, skip: bool) -> None:
        """Leave out a single start, or take it back."""
        key = skip_key(self._find(program_id).id, day)
        self.skipped = [item for item in self.skipped if item != key]
        if skip:
            self.skipped.append(key)
        self.system.changed()

    @callback
    def set_flow(self, zone: str, flow: float | None) -> None:
        """Enter the flow of a zone, or go back to the learned one."""
        self._check_zone(zone)
        self.flows.pop(zone, None)
        if flow:
            self.flows[zone] = flow
        self.system.changed()

    @callback
    def set_option(self, key: str, value: Any) -> None:
        """Change an option."""
        setattr(self.options, key, value)
        if key == "enabled" and not value:
            self.stop()
        self.system.changed()

    async def async_shutdown(self) -> None:
        """Close whatever was opened here."""
        now = dt_util.now()
        for run in list(self.runs):
            self._finish(run, now, "interrupted")
        for zone in list(self.valves):
            await self.system.async_move_valve(zone, False)
