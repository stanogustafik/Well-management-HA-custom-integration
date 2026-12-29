"""Units of sensors, including the spellings of home-made ones."""

from __future__ import annotations

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import State
from homeassistant.util.unit_conversion import BaseUnitConverter


def _plain(unit: str) -> str:
    return unit.replace("³", "3").replace(" ", "").casefold()


def find_unit(unit: str | None, converter: type[BaseUnitConverter]) -> str | None:
    """Return the official spelling of a unit, or None if it is not supported."""
    if unit is None or unit in converter.VALID_UNITS:
        return unit
    found = [
        item for item in converter.VALID_UNITS if item and _plain(item) == _plain(unit)
    ]
    # Upper and lower case can differ in meaning, as in mW and MW.
    return found[0] if len(found) == 1 else None


def is_known(state: State | None, converter: type[BaseUnitConverter]) -> bool:
    """Return whether a sensor has a supported unit or none at all."""
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return unit is None or find_unit(unit, converter) is not None
