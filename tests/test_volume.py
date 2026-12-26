"""Tests of the water balance."""

from datetime import datetime, timedelta

import pytest

from custom_components.well_management.logic import ReservoirState as R
from custom_components.well_management.volume import Balance, Meter

NOW = datetime.fromisoformat("2026-07-01T12:00:00+02:00")


def test_meter_total():
    meter = Meter()
    assert meter.advance(NOW, 100.0, None) == 0
    assert meter.advance(NOW + timedelta(days=1), 130.0, None) == 30
    assert meter.advance(NOW + timedelta(days=2), 5.0, None) == 0
    assert meter.advance(NOW + timedelta(days=2), 7.0, None) == 2


def test_meter_flow():
    meter = Meter()
    meter.advance(NOW, None, 6.0)
    assert meter.advance(NOW + timedelta(seconds=10), None, 6.0) == pytest.approx(1)
    assert meter.advance(NOW + timedelta(hours=1), None, 6.0) is None


def test_balance():
    balance = Balance()
    assert balance.update(R.PARTIAL, 1700, 5, 0) is None
    assert balance.update(R.FULL, 1700, 0, 0) == 1700
    assert balance.update(R.PARTIAL, 1700, 10, 200) == 1510
    assert balance.update(R.PARTIAL, 1700, 1000, 0) == 1700
    assert balance.update(R.PARTIAL, 1700, None, 0) is None
    assert balance.update(R.EMPTY, 1700, 0, 0) == 0
