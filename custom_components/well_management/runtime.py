"""Connects the pump logic to Home Assistant."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import datetime, time, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STOP,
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
from .logic import (
    Control,
    Decision,
    Inputs,
    Mode,
    ReservoirState,
    Settings,
    Strategy,
    WellLogic,
)
from .logic import State as LogicState
from .volume import Balance, Meter

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=10)
# Rare writes spare the storage; important changes are saved at once.
SAVE_DELAY = 300
SAVE_NOW = 1
STORAGE_VERSION = 1

type WellManagementConfigEntry = ConfigEntry[System]


def _read(
    hass: HomeAssistant,
    entity_id: str | None,
    converter: type[BaseUnitConverter],
    unit: str,
) -> tuple[float | None, State | None]:
    """Return the value of a sensor in the given unit."""
    if not entity_id or (state := hass.states.get(entity_id)) is None:
        return None, None
    try:
        value = float(state.state)
    except ValueError:
        return None, state
    if not math.isfinite(value):
        return None, state
    source = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if source in converter.VALID_UNITS:
        value = converter.convert(value, source, unit)
    return value, state


def _read_switch(hass: HomeAssistant, entity_id: str | None) -> bool | None:
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state not in (STATE_ON, STATE_OFF):
        return None
    return state.state == STATE_ON


class Reservoir:
    """One reservoir and its water balance."""

    def __init__(
        self, hass: HomeAssistant, subentry: ConfigSubentry, saved: dict[str, Any]
    ) -> None:
        """Set up the reservoir."""
        self.hass = hass
        self.subentry = subentry
        self.config = subentry.data
        self.wells: list[Well] = []
        self.state = ReservoirState.UNKNOWN
        self.inflow: float | None = None
        self.outflow: float | None = None
        self.balance = Balance(**saved.get("balance", {}))
        self.outlet = Meter(**saved.get("outlet", {}))

    @property
    def usable(self) -> float:
        """Return the litres between empty and full."""
        return self.config[c.CONF_VOLUME] * self.config[c.CONF_FILL_PERCENT] / 100

    @property
    def stored(self) -> float | None:
        """Return the stored litres."""
        return self.balance.stored

    @property
    def filling(self) -> bool | None:
        """Return whether a well is moving water into the reservoir."""
        pumping = [well.pumping for well in self.wells]
        if any(pumping):
            return True
        return None if None in pumping or not pumping else False

    @property
    def sources(self) -> list[str]:
        """Return the entities that this reservoir depends on."""
        keys = (
            c.CONF_FULL_FLOAT,
            c.CONF_EMPTY_FLOAT,
            c.CONF_RESERVOIR_LEVEL,
            c.CONF_OUTLET_FLOW,
            c.CONF_OUTLET_TOTAL,
        )
        return [self.config[key] for key in keys if self.config.get(key)]

    def _read_level(self) -> tuple[ReservoirState, float | None]:
        """Return the state and litres from a continuous level sensor."""
        entity_id = self.config[c.CONF_RESERVOIR_LEVEL]
        value, state = _read(self.hass, entity_id, VolumeConverter, UnitOfVolume.LITERS)
        if value is None or state is None:
            return ReservoirState.UNKNOWN, None
        nominal = self.config[c.CONF_VOLUME]
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        litres = value if unit in VolumeConverter.VALID_UNITS else value * nominal / 100
        percent = litres / nominal * 100
        if percent >= self.config[c.CONF_FULL_AT]:
            return ReservoirState.FULL, litres
        if percent <= self.config[c.CONF_EMPTY_AT]:
            return ReservoirState.EMPTY, litres
        return ReservoirState.PARTIAL, litres

    def _read_floats(self) -> ReservoirState:
        full = _read_switch(self.hass, self.config.get(c.CONF_FULL_FLOAT))
        if full is None:
            # Without it nobody would notice that the reservoir overflows.
            return ReservoirState.UNKNOWN
        full = full == (self.config[c.CONF_FULL_STATE] == STATE_ON)
        empty = _read_switch(self.hass, self.config.get(c.CONF_EMPTY_FLOAT))
        if empty is not None:
            empty = empty == (self.config[c.CONF_EMPTY_STATE] == STATE_ON)
        if full:
            return ReservoirState.CONFLICT if empty else ReservoirState.FULL
        return ReservoirState.EMPTY if empty else ReservoirState.PARTIAL

    def update(self, now: datetime) -> None:
        """Read the sensors and advance the water balance."""
        flow_id = self.config.get(c.CONF_OUTLET_FLOW)
        total_id = self.config.get(c.CONF_OUTLET_TOTAL)
        self.outflow, _ = _read(
            self.hass,
            flow_id,
            VolumeFlowRateConverter,
            UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
        )
        total, _ = _read(self.hass, total_id, VolumeConverter, UnitOfVolume.LITERS)
        litres_out = self.outlet.advance(now, total, None if total_id else self.outflow)
        if not (flow_id or total_id):
            litres_out = None

        flows = [well.flow for well in self.wells]
        self.inflow = None if None in flows or not flows else sum(flows)

        if self.config.get(c.CONF_RESERVOIR_LEVEL):
            self.state, self.balance.stored = self._read_level()
            return
        self.state = self._read_floats()
        parts = [well.litres for well in self.wells]
        litres_in = None if None in parts else sum(parts)
        self.balance.update(self.state, self.usable, litres_in, litres_out)

    def as_dict(self) -> dict[str, Any]:
        """Return what has to survive a restart."""
        return {"balance": self.balance.as_dict(), "outlet": asdict(self.outlet)}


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


class Well:
    """One well, its pump and its logic."""

    def __init__(
        self, hass: HomeAssistant, subentry: ConfigSubentry, saved: dict[str, Any]
    ) -> None:
        """Set up the well."""
        self.hass = hass
        self.subentry = subentry
        self.config = subentry.data
        self.reservoir: Reservoir | None = None
        self.decision: Decision | None = None
        self.level: float | None = None
        self.flow: float | None = None
        self.power: float | None = None
        self.litres: float | None = None
        self.pumping: bool | None = None
        self.logic = WellLogic(
            self._load_settings(saved), LogicState.from_dict(saved.get("state", {}))
        )
        self.meter = Meter(**saved.get("meter", {}))
        self.water_today: float = saved.get("water_today", 0.0)
        self.water_day: str | None = saved.get("water_day")

    def _load_settings(self, saved: dict[str, Any]) -> Settings:
        """Combine the dialog with what was changed at runtime.

        The dialog wins for values that were edited in it since the last start.
        """
        form = self.config.get(c.CONF_SETTINGS, {})
        base = saved.get("base", {})
        values: dict[str, Any] = {"strategy": Strategy(self.config[c.CONF_STRATEGY])}
        for table, source in (
            (c.PROTECTION, self.config.get(c.CONF_PROTECTION, {})),
            (c.TIMED, form),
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
        return Settings(**values)

    @property
    def settings(self) -> Settings:
        """Return the current settings."""
        return self.logic.settings

    @property
    def runtime_settings(self) -> dict[str, Any]:
        """Return the settings that entities can change, ready for storage."""
        return {key: _plain(getattr(self.settings, key)) for key in RUNTIME_SETTINGS}

    def apply_form(self, form: dict[str, Any]) -> None:
        """Take over values that were just confirmed in the dialog."""
        for key, parse in RUNTIME_SETTINGS.items():
            if key in form:
                setattr(self.settings, key, parse(form[key]))

    @property
    def has_meter(self) -> bool:
        """Return whether pumped water is measured."""
        return bool(self.config.get(c.CONF_FLOW) or self.config.get(c.CONF_TOTAL))

    @property
    def sources(self) -> list[str]:
        """Return the entities that this well depends on."""
        keys = (
            c.CONF_PUMP,
            c.CONF_LEVEL,
            c.CONF_FLOW,
            c.CONF_TOTAL,
            c.CONF_POWER,
            c.CONF_ECONOMY_ENTITY,
        )
        return [self.config[key] for key in keys if self.config.get(key)]

    def update(self, now: datetime) -> Inputs:
        """Read the sensors of the well."""
        hass, config = self.hass, self.config
        level, level_state = _read(
            hass, config.get(c.CONF_LEVEL), DistanceConverter, UnitOfLength.METERS
        )
        if level is not None and config.get(c.CONF_LEVEL_TYPE) == c.LEVEL_FROM_TOP:
            level = config[c.CONF_WELL_DEPTH] - level
        self.level = level
        self.flow, _ = _read(
            hass,
            config.get(c.CONF_FLOW),
            VolumeFlowRateConverter,
            UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
        )
        self.power, _ = _read(
            hass, config.get(c.CONF_POWER), PowerConverter, UnitOfPower.WATT
        )
        total_id = config.get(c.CONF_TOTAL)
        total, _ = _read(hass, total_id, VolumeConverter, UnitOfVolume.LITERS)
        self.litres = self.meter.advance(now, total, None if total_id else self.flow)
        if not self.has_meter:
            self.litres = None
        if (today := now.date().isoformat()) != self.water_day:
            self.water_day, self.water_today = today, 0.0
        self.water_today += self.litres or 0.0

        gate = config.get(c.CONF_ECONOMY_ENTITY)
        seen = Inputs(
            now=now,
            switch_on=_read_switch(hass, config[c.CONF_PUMP]),
            level=level,
            level_reported=(
                dt_util.as_local(level_state.last_reported) if level_state else None
            ),
            flow=self.flow,
            power=self.power,
            economy_allowed=(_read_switch(hass, gate) is True) if gate else None,
        )
        self.pumping = self.logic.is_pumping(seen)
        if self.pumping is None and seen.switch_on is False:
            self.pumping = False
        return seen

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
    """All wells and reservoirs of the config entry."""

    def __init__(self, hass: HomeAssistant, entry: WellManagementConfigEntry) -> None:
        """Set up the system."""
        self.hass = hass
        self.entry = entry
        self.wells: dict[str, Well] = {}
        self.reservoirs: dict[str, Reservoir] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{c.DOMAIN}.{entry.entry_id}"
        )
        self._listeners: list[CALLBACK_TYPE] = []
        self._save_pending = False
        self._stopped = False

    async def async_load(self) -> None:
        """Create the wells and reservoirs from the subentries."""
        saved = await self._store.async_load() or {}
        for key, subentry in self.entry.subentries.items():
            if subentry.subentry_type == c.SUBENTRY_RESERVOIR:
                self.reservoirs[key] = Reservoir(
                    self.hass, subentry, saved.get(key, {})
                )
        for key, subentry in self.entry.subentries.items():
            if subentry.subentry_type == c.SUBENTRY_WELL:
                well = self.wells[key] = Well(self.hass, subentry, saved.get(key, {}))
                target = subentry.data.get(c.CONF_RESERVOIR)
                if reservoir := self.reservoirs.get(target):
                    well.reservoir = reservoir
                    reservoir.wells.append(well)

    @callback
    def async_start(self) -> None:
        """Begin to evaluate as soon as Home Assistant has started."""

        @callback
        def _started(_: HomeAssistant) -> None:
            sources: Iterable[str] = {
                source
                for part in (*self.wells.values(), *self.reservoirs.values())
                for source in part.sources
            }
            self.entry.async_on_unload(
                async_track_state_change_event(self.hass, sources, self._changed)
            )
            self.entry.async_on_unload(
                async_track_time_interval(self.hass, self._tick, TICK)
            )
            self.async_update()

        self.entry.async_on_unload(async_at_started(self.hass, _started))
        self.entry.async_on_unload(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._async_ha_stop)
        )

    @callback
    def _changed(self, _: Event) -> None:
        self.async_update()

    @callback
    def _tick(self, _: datetime) -> None:
        self.async_update()

    @callback
    def async_update(self) -> None:
        """Read everything, decide and act."""
        if self._stopped:
            return
        urgent = False
        now = dt_util.now()
        seen = {key: well.update(now) for key, well in self.wells.items()}
        for reservoir in self.reservoirs.values():
            reservoir.update(now)
        for key, well in self.wells.items():
            inputs = seen[key]
            if well.reservoir:
                inputs = Inputs(
                    **{
                        **inputs.__dict__,
                        "reservoir": well.reservoir.state,
                        "stored": well.reservoir.stored,
                    }
                )
            before = well.decision
            well.decision = well.logic.evaluate(inputs)
            if before is None or before.status is not well.decision.status:
                _LOGGER.debug(
                    "%s: %s, pump should be %s",
                    well.subentry.title,
                    well.decision.status,
                    well.decision.want,
                )
                urgent = True
            if well.decision.command is not None:
                self.entry.async_create_task(
                    self.hass, self._async_switch(well, well.decision.command)
                )
            self._update_issue(key, well)
        self._save(urgent)
        for listener in list(self._listeners):
            listener()

    @callback
    def _save(self, urgent: bool = False) -> None:
        # Calling async_delay_save again would postpone a pending write forever.
        if urgent or not self._save_pending:
            self._save_pending = True
            self._store.async_delay_save(self._data, SAVE_NOW if urgent else SAVE_DELAY)

    async def _async_switch(self, well: Well, turn_on: bool) -> None:
        pump = well.config[c.CONF_PUMP]
        _LOGGER.info(
            "%s: turning %s %s (%s)",
            well.subentry.title,
            pump,
            "on" if turn_on else "off",
            well.decision.status if well.decision else "shutdown",
        )
        try:
            await self.hass.services.async_call(
                "homeassistant",
                "turn_on" if turn_on else "turn_off",
                {ATTR_ENTITY_ID: pump},
                blocking=True,
            )
        except HomeAssistantError as err:
            # The logic notices the missing effect and repeats the command.
            _LOGGER.warning(
                "%s: %s did not respond: %s", well.subentry.title, pump, err
            )

    @callback
    def _update_issue(self, key: str, well: Well) -> None:
        fault = well.logic.state.fault
        issue_id = f"fault_{key}"
        if fault is None or well.settings.control is not Control.ACTIVE:
            ir.async_delete_issue(self.hass, c.DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            c.DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=f"fault_{fault}",
            translation_placeholders={"well": well.subentry.title},
        )

    @callback
    def async_set(self, well: Well, key: str, value: Any) -> None:
        """Change a setting at runtime."""
        if key == "control" and value is not well.settings.control:
            # Problems seen in one control state say nothing about the next.
            well.logic.reset()
        setattr(well.settings, key, value)
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_reset(self, well: Well) -> None:
        """Clear a fault."""
        well.logic.reset()
        self._save(urgent=True)
        self.async_update()

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call the listener after each evaluation."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _data(self) -> dict[str, Any]:
        self._save_pending = False
        parts = {**self.wells, **self.reservoirs}
        return {key: part.as_dict() for key, part in parts.items()}

    async def async_shutdown(self) -> None:
        """Leave no pump running without supervision."""
        self._stopped = True
        for well in self.wells.values():
            if well.settings.control is Control.ACTIVE and _read_switch(
                self.hass, well.config[c.CONF_PUMP]
            ):
                await self._async_switch(well, False)
        await self._store.async_save(self._data())

    async def _async_ha_stop(self, _: Event) -> None:
        await self.async_shutdown()

    async def async_remove(self) -> None:
        """Delete the stored data."""
        await self._store.async_remove()
