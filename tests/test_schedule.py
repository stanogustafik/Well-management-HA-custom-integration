"""Tests of the irrigation plan."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.well_management.schedule import (
    Program,
    Run,
    find_due,
    find_next,
    put_first,
    rain_within,
    skip_key,
    still_waiting,
)

ZONE = ZoneInfo("Europe/Bratislava")
# A Wednesday.
NOW = datetime(2026, 7, 1, 4, 30, tzinfo=ZONE)


def program(
    start="05:00", days=(2, 4), zones=(("a", 10, 1), ("b", 5, 1), ("c", 20, 2))
):
    items = [{"entity_id": z, "minutes": m, "order": o} for z, m, o in zones]
    return Program("p", "Lawns", start, list(days), items)


def test_zones_with_the_same_order_run_together():
    plan = program(zones=(("c", 20, 3), ("a", 10, 1), ("x", 0, 1), ("b", 5, 1)))
    assert plan.steps("abcx") == [{"a": 600, "b": 300}, {"c": 1200}]
    assert plan.steps("c") == [{"c": 1200}]


def test_start_is_due_once():
    plan = [program()]
    at = NOW.replace(hour=5, minute=0)
    assert find_due(plan, NOW, at - timedelta(seconds=1)) == []
    assert find_due(plan, at - timedelta(seconds=1), at) == [(plan[0], at)]
    assert find_due(plan, at, at + timedelta(minutes=1)) == []
    thursday = NOW + timedelta(days=1)
    assert find_due(plan, thursday, thursday + timedelta(hours=2)) == []


def test_start_just_before_midnight_is_not_lost():
    late = NOW.replace(hour=23, minute=59, second=55)
    plan = [program("23:59")]
    since = late.replace(minute=58)
    assert find_due(plan, since, late + timedelta(seconds=10))[0][1].day == 1


def test_next_start_leaves_out_skipped_ones():
    plan = [program(), program("19:00", [0])]
    plan[1].id = "q"
    assert find_next(plan, [], NOW)[1] == NOW.replace(hour=5, minute=0)
    skipped = [skip_key("p", date(2026, 7, 1)), skip_key("p", date(2026, 7, 3))]
    assert find_next(plan, skipped, NOW)[0].id == "q"
    assert find_next([program(days=[])], [], NOW) is None
    passed = [program(days=[2])]
    assert find_next(passed, [], NOW.replace(hour=6))[1].date() == date(2026, 7, 8)


def test_start_keeps_the_wall_clock_over_the_time_change():
    saturday = datetime(2026, 10, 24, 12, tzinfo=ZONE)
    at = find_next([program(days=[6])], [], saturday)[1]
    assert at.isoformat() == "2026-10-25T05:00:00+01:00"


def make_run():
    now = NOW.isoformat()
    return Run("p", "Lawns", program().steps("abc"), now, now)


def test_run_goes_through_its_steps():
    run = make_run()
    assert run.ends == NOW + timedelta(minutes=30)
    assert run.wanted(NOW) == {"a", "b"}
    assert run.wanted(NOW + timedelta(minutes=6)) == {"a"}
    now = NOW + timedelta(minutes=10, seconds=7)
    assert not run.advance(now)
    assert run.wanted(now) == {"c"}
    # Late evaluations do not make the program longer.
    assert run.ends == NOW + timedelta(minutes=30)
    assert run.advance(NOW + timedelta(minutes=30))


def test_run_does_not_wait_for_zones_that_were_closed():
    run = make_run()
    run.closed = ["a"]
    assert run.step_ends == NOW + timedelta(minutes=5)
    run.closed = ["a", "b"]
    now = NOW + timedelta(minutes=2)
    assert not run.advance(now)
    assert run.wanted(now) == {"c"}
    assert run.ends == now + timedelta(minutes=20)
    assert run.skip_step(now)


def entry(hours, amount):
    at = NOW + timedelta(hours=hours)
    return {"datetime": at.isoformat(), "precipitation": amount}


@pytest.mark.parametrize(
    ("forecast", "length", "expected"),
    [
        ([], 1, None),
        ([{"datetime": NOW.isoformat()}], 1, None),
        ([entry(0, 1), entry(1, 2), entry(5.5, 4), entry(7, 9)], 1, 5),
        # Half of the first entry is over, a quarter of the day lies ahead.
        ([entry(-0.5, 2)], 1, 1),
        ([entry(0, 8)], 24, 2),
        ([entry(-1, 0), entry(-2, 6)], 1, 0),
    ],
)
def test_rain_is_added_up(forecast, length, expected):
    assert rain_within(forecast, NOW, 6, length) == expected


def test_every_zone_gets_its_turn_when_water_is_short():
    """There is water for 25 minutes a day. No zone may stay dry."""
    steps = [{"a": 600}, {"b": 600}, {"c": 1800}, {"d": 600}]
    waiting, got = [], dict.fromkeys("abcd", 0)
    for _ in range(12):
        run = Run("p", "x", put_first(steps, waiting), NOW.isoformat(), NOW.isoformat())
        end = NOW + timedelta(minutes=25)
        assert not run.advance(end)
        waiting = still_waiting(waiting, run, end, "water")
        for step in run.steps[: run.step]:
            for zone in step:
                got[zone] += 1
        for zone in run.wanted(end):
            got[zone] += 0.5
    assert min(got.values()) >= 4


def test_only_missing_water_changes_the_order():
    run = make_run()
    now = NOW + timedelta(minutes=6)
    # "b" is finished, "a" got a part, and "c" nothing.
    assert still_waiting([], run, now, "water") == ["c", "a"]
    assert still_waiting(["b", "x"], run, now, "water") == ["x", "c", "a"]
    assert still_waiting([], run, now, "rain") == []
    assert still_waiting(["b", "c"], run, now, "manual") == ["c"]
    assert still_waiting(["a", "c", "x"], run, now, "done") == ["x"]
    assert put_first([{"a": 1}, {"b": 1, "c": 1}, {"d": 1}], ["d", "c"]) == [
        {"d": 1},
        {"b": 1, "c": 1},
        {"a": 1},
    ]
