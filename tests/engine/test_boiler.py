"""Boiler: shared, reference room, absolute 30-min anti-short-cycle rule."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from custom_components.climate_controller.engine import commands
from custom_components.climate_controller.engine.models import BoilerPhase, EngineState, Reason, Source

from .helpers import World, make_config


def _boiler_world() -> World:
    w = World()
    w.outdoor = 0.0  # boiler strategy
    w.temps.update(living=20.5, bedroom=20.5, bath=21.5)
    return w


def test_boiler_starts_on_demand_with_reference_room_target() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    d = w.step()
    assert d.rooms["bedroom"].source == Source.BOILER
    assert d.boiler_command is not None
    assert d.boiler_command.target_temp == 20.0  # living room target, no offset
    assert w.boiler.hvac_mode == "heat"
    assert not w.on("s_bed")


def test_boiler_never_changes_state_within_30_min() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    w.step()
    assert w.state.boiler.phase == BoilerPhase.HEATING
    # Demand ends after 5 min: stop deferred.
    w.temps["bedroom"] = 20.5
    d = w.advance(minutes=5)
    assert d.boiler_command is None
    assert w.boiler.target_temp == 20.0
    deferred = w.events("boiler_deferred")
    assert deferred and deferred[0].params["remaining_min"] == 25
    w.advance(minutes=1, steps=24)
    assert w.boiler.target_temp == 20.0
    w.advance(minutes=1.1)
    assert w.boiler.target_temp == 12.0  # idle setpoint, never off
    assert w.boiler.hvac_mode == "heat"
    # New demand 2 min later: restart deferred again for 30 min.
    w.temps["bedroom"] = 18.0
    w.advance(minutes=2)
    assert w.boiler.target_temp == 12.0
    w.advance(minutes=1, steps=27)
    assert w.boiler.target_temp == 12.0
    w.advance(minutes=1.5)
    assert w.boiler.target_temp == 20.0


def test_no_exception_for_frost_or_window() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    w.step()
    w.temps["bedroom"] = 20.5
    w.advance(minutes=1, steps=31)
    assert w.boiler.target_temp == 12.0
    w.temps["bath"] = 11.0  # frost in a boiler-only room, 1 min after the stop
    d = w.advance(minutes=1)
    assert d.rooms["bath"].reason == Reason.FROST
    assert w.boiler.target_temp == 12.0
    w.advance(minutes=1, steps=29)
    assert w.boiler.target_temp == 20.0


def test_raise_allowed_any_time_while_heating() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    w.temps["living"] = 19.0
    w.step()
    commands.set_room_target(w.cfg, w.state, "living", 21.0, w.now, w.snapshot().tz)
    w.advance(minutes=2)
    assert w.boiler.target_temp == 21.0


def test_lowering_that_would_stop_is_deferred() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    w.temps["living"] = 19.5
    w.step()
    commands.set_room_target(w.cfg, w.state, "living", 19.0, w.now, w.snapshot().tz)
    w.advance(minutes=2)
    assert w.boiler.target_temp == 20.0
    w.advance(minutes=1, steps=29)
    assert w.boiler.target_temp == 19.0


def test_counter_persisted_across_restart() -> None:
    w = _boiler_world()
    w.temps["bedroom"] = 18.0
    w.step()
    restored = EngineState.from_dict(w.state.to_dict())
    assert restored.boiler.last_change == w.state.boiler.last_change
    w.state = restored
    w.temps["bedroom"] = 20.5
    w.advance(minutes=10)
    assert w.boiler.target_temp == 20.0


def test_manual_change_restarts_counter_and_suspends_control() -> None:
    w = _boiler_world()
    w.step()
    w.advance(minutes=40)
    commands.register_boiler_override(w.cfg, w.state, w.now)
    w.boiler = replace(w.boiler, target_temp=22.0)
    w.temps["bedroom"] = 20.5
    d = w.advance(minutes=60)
    assert d.boiler_command is None  # overridden for 120 min
    w.advance(minutes=61)
    assert w.events("boiler_override_end")
    assert w.boiler.target_temp == 12.0


def test_boiler_limited_by_reference_room_is_logged() -> None:
    w = _boiler_world()
    w.temps["bath"] = 18.0
    w.step()
    room_events = [e for e in w.events("room") if e.room_id == "bath"]
    assert room_events[-1].params["boiler_limited_by"] == "Living"


def test_reference_room_with_open_window_uses_schedule_target() -> None:
    w = _boiler_world()
    w.windows["binary_sensor.w_living"] = True
    w.temps["bedroom"] = 18.0
    w.step()
    d = w.advance(minutes=1)
    assert d.rooms["living"].reason == Reason.WINDOW
    assert w.boiler.target_temp == 20.0


def test_boiler_inefficient_fault_forces_splits() -> None:
    w = _boiler_world()
    w.temps["living"] = 18.0
    w.step()
    w.advance(minutes=1, steps=61)
    assert w.state.boiler.fault.active
    d = w.advance(minutes=1)
    assert d.rooms["living"].source == Source.SPLIT
    assert w.on("s_living")
    assert d.rooms["bath"].source == Source.BOILER  # no split: keeps the boiler


def test_min_boiler_cycle_cannot_go_below_30() -> None:
    cfg = make_config(boiler_min_cycle_min=5)
    assert cfg.settings.boiler_min_cycle_min == 30


def test_split_learning_ignores_shared_boiler_heating() -> None:
    w = World()
    w.temps["bedroom"] = 17.0
    w.state.boiler.phase = BoilerPhase.HEATING
    w.boiler = replace(w.boiler, target_temp=20.0)
    w.state.boiler.last_change = w.now - timedelta(minutes=1)
    w.step()
    w.temps["bedroom"] = 20.0
    w.advance(minutes=60)
    assert "split" not in w.state.room("bedroom").learning
