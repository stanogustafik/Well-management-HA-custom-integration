"""Sensors of wells and reservoirs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfLength, UnitOfVolume, UnitOfVolumeFlowRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import const as c
from .entity import ReservoirEntity, WellEntity
from .logic import ReservoirState, Status
from .runtime import Reservoir, System, Well, WellManagementConfigEntry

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

WELL_SENSORS: tuple[Description[Well], ...] = (
    Description(
        key="max_level",
        **LENGTH,
        value=lambda well: well.logic.max_level,
        exists=lambda well: bool(well.config.get(c.CONF_LEVEL)),
    ),
    Description(
        key="effective_start",
        **LENGTH,
        value=lambda well: well.logic.start_level,
        exists=lambda well: well.settings.uses_level,
    ),
    Description(
        key="water_today",
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value=lambda well: well.water_today,
        exists=lambda well: well.has_meter,
    ),
)

RESERVOIR_SENSORS: tuple[Description[Reservoir], ...] = (
    Description(
        key="stored",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value=lambda reservoir: reservoir.stored,
    ),
    Description(key="inflow", **FLOW, value=lambda reservoir: reservoir.inflow),
    Description(
        key="outflow",
        **FLOW,
        value=lambda reservoir: reservoir.outflow,
        exists=lambda reservoir: bool(reservoir.config.get(c.CONF_OUTLET_FLOW)),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WellManagementConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors."""
    system = entry.runtime_data
    for key, well in system.wells.items():
        async_add_entities(
            [
                StatusSensor(system, well),
                *(
                    WellSensor(system, well, item)
                    for item in WELL_SENSORS
                    if item.exists(well)
                ),
            ],
            config_subentry_id=key,
        )
    for key, reservoir in system.reservoirs.items():
        async_add_entities(
            [
                ReservoirStateSensor(system, reservoir),
                *(
                    ReservoirSensor(system, reservoir, item)
                    for item in RESERVOIR_SENSORS
                    if item.exists(reservoir)
                ),
            ],
            config_subentry_id=key,
        )


class WellSensor(WellEntity, SensorEntity):
    """A numeric sensor of a well."""

    entity_description: Description[Well]

    def __init__(self, system: System, well: Well, item: Description[Well]) -> None:
        """Set up the sensor."""
        super().__init__(system, well, item.key)
        self.entity_description = item

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self.entity_description.value(self.well)


class ReservoirSensor(ReservoirEntity, SensorEntity):
    """A numeric sensor of a reservoir."""

    entity_description: Description[Reservoir]

    def __init__(
        self, system: System, reservoir: Reservoir, item: Description[Reservoir]
    ) -> None:
        """Set up the sensor."""
        super().__init__(system, reservoir, item.key)
        self.entity_description = item

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self.entity_description.value(self.reservoir)


class StatusSensor(WellEntity, SensorEntity):
    """Explains what the pump does and why."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*Status]
    _unrecorded_attributes = frozenset(
        {"well_id", "reservoir_id", "pump", "level", "flow", "power", "level_type"}
        | {"well_depth", "water_level", "flow_rate", "power_draw"}
    )

    def __init__(self, system: System, well: Well) -> None:
        """Set up the sensor."""
        super().__init__(system, well, "status")

    @property
    def native_value(self) -> str | None:
        """Return the reason for the state of the pump."""
        return self.well.decision.status if self.well.decision else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details, and what the card needs to find its way."""
        well, decision = self.well, self.well.decision
        return {
            "pump_should_be_on": decision.want if decision else None,
            "until": decision.until if decision else None,
            "fault": well.logic.state.fault,
            "well_id": well.subentry.subentry_id,
            "reservoir_id": (
                well.reservoir.subentry.subentry_id if well.reservoir else None
            ),
            "pump": well.config[c.CONF_PUMP],
            "level": well.config.get(c.CONF_LEVEL),
            "level_type": well.config.get(c.CONF_LEVEL_TYPE),
            "well_depth": well.config.get(c.CONF_WELL_DEPTH),
            "flow": well.config.get(c.CONF_FLOW),
            "power": well.config.get(c.CONF_POWER),
            "water_level": well.level,
            "flow_rate": well.flow,
            "power_draw": well.power,
        }


class ReservoirStateSensor(ReservoirEntity, SensorEntity):
    """Tells how full the reservoir is, as far as its sensors know."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*ReservoirState]
    _unrecorded_attributes = frozenset(
        {"reservoir_id", "volume", "usable", "outlet_pump", "outlet_power"}
        | {"outlet_flow"}
    )

    def __init__(self, system: System, reservoir: Reservoir) -> None:
        """Set up the sensor."""
        super().__init__(system, reservoir, "reservoir_state")

    @property
    def native_value(self) -> str:
        """Return the state."""
        return self.reservoir.state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what the card needs to find its way."""
        config = self.reservoir.config
        return {
            "reservoir_id": self.reservoir.subentry.subentry_id,
            "volume": config[c.CONF_VOLUME],
            "usable": self.reservoir.usable,
            "outlet_pump": config.get(c.CONF_OUTLET_PUMP),
            "outlet_power": config.get(c.CONF_OUTLET_POWER),
            "outlet_flow": config.get(c.CONF_OUTLET_FLOW),
        }
