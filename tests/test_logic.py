"""Tests of the pump rules."""

from dataclasses import replace
from datetime import datetime, time, timedelta
import json

import pytest

from custom_components.well_management.logic import (
    Basis,
    Control,
    Fault,
    Inputs,
    Mode,
    PumpLogic,
    Purpose,
    Settings,
    State,
    Status,
    Strategy,
    in_window,
)
from custom_components.well_management.logic import ReservoirState as R

NOON = datetime.fromisoformat("2026-07-01T12:00:00+02:00")


class Sim:
    """Drives the logic with a switch that obeys, unless told otherwise."""

    def __init__(self, now=NOON, **settings) -> None:
        self.logic = PumpLogic(
            Settings(**{"control": Control.ACTIVE, "stop_level": 4.5, **settings})
        )
        self.obeys = True
        self.commands = []
        self.frozen_since = None
        self.seen = Inputs(
            now=now, switch_on=False, level=7.0, flow=0.0, reservoir=R.PARTIAL
        )

    def run(self, seconds=0, step=10, **changes):
        """Change what is seen, let time pass and return the last decision."""
        self.seen = replace(self.seen, **changes)
        end = self.seen.now + timedelta(seconds=seconds)
        while True:
            self.seen = replace(
                self.seen, level_reported=self.frozen_since or self.seen.now
            )
            decision = self.logic.evaluate(self.seen)
            if decision.command is not None:
                self.commands.append(decision.command)
                if self.obeys:
                    self.seen = replace(
                        self.seen,
                        switch_on=decision.command,
                        flow=5.0 if decision.command else 0.0,
                    )
            if self.seen.now >= end:
                return decision
            self.seen = replace(self.seen, now=self.seen.now + timedelta(seconds=step))

    def start(self):
        """Bring the pump to a normal run."""
        self.run(70)
        assert self.seen.switch_on
        return self


def test_starts_after_confirmed_level_and_stops_below_minimum():
    sim = Sim()
    assert sim.run().status is Status.CONFIRMING_LEVEL
    assert sim.run(60).command is True
    assert sim.run(10).status is Status.PUMPING
    # Between the levels the pump keeps running.
    assert sim.run(600, level=5.0).status is Status.PUMPING
    decision = sim.run(level=4.49)
    assert (decision.status, decision.command) == (Status.LEVEL_LOW, False)
    # Recovering above the stop level is not enough to start again.
    assert sim.run(3600, level=6.0).status is Status.WELL_RECOVERING
    assert sim.commands == [True, False]


def test_noise_does_not_start_the_pump():
    sim = Sim()
    sim.run(level=7.0)
    for _ in range(20):
        sim.run(40, level=6.6)
        sim.run(20, level=6.4)
    assert sim.commands == []


def test_adaptive_start_never_reaches_the_stop_level():
    sim = Sim()
    decision = sim.run(3600, level=4.9)
    assert sim.logic.start_level == pytest.approx(5.0)
    assert decision.status is Status.WELL_TOO_LOW
    assert sim.commands == []


def test_maximum_forgets_old_levels():
    sim = Sim(control=Control.MONITOR)
    sim.run(level=7.2)
    sim.run(23 * 3600, step=300, level=6.0)
    assert sim.logic.max_level == 7.2
    sim.run(2 * 3600, step=300)
    assert sim.logic.max_level == 6.0


def test_fixed_strategy():
    sim = Sim(strategy=Strategy.FIXED, start_level=6.0)
    assert sim.run(600, level=5.9).status is Status.WELL_RECOVERING
    sim.run(70, level=6.1)
    assert sim.commands == [True]


def test_timed_strategy_needs_no_level():
    sim = Sim(strategy=Strategy.TIMED, timed_run=600, timed_rest=3600)
    sim.run(level=None)
    assert sim.commands == [True]
    assert sim.run(620).status is Status.TIMED_REST
    assert sim.commands == [True, False]
    sim.run(3500)
    assert sim.commands == [True, False]
    sim.run(200)
    assert sim.commands == [True, False, True]


def test_maximum_mode_starts_early():
    normal, maximum = Sim(), Sim(mode=Mode.MAXIMUM)
    for sim in (normal, maximum):
        sim.run(level=7.0)
        sim.run(300, level=5.1)
    assert normal.commands == []
    assert maximum.commands == [True]


def test_rest_period_turns_a_running_pump_off():
    sim = Sim(
        now=NOON.replace(hour=22, minute=50), rest_start=time(23), rest_end=time(1)
    ).start()
    decision = sim.run(600)
    assert decision.status is Status.REST_PERIOD
    assert not sim.seen.switch_on
    assert decision.until == NOON.replace(hour=1) + timedelta(days=1)
    sim.run(7000)
    assert sim.commands == [True, False]
    sim.run(600)
    assert sim.commands == [True, False, True]


@pytest.mark.parametrize(
    ("now", "start", "end", "expected"),
    [
        (time(23), time(23), time(1), True),
        (time(0, 59), time(23), time(1), True),
        (time(1), time(23), time(1), False),
        (time(12), time(23), time(1), False),
        (time(12), time(11), time(13), True),
        (time(0), time(0), time(0), False),
    ],
)
def test_window(now, start, end, expected):
    assert in_window(now, start, end) is expected


def test_full_reservoir_waits_for_a_pump_that_stops_itself():
    sim = Sim(self_stopping=True).start()
    decision = sim.run(60, reservoir=R.FULL)
    assert (decision.status, decision.want) == (Status.RESERVOIR_FULL, None)
    assert sim.run(flow=0.0).command is False


def test_full_reservoir_stops_other_pumps_at_once():
    assert Sim().start().run(reservoir=R.FULL).command is False


def test_full_reservoir_stops_after_timeout():
    sim = Sim(self_stopping=True).start()
    sim.run(890, reservoir=R.FULL)
    assert sim.seen.switch_on
    sim.run(20)
    assert not sim.seen.switch_on


def test_low_level_beats_full_reservoir():
    sim = Sim().start()
    assert sim.run(reservoir=R.FULL, level=4.0).command is False


def test_idle_pump_at_full_reservoir_is_no_dry_run():
    """An enabled converter may rest for days behind the closed valve."""
    sim = Sim(control=Control.MONITOR)
    sim.run(3600, switch_on=True, flow=0.0, reservoir=R.FULL)
    decision = sim.run(60, reservoir=R.PARTIAL)
    assert decision.status is Status.PUMPING
    assert sim.logic.state.failures == 0


def test_dry_run_retries_then_locks_until_reset():
    sim = Sim(retries=2, retry_wait=1800)
    for attempt in range(3):
        sim.run(1900)
        assert sim.seen.switch_on or sim.commands[-1] is False
        if sim.seen.switch_on:
            sim.run(130, flow=0.0)
        for _ in range(500):
            if len(sim.commands) >= 2 * (attempt + 1):
                break
            sim.run(10, flow=0.0)
    decision = sim.run(100000, step=60, flow=0.0)
    assert decision.status is Status.FAULT
    assert sim.logic.state.fault is Fault.NO_FLOW
    assert sim.commands == [True, False] * 3
    sim.logic.reset()
    sim.run(70)
    assert sim.commands[-1] is True


def test_dry_run_waits_before_retry():
    sim = Sim().start()
    assert sim.run(130, flow=0.0).status is Status.RETRY_WAIT
    assert not sim.seen.switch_on
    assert sim.run(1500).status is Status.RETRY_WAIT
    sim.run(400)
    assert sim.commands == [True, False, True]


def test_frozen_level_stops_the_pump_and_finally_locks():
    sim = Sim(retries=1).start()
    sim.frozen_since = sim.seen.now
    assert sim.run(1810).status is Status.RETRY_WAIT
    assert sim.commands == [True, False]
    sim.run(6 * 3600)
    assert sim.logic.state.fault is Fault.LEVEL_STALE
    assert sim.commands == [True, False, True, False]


def test_steady_level_of_a_resting_well_is_not_stale():
    sim = Sim()
    sim.frozen_since = NOON - timedelta(hours=5)
    sim.run(70)
    assert sim.commands == [True]


@pytest.mark.parametrize("missing", [{"level": None}, {"reservoir": R.UNKNOWN}])
def test_lost_sensor_stops_after_grace(missing):
    sim = Sim().start()
    decision = sim.run(50, **missing)
    assert decision.status is Status.SENSOR_UNAVAILABLE
    assert sim.seen.switch_on
    sim.run(20)
    assert not sim.seen.switch_on
    sim.run(3600)
    assert sim.commands == [True, False]


def test_contradicting_floats_stop_the_pump():
    sim = Sim().start()
    assert sim.run(reservoir=R.CONFLICT).status is Status.SENSOR_CONFLICT
    assert not sim.seen.switch_on


def test_minimum_off_time_after_external_stop():
    sim = Sim().start()
    assert sim.run(switch_on=False, flow=0.0).status is Status.MIN_OFF
    sim.run(590)
    assert sim.commands == [True]
    sim.run(20)
    assert sim.commands == [True, True]


def test_starts_per_hour():
    sim = Sim(min_off=10, max_starts_per_hour=2)
    for _ in range(2):
        sim.run(100)
        sim.run(20, switch_on=False, flow=0.0)
    sim.run(switch_on=False, flow=0.0)
    assert sim.run(30).status is Status.START_LIMIT


def test_maximum_run_time():
    sim = Sim(max_run=3600).start()
    sim.run(3600)
    assert sim.commands == [True, False]
    assert sim.run().status is Status.MIN_OFF


def test_lost_off_command_is_repeated_and_reported():
    sim = Sim().start()
    sim.obeys = False
    sim.run(level=4.0)
    sim.run(50)
    assert sim.commands == [True, False]
    sim.run(20)
    assert sim.commands == [True, False, False]
    decision = sim.run(200)
    assert decision.status is Status.FAULT
    assert sim.logic.state.fault is Fault.STOP_FAILED
    # It keeps trying.
    count = len(sim.commands)
    sim.run(120)
    assert len(sim.commands) > count


def test_welded_relay_is_noticed():
    """The plug reports off, but water still flows."""
    sim = Sim().start()
    sim.obeys = False
    sim.run(level=4.0)
    sim.run(300, switch_on=False)
    assert sim.logic.state.fault is Fault.STOP_FAILED


def test_monitor_only_sends_nothing():
    sim = Sim(control=Control.MONITOR)
    decision = sim.run(100)
    assert (decision.status, decision.want) == (Status.STARTING, True)
    decision = sim.run(switch_on=True, flow=5.0, level=4.0)
    assert (decision.status, decision.want) == (Status.LEVEL_LOW, False)
    assert sim.commands == []


def test_control_off_and_missing_switch():
    assert Sim(control=Control.OFF).run().status is Status.DISABLED
    assert Sim().run(switch_on=None).status is Status.SWITCH_UNAVAILABLE


def test_economy_mode():
    sim = Sim(mode=Mode.ECONOMY, economy_reserve=1000)
    assert sim.run(300, stored=1000.0).status is Status.ECONOMY_WAIT
    sim.run(stored=900.0, economy_allowed=False)
    assert sim.commands == []
    sim.run(economy_allowed=True)
    assert sim.commands == [True]
    # Once started, it fills the reservoir completely.
    assert sim.run(60, stored=1200.0).status is Status.PUMPING


def test_low_float_beats_the_number():
    sim = Sim().start()
    decision = sim.run(low=True, level=7.0)
    assert (decision.status, decision.command) == (Status.LEVEL_LOW, False)


def test_floats_take_over_when_the_number_is_lost():
    sim = Sim().start()
    decision = sim.run(600, level=None, low=False, high=False)
    assert decision.status is Status.PUMPING
    assert decision.basis is Basis.FLOATS
    sim.run(low=True)
    assert sim.commands == [True, False]
    assert sim.run(3600, low=False).status is Status.WELL_RECOVERING
    sim.run(70, high=True)
    assert sim.commands == [True, False, True]


def test_frozen_number_is_replaced_by_floats():
    sim = Sim()
    sim.run(low=False, high=True)
    sim.start()
    sim.frozen_since = sim.seen.now
    decision = sim.run(1900)
    assert decision.basis is Basis.FLOATS
    assert sim.commands == [True]


def test_low_float_alone_waits_before_the_next_start():
    sim = Sim(strategy=Strategy.FLOATS, float_rest=3600)
    sim.run(70, level=None, low=False)
    assert sim.commands == [True]
    sim.run(low=True)
    sim.run(3500, low=False)
    assert sim.commands == [True, False]
    sim.run(200)
    assert sim.commands == [True, False, True]


def test_protected_pump_is_not_locked_without_flow():
    sim = Sim(dry_protected=True, retries=0).start()
    decision = sim.run(600, flow=0.0)
    assert decision.status is Status.NO_FLOW
    assert sim.logic.state.fault is None
    assert sim.seen.switch_on


class Guarded(Sim):
    """A pump that somebody else uses."""

    def __init__(self, **settings) -> None:
        super().__init__(
            **{
                "purpose": Purpose.GUARD,
                "strategy": Strategy.FIXED,
                "start_level": 6.0,
                "max_run": 0,
                **settings,
            }
        )


def test_guard_never_starts_a_pump_on_its_own():
    sim = Guarded()
    assert sim.run(7200).status is Status.READY
    assert sim.commands == []


@pytest.mark.parametrize("self_stopping", [True, False])
def test_guard_restores_only_pumps_that_stop_themselves(self_stopping):
    """Otherwise a pump that nobody needs any more could run without end."""
    sim = Guarded(self_stopping=self_stopping)
    sim.run(300, switch_on=True, flow=5.0)
    assert sim.commands == []
    sim.run(level=4.0)
    assert sim.commands == [False]
    assert sim.run(3600, level=5.5).status is Status.WELL_RECOVERING
    decision = sim.run(70, level=6.1)
    assert sim.commands == ([False, True] if self_stopping else [False])
    if not self_stopping:
        assert decision.status is Status.READY


def test_guard_does_not_undo_a_stop_by_the_user():
    sim = Guarded(self_stopping=True)
    sim.run(300, switch_on=True, flow=5.0)
    sim.run(7200, switch_on=False, flow=0.0)
    assert sim.commands == []


def test_guard_stops_again_when_switched_on_without_water():
    sim = Guarded()
    sim.run(level=4.0)
    sim.run(10, switch_on=True, flow=5.0)
    assert sim.commands == [False]


def test_idle_pressure_pump_is_fine_but_a_dry_one_is_not():
    sim = Guarded(self_stopping=True)
    decision = sim.run(7200, switch_on=True, flow=0.0, power=3.0)
    assert decision.status is Status.READY
    assert sim.run(130, power=800.0).status is Status.RETRY_WAIT
    assert sim.commands == [False]


def test_pump_without_switch_is_only_watched():
    sim = Guarded(has_switch=False, control=Control.ACTIVE)
    assert sim.run(600, switch_on=None, flow=5.0).status is Status.PUMPING
    decision = sim.run(600, flow=0.0)
    assert (decision.status, decision.want) == (Status.READY, None)
    assert sim.run(level=1.0).status is Status.LEVEL_LOW
    assert sim.commands == []


def test_state_survives_storage():
    sim = Sim().start()
    sim.run(130, flow=0.0)
    saved = json.loads(json.dumps(sim.logic.state.as_dict()))
    assert State.from_dict(saved) == sim.logic.state
