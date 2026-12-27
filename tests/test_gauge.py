"""Tests of the sensor checks."""

from datetime import datetime, timedelta

import pytest

from custom_components.well_management.gauge import Gauge, Side, Signal, judge

NOW = datetime.fromisoformat("2026-07-01T12:00:00+02:00")
LEVEL, LOW, HIGH = Signal.LEVEL, Signal.LOW, Signal.HIGH


@pytest.mark.parametrize(
    ("side", "low", "high", "suspects"),
    [
        # Full and dry at once: one of the floats, but which?
        (None, True, True, (LOW, HIGH)),
        # The number is the second witness.
        (Side.HIGH, True, True, (LOW,)),
        (Side.LOW, True, True, (HIGH,)),
        (Side.LOW, False, True, (LEVEL,)),
        (Side.LOW, None, True, (LEVEL, HIGH)),
        (Side.HIGH, True, False, (LEVEL, LOW)),
        (Side.HIGH, True, None, (LEVEL, LOW)),
        # All of this fits together.
        (Side.HIGH, False, True, ()),
        (Side.HIGH, False, False, ()),
        (Side.LOW, True, False, ()),
        (Side.LOW, False, False, ()),
        (None, False, False, ()),
        (None, None, None, ()),
    ],
)
def test_judge(side, low, high, suspects):
    assert judge(side, low, high) == suspects


def test_conflict_has_to_last_and_to_be_gone_for_a_while():
    gauge = Gauge()
    assert gauge.confirm(NOW, (LOW,)) == []
    assert gauge.confirm(NOW + timedelta(seconds=60), ()) == []
    assert gauge.confirm(NOW + timedelta(seconds=130), (LOW,)) == []
    assert gauge.confirm(NOW + timedelta(seconds=260), (LOW,)) == ["low"]
    assert gauge.confirm(NOW + timedelta(seconds=270), ()) == ["low"]
    assert gauge.confirm(NOW + timedelta(seconds=400), ()) == []


def test_impossible_levels():
    gauge = Gauge()
    assert gauge.check_level(NOW, -3, 10) == (None, True)
    assert gauge.check_level(NOW, 12, 10) == (None, True)
    assert gauge.check_level(NOW, -0.1, 10) == (0, False)
    assert Gauge().check_level(NOW, 7, None) == (7, False)
    assert gauge.check_level(NOW, None, 10) == (None, False)


def test_jump_is_believed_only_when_it_lasts():
    gauge = Gauge()

    def check(seconds, value):
        return gauge.check_level(NOW + timedelta(seconds=seconds), value, 10)

    assert check(0, 8) == (8, False)
    assert check(10, 1) == (None, True)
    assert check(20, 8) == (8, False)
    assert check(30, 1) == (None, True)
    assert check(100, 1.2) == (None, True)
    assert check(160, 1.1) == (1.1, False)
    # After a longer silence anything is possible.
    assert check(1000, 9) == (9, False)


def test_stuck_floats():
    gauge = Gauge()
    assert gauge.find_stuck(False, True, 0, 200, 300) is None
    assert gauge.find_stuck(False, True, 0, 150, 300) is HIGH
    assert gauge.find_stuck(False, False, 0, 10, 300) is None
    assert gauge.find_stuck(True, False, 200, 0, 300) is None
    assert gauge.find_stuck(True, False, 200, 0, 300) is LOW
    # Without both meters nothing can be told.
    assert Gauge().find_stuck(False, True, None, 9999, 300) is None
