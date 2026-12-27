"""Sensors of wells, reservoirs and pumps."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    MATCH_ALL,
    UnitOfLength,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import const as c
from .entity import IrrigationEntity, PlaceEntity, PumpEntity, subentry_of
from .gauge import Signal
from .logic import ReservoirState, Status, Strategy
from .runtime import Place, Pump, Reservoir, System, Well, WellManagementConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class Description[T](SensorEntityDescription):
    """A sensor with a numeric value."""

    value: Callable[[T], float | None]
    exists: Callable[[T], bool] = lambda _: True


LENGTH: dict[str, Any] = {
    "device_class": SensorDeviceClass.DISTANCE,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfLength.METERS,
    "suggested_display_precision": 2,
}
FLOW: dict[str, Any] = {
    "device_class": SensorDeviceClass.VOLUME_FLOW_RATE,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
    "suggested_display_precision": 1,
}
STORED: dict[str, Any] = {
    "key": "stored",
    "device_class": SensorDeviceClass.VOLUME_STORAGE,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfVolume.LITERS,
    "suggested_display_precision": 0,
}

WATER_TODAY: Description[Pump] = Description(
    key="water_today",
    device_class=SensorDeviceClass.WATER,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfVolume.LITERS,
    suggested_display_precision=0,
    value=lambda pump: pump.water_today,
    exists=lambda pump: pump.has_meter,
)
WELL_PUMP_SENSORS: tuple[Description[Pump], ...] = (
    Description(
        key="max_level",
        **LENGTH,
        value=lambda pump: pump.logic.max_level,
        exists=lambda pump: Signal.LEVEL in pump.place.signals,
    ),
    Description(
        key="effective_start",
        **LENGTH,
        value=lambda pump: pump.logic.start_level,
        exists=lambda pump: (
            pump.settings.strategy in (Strategy.FIXED, Strategy.ADAPTIVE)
        ),
    ),
    WATER_TODAY,
)
WELL_SENSORS: tuple[Description[Well], ...] = (
    Description(
        **STORED,
        value=lambda well: well.stored,
        exists=lambda well: (
            Signal.LEVEL in well.signals and well.litres_per_unit is not None
        ),
    ),
)
RESERVOIR_SENSORS: tuple[Description[Reservoir], ...] = (
    Description(**STORED, value=lambda reservoir: reservoir.stored),
    Description(
        key="inflow",
        **FLOW,
        value=lambda reservoir: reservoir.inflow,
        exists=lambda reservoir: any(
            well.pump.pump_config.get(c.CONF_FLOW) for well in reservoir.wells
        ),
    ),
    Description(
        key="outflow",
        **FLOW,
        value=lambda reservoir: reservoir.outflow,
        exists=lambda reservoir: bool(
            reservoir.pump and reservoir.pump.pump_config.get(c.CONF_FLOW)
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors."""
    system = entry.runtime_data
    for well in system.wells:
        entities: list[SensorEntity] = [StatusSensor(system, well.pump, "status")]
        entities += [
            PumpSensor(system, well.pump, item)
            for item in WELL_PUMP_SENSORS
            if item.exists(well.pump)
        ]
        entities += [
            PlaceSensor(system, well, item)
            for item in WELL_SENSORS
            if item.exists(well)
        ]
        async_add_entities(entities, config_subentry_id=subentry_of(system, well))
    if reservoir := system.reservoir:
        entities = [ReservoirStateSensor(system, reservoir)]
        entities += [
            PlaceSensor(system, reservoir, item)
            for item in RESERVOIR_SENSORS
            if item.exists(reservoir)
        ]
        if pump := reservoir.pump:
            entities.append(StatusSensor(system, pump, "status"))
            if WATER_TODAY.exists(pump):
                entities.append(PumpSensor(system, pump, WATER_TODAY))
        async_add_entities(entities)
    if system.irrigation:
        async_add_entities(
            [
                IrrigationSensor(system.irrigation, "irrigation"),
                NextStart(system.irrigation, "next_start"),
            ]
        )


class PlaceSensor[T: Place](PlaceEntity, SensorEntity):
    """A numeric sensor of a well or a reservoir."""

    entity_description: Description[T]

    def __init__(self, system: System, place: T, item: Description[T]) -> None:
        """Set up the sensor."""
        super().__init__(system, place, item.key)
        self.entity_description = item

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self.entity_description.value(self.place)


class PumpSensor(PumpEntity, SensorEntity):
    """A numeric sensor of a pump."""

    entity_description: Description[Pump]

    def __init__(self, system: System, pump: Pump, item: Description[Pump]) -> None:
        """Set up the sensor."""
        super().__init__(system, pump, item.key)
        self.entity_description = item

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self.entity_description.value(self.pump)


def _gauge_attributes(place: Place) -> dict[str, Any]:
    """Return what the user should know about the sensors."""
    return {
        "suspects": list(place.gauge.suspects),
        "ignored": list(place.gauge.ignored),
        "lost": list(place.lost),
        "dry": place.reading.low,
        "reached": place.reading.high,
    }


def _garden_attributes(system: System, place: Place) -> dict[str, Any]:
    """Return the consumers that get their water from this place."""
    if place is not system.source:
        return {}
    return {
        "consumers": list(system.consumers),
        "consumers_locked": system.consumers_locked,
    }


class StatusSensor(PumpEntity, SensorEntity):
    """Explains what a pump does and why."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*Status]
    _unrecorded_attributes = frozenset(
        {"system_id", "system_type", "switch", "level", "flow", "power"}
        | {"height", "water_level", "flow_rate", "power_draw", "consumers"}
    )

    @property
    def native_value(self) -> str | None:
        """Return the reason for the state of the pump."""
        return self.pump.decision.status if self.pump.decision else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details, and what the card needs to find its way."""
        pump, decision = self.pump, self.pump.decision
        gauge = pump.place.gauge_config
        return {
            "pump_should_be_on": decision.want if decision else None,
            "until": decision.until if decision else None,
            "decided_by": decision.basis if decision else None,
            "fault": pump.logic.state.fault,
            **_gauge_attributes(pump.place),
            **_garden_attributes(self.system, pump.place),
            "system_id": self.system.entry.entry_id,
            "system_type": self.system.type,
            "switch": pump.switch,
            "level": gauge.get(c.CONF_LEVEL),
            "height": gauge.get(c.CONF_HEIGHT),
            "flow": pump.pump_config.get(c.CONF_FLOW),
            "power": pump.pump_config.get(c.CONF_POWER),
            "water_level": pump.place.reading.level,
            "flow_rate": pump.flow,
            "power_draw": pump.power,
        }


class ReservoirStateSensor(PlaceEntity, SensorEntity):
    """Tells how full the reservoir is, as far as its sensors know."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*ReservoirState]
    _unrecorded_attributes = frozenset(
        {"system_id", "system_type", "volume", "usable", "consumers"}
    )
    place: Reservoir

    def __init__(self, system: System, reservoir: Reservoir) -> None:
        """Set up the sensor."""
        super().__init__(system, reservoir, "reservoir_state")

    @property
    def native_value(self) -> str:
        """Return the state."""
        return self.place.state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what the card needs to find its way."""
        return {
            **_gauge_attributes(self.place),
            **_garden_attributes(self.system, self.place),
            "system_id": self.system.entry.entry_id,
            "system_type": self.system.type,
            "volume": self.place.volume,
            "usable": self.place.usable,
        }


class IrrigationSensor(IrrigationEntity, SensorEntity):
    """Tells what the irrigation does, and carries the plan for the card."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "ready", "watering"]
    _unrecorded_attributes = frozenset({MATCH_ALL})

    @property
    def native_value(self) -> str:
        """Return the state."""
        if self.irrigation.runs:
            return "watering"
        return "ready" if self.irrigation.options.enabled else "off"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the plan."""
        return {
            "system_id": self.irrigation.system.entry.entry_id,
            **self.irrigation.describe(),
        }


class NextStart(IrrigationEntity, SensorEntity):
    """Tells when the next program starts."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Return the time."""
        upcoming = self.irrigation.upcoming
        return upcoming[1] if upcoming else None
