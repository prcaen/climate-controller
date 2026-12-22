"""Acceptance scenarios from docs/spec.md, on the pure engine."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from custom_components.climate_controller.engine import commands
from custom_components.climate_controller.engine.models import (
    GroupMode,
    Presence,
    Reason,
    RoomMode,
    Source,
    SplitState,
    Strategy,
)

from .helpers import World, local, make_config


def test_heat_pump_strategy_split_heats() -> None:
    w = World()
    w.temps["living"] = 18.0
    d = w.step()
    assert d.strategy == Strategy.HEAT_PUMP
    assert d.rooms["living"].source == Source.SPLIT
    assert w.on("s_living")
    assert w.splits["s_living"].target_temp == 22.0  # +2 °C offset


def test_balance_point_hysteresis() -> None:
    w = World()
    w.outdoor = 2.2
    assert w.step().strategy == Strategy.HEAT_PUMP
    w.outdoor = 1.8
    assert w.advance().strategy == Strategy.HEAT_PUMP
    w.outdoor = 1.65
    assert w.advance().strategy == Strategy.BOILER
    w.outdoor = 2.2
    assert w.advance().strategy == Strategy.BOILER
    w.outdoor = 2.4
    assert w.advance().strategy == Strategy.HEAT_PUMP


def test_window_open_20s_no_action() -> None:
    w = World()
    w.temps["living"] = 18.0
    w.step()
    assert w.on("s_living")
    w.windows["binary_sensor.w_living"] = True
    d = w.advance(minutes=20 / 60)
    assert w.on("s_living") and not d.rooms["living"].window_open
    assert d.next_wakeup is not None
    w.windows["binary_sensor.w_living"] = False
    w.advance(minutes=1 / 60)
    assert w.on("s_living")


def test_window_open_31s_stops_split_then_resumes() -> None:
    w = World()
    w.temps["living"] = 18.0
    w.step()
    w.windows["binary_sensor.w_living"] = True
    w.advance(minutes=0)
    w.advance(minutes=31 / 60)
    assert not w.on("s_living")  # min cycle bypassed for a window
    assert w.last.rooms["living"].reason == Reason.WINDOW
    w.windows["binary_sensor.w_living"] = False
    w.advance(minutes=0)
    w.advance(minutes=2)
    assert not w.on("s_living")
    # 3 min after closing, the window is cleared; split restart waits for the 30-min min cycle.
    d = w.advance(minutes=1.1)
    assert not d.rooms["living"].window_open
    assert d.rooms["living"].reason == Reason.MIN_CYCLE_HOLD
    w.advance(minutes=1, steps=30)
    assert w.on("s_living")


def test_min_cycle_hold_on_stop() -> None:
    w = World()
    w.temps["living"] = 18.0
    w.step()
    w.temps["living"] = 20.4
    d = w.advance(minutes=10)
    assert w.on("s_living")
    assert d.rooms["living"].reason == Reason.MIN_CYCLE_HOLD
    w.advance(minutes=19)
    assert w.on("s_living")
    w.advance(minutes=1.5)
    assert not w.on("s_living")


def test_frost_overrides_window_and_dnd() -> None:
    w = World()
    w.temps["office"] = 11.8
    commands.set_dnd(w.state, "office", w.now, 120)
    d = w.step()
    assert d.rooms["office"].reason == Reason.FROST
    assert w.on("s_office")
    assert w.splits["s_office"].target_temp == 14.5


def test_frost_with_open_window() -> None:
    w = World()
    w.windows["binary_sensor.w_bed"] = True
    w.temps["bedroom"] = 15.0
    w.step()
    w.advance(minutes=1)
    assert w.last.rooms["bedroom"].reason == Reason.WINDOW
    w.temps["bedroom"] = 11.8
    d = w.advance(minutes=1)
    assert d.rooms["bedroom"].reason == Reason.FROST
    assert w.on("s_bed")


def test_split_without_progress_keeps_heating() -> None:
    w = World()
    w.temps["bedroom"] = 17.0
    w.step()
    w.advance(minutes=1, steps=180)
    assert w.on("s_bed")
    assert w.last.rooms["bedroom"].source == Source.SPLIT
    assert w.last.rooms["bedroom"].reason == Reason.SCHEDULE


def test_unavailable_split_is_driven_again_as_soon_as_it_is_back() -> None:
    w = World()
    w.temps["bedroom"] = w.temps["office"] = 17.0
    w.splits["s_bed"] = w.splits["s_office"] = SplitState(available=False)
    d = w.step()
    assert not [c for c in d.split_commands if c.split_id in ("s_bed", "s_office")]
    assert d.rooms["bedroom"].source == Source.BOILER  # radiators, on their own
    assert d.rooms["office"].source == Source.NONE
    w.advance(minutes=1, steps=20)
    w.splits["s_bed"] = w.splits["s_office"] = SplitState(True, False, "heat", 20.0, "auto")
    w.advance()
    assert w.on("s_bed") and w.on("s_office")


def test_no_schedule_preheat_when_left_to_radiators() -> None:
    w = World(now=local(0, 5))
    w.outdoor = 0.0
    w.temps.update(living=16.0, office=16.0, bath=17.0)
    w.step()
    w.advance(minutes=1, steps=119)
    assert w.last.rooms["office"].next_preheat is not None
    assert {e.room_id for e in w.events("preheat_start")} == {"office"}
    assert w.last.rooms["living"].next_preheat is None
    assert w.last.rooms["bath"].next_preheat is None


def test_override_on_split_is_respected() -> None:
    w = World()
    w.temps["living"] = 18.0
    w.step()
    commands.register_split_override(w.cfg, w.state, "s_living", w.now)
    w.splits["s_living"] = replace(w.splits["s_living"], target_temp=25.0)
    w.temps["living"] = 21.0
    d = w.advance(minutes=40)
    assert d.rooms["living"].reason == Reason.OVERRIDE
    assert not [c for c in d.split_commands if c.split_id == "s_living"]
    assert w.on("s_living")
    w.advance(minutes=81)
    assert w.events("override_end")
    assert not w.on("s_living")


def test_dnd_two_hours_left_to_radiators() -> None:
    w = World()
    w.temps["bedroom"] = 17.0
    w.step()
    assert w.on("s_bed")
    commands.set_dnd(w.state, "bedroom", w.now, 120)
    d = w.advance(minutes=40)
    assert d.rooms["bedroom"].reason == Reason.DND
    assert d.rooms["bedroom"].source == Source.BOILER
    assert w.on("s_bed")  # untouched, not even stopped
    assert not [c for c in d.split_commands if c.split_id == "s_bed"]
    w.advance(minutes=81)
    assert w.events("dnd_end")
    assert w.last.rooms["bedroom"].reason != Reason.DND


def test_absence_short_below_balance_point() -> None:
    w = World()
    w.outdoor = 0.0
    w.temps["living"] = 15.0
    commands.start_absence(w.state, w.now, w.now + timedelta(hours=4))
    d = w.step()
    assert d.presence == Presence.AWAY_SHORT
    assert d.rooms["living"].target == 16.0
    assert d.rooms["living"].source == Source.BOILER  # splits step aside, radiators on their own
    assert not w.on("s_living")
    assert d.rooms["office"].source == Source.SPLIT  # split-only room kept at 16 °C


def test_absence_long_splits_preheat_before_return() -> None:
    w = World(now=local(0, 8))
    w.temps["living"] = 16.0
    commands.start_absence(w.state, w.now, None)
    d = w.step()
    commands.start_absence(w.state, w.now, w.now + timedelta(hours=30))
    d = w.advance()
    assert d.presence == Presence.AWAY_LONG
    assert d.rooms["living"].target == 16.0
    preheat = d.rooms["living"].next_preheat
    assert preheat is not None
    w.now = preheat - timedelta(minutes=1)
    assert w.step().rooms["living"].reason == Reason.AWAY_LONG
    d = w.advance(minutes=2)
    assert d.rooms["living"].reason == Reason.PREHEAT
    assert d.rooms["living"].source == Source.SPLIT
    assert w.on("s_living")


def test_absence_long_below_balance_point_no_preheat_in_radiator_room() -> None:
    w = World(now=local(0, 8))
    w.outdoor = 0.0
    w.temps["living"] = 16.0
    w.temps["office"] = 16.0
    commands.start_absence(w.state, w.now, None)
    w.step()
    commands.start_absence(w.state, w.now, w.now + timedelta(hours=30))
    d = w.advance()
    assert d.rooms["living"].next_preheat is None  # left to the boiler's thermostat
    assert d.rooms["living"].source == Source.BOILER
    assert d.rooms["office"].next_preheat is not None  # split-only room still preheats


def test_end_absence_before_return_goes_back_to_schedule() -> None:
    w = World()
    commands.start_absence(w.state, w.now, w.now + timedelta(hours=6))
    assert w.step().presence == Presence.AWAY_SHORT
    assert commands.end_absence(w.state, w.now)
    d = w.advance(minutes=1)
    assert d.presence == Presence.HOME
    assert d.rooms["living"].reason == Reason.SCHEDULE


def test_unknown_return_becomes_long_after_8h() -> None:
    w = World()
    commands.start_absence(w.state, w.now, None)
    assert w.step().presence == Presence.AWAY_UNKNOWN_RETURN
    w.advance(minutes=8 * 60)
    assert w.last.presence == Presence.AWAY_LONG
    assert w.last.rooms["living"].next_preheat is None


def test_manual_cool_conflict_stops_integration_heat_splits() -> None:
    w = World()
    w.temps["bedroom"] = 17.0
    w.step()
    assert w.on("s_bed")
    commands.register_split_override(w.cfg, w.state, "s_living", w.now)
    w.splits["s_living"] = SplitState(True, True, "cool", 24.0, "auto")
    d = w.advance()
    assert not w.on("s_bed")
    assert w.on("s_living")
    assert d.groups["north"].mode == GroupMode.COOL
    assert w.events("group_conflict")
    assert d.rooms["bedroom"].source == Source.BOILER  # falls back, split locked out


def test_summer_no_heating_no_cooling() -> None:
    w = World()
    w.outdoor = 23.0
    w.temps["living"] = 18.0
    d = w.step()
    assert d.strategy == Strategy.SUMMER
    assert not d.split_commands
    assert all(r.source == Source.NONE for r in d.rooms.values())


def test_outdoor_sensor_unavailable_uses_weather() -> None:
    w = World()
    w.outdoor = None
    w.weather = 1.0
    d = w.step()
    assert d.outdoor_origin == "weather" and d.outdoor_temp == 1.0
    assert d.strategy == Strategy.BOILER


def test_room_sensor_unavailable_safety() -> None:
    w = World()
    w.temps["office"] = None
    w.step()
    d = w.advance(minutes=5)
    assert d.rooms["office"].reason == Reason.SENSOR_UNAVAILABLE
    assert w.on("s_office")
    assert w.splits["s_office"].target_temp == 18.0  # 16 + offset


def test_pause_sends_nothing_but_frost() -> None:
    w = World()
    w.state.paused = True
    w.temps["living"] = 18.0
    d = w.step()
    assert not d.split_commands and d.suppressed
    w.temps["office"] = 11.0
    d = w.advance()
    assert [c.split_id for c in d.split_commands] == ["s_office"]


def test_manual_target_until_next_transition() -> None:
    w = World(now=local(0, 20))
    commands.set_room_target(w.cfg, w.state, "office", 22.0, w.now, w.snapshot().tz)
    d = w.step()
    assert d.rooms["office"].target == 22.0 and d.rooms["office"].reason == Reason.MANUAL
    w.now = local(0, 22, 1)
    d = w.step()
    assert d.rooms["office"].target == 16.0


def test_heat_mode_keeps_manual_target() -> None:
    w = World(now=local(0, 20))
    commands.set_room_mode(w.state, "office", RoomMode.HEAT)
    commands.set_room_target(w.cfg, w.state, "office", 22.0, w.now, w.snapshot().tz)
    w.step()
    w.now = local(1, 3)
    assert w.step().rooms["office"].target == 22.0


def test_bathroom_schedule() -> None:
    w = World(now=local(0, 7))
    assert w.step().rooms["bath"].target == 21.0
    w.now = local(0, 9)
    assert w.step().rooms["bath"].target == 19.0
    w.now = local(0, 19)
    assert w.step().rooms["bath"].target == 21.0
    w.now = local(0, 21)
    assert w.step().rooms["bath"].target == 19.0


def test_preheat_before_comfort_slot() -> None:
    w = World(now=local(0, 3))
    w.temps["office"] = 16.0
    d = w.step()
    start = d.rooms["office"].next_preheat
    assert start is not None and start < local(0, 7)
    w.now = start + timedelta(minutes=1)
    d = w.step()
    assert d.rooms["office"].reason == Reason.PREHEAT
    assert d.rooms["office"].target == 20.0
    assert w.on("s_office")


def _quiet_world(start: int = 22 * 60, end: int = 7 * 60) -> World:
    from dataclasses import replace as dc_replace

    w = World()
    rooms = dict(w.cfg.rooms)
    rooms["bedroom"] = dc_replace(rooms["bedroom"], quiet_start_min=start, quiet_end_min=end)
    rooms["office"] = dc_replace(rooms["office"], quiet_start_min=start, quiet_end_min=end)
    w.cfg = dc_replace(w.cfg, rooms=rooms)
    return w


def test_quiet_hours_no_split_at_night_radiators_instead() -> None:
    w = _quiet_world()
    w.now = local(0, 23)
    w.temps["bedroom"] = 14.0
    d = w.step()
    assert not w.on("s_bed")
    assert d.rooms["bedroom"].source == Source.BOILER
    assert d.rooms["bedroom"].reason == Reason.QUIET_HOURS
    # Split-only room: no heating at all (frost protection excepted).
    w.temps["office"] = 14.0
    d = w.advance()
    assert not w.on("s_office")
    assert d.rooms["office"].source == Source.NONE


def test_quiet_hours_stop_running_split_at_once_and_block_preheat() -> None:
    w = _quiet_world()
    w.now = local(0, 21, 50)
    w.temps["bedroom"] = 18.0
    commands.set_room_target(w.cfg, w.state, "bedroom", 21.0, w.now, w.snapshot().tz)
    w.step()
    assert w.on("s_bed")
    w.now = local(0, 22, 1)
    w.step()
    assert not w.on("s_bed")  # min cycle not awaited
    w.now = local(1, 6, 30)  # preheat time for 07:00 comfort
    w.temps["office"] = 16.0
    w.step()
    assert not w.on("s_office")
    w.now = local(1, 7, 1)
    w.step()
    assert w.on("s_office")


def test_quiet_hours_frost_still_uses_split() -> None:
    w = _quiet_world()
    w.now = local(0, 23)
    w.temps["office"] = 11.5
    w.step()
    assert w.on("s_office")


def test_quiet_hours_manual_start_is_respected() -> None:
    w = _quiet_world()
    w.now = local(0, 23)
    commands.register_split_override(w.cfg, w.state, "s_bed", w.now)
    w.splits["s_bed"] = SplitState(True, True, "heat", 22.0, "auto")
    w.step()
    assert w.on("s_bed")


def test_setpoint_rounded_up_to_step_and_clamped() -> None:
    from custom_components.climate_controller.engine.engine import split_setpoint

    st = SplitState(True, True, "heat", 22.0, "auto", temp_step=1.0, min_temp=16.0, max_temp=30.0)
    assert split_setpoint(22.5, st) == 23.0
    assert split_setpoint(22.0, st) == 22.0
    assert split_setpoint(31.0, st) == 30.0
    assert split_setpoint(22.2, SplitState()) == 22.5  # default step 0.5
    assert split_setpoint(22.2, SplitState(), step_override=1.0) == 23.0


def test_integer_step_split_gets_no_repeated_command() -> None:
    w = World()
    w.splits["s_office"] = replace(w.splits["s_office"], temp_step=1.0)
    commands.set_room_target(w.cfg, w.state, "office", 20.5, w.now, w.snapshot().tz)
    w.temps["office"] = 19.0
    w.step()
    assert w.splits["s_office"].target_temp == 23.0
    d = w.advance()
    assert not [c for c in d.split_commands if c.split_id == "s_office"]


def test_compressor_sharing_starts_close_room_now() -> None:
    w = World()
    w.temps["living"] = 18.0  # in demand: starts the north compressor
    w.temps["bedroom"] = 20.15  # within the hysteresis band, not in demand on its own
    w.step()
    assert w.on("s_living")
    assert w.on("s_bed")
    assert w.events("compressor_share")[0].room_id == "bedroom"
    # Office is on another compressor: not started.
    w2 = World()
    w2.temps["living"] = 18.0
    w2.temps["office"] = 20.15
    w2.step()
    assert not w2.on("s_office")


def test_compressor_sharing_respects_quiet_hours_and_dnd() -> None:
    w = _quiet_world()
    w.now = local(0, 23)
    w.temps["living"] = 15.0
    w.temps["bedroom"] = 15.9
    w.step()
    assert w.on("s_living")
    assert not w.on("s_bed")
    w2 = World()
    commands.set_dnd(w2.state, "bedroom", w2.now, 60)
    w2.temps["living"] = 18.0
    w2.temps["bedroom"] = 20.15
    w2.step()
    assert not w2.on("s_bed")


def test_preheat_uses_forecast() -> None:
    from custom_components.climate_controller.engine import learning
    from custom_components.climate_controller.engine.models import Source as Src

    w = World(now=local(0, 3))
    room = w.state.room("office")
    for _ in range(3):
        learning.record_sample(room, Src.SPLIT, 8.0, 3.0, 10.0)
        learning.record_sample(room, Src.SPLIT, -4.0, 0.8, 10.0)
    w.temps["office"] = 16.0
    warm = w.step().rooms["office"].next_preheat
    w2 = World(now=local(0, 3))
    w2.state = w.state
    w2.temps["office"] = 16.0
    w2.forecast = tuple((local(0, h), -4.0) for h in range(0, 9))
    cold = w2.step().rooms["office"].next_preheat
    assert warm is not None and cold is not None and cold < warm


def test_heating_stops_above_target_and_restarts_at_target() -> None:
    w = World()
    w.temps["office"] = 19.9
    d = w.step()
    assert d.rooms["office"].demand  # below 20.0: heats
    w.temps["office"] = 20.2
    assert w.advance(minutes=31).rooms["office"].demand  # still under 20.3
    w.temps["office"] = 20.3
    assert not w.advance().rooms["office"].demand
    w.temps["office"] = 20.05
    assert not w.advance().rooms["office"].demand  # band 20.0-20.3
    w.temps["office"] = 19.95
    assert w.advance().rooms["office"].demand


def test_stop_above_target_zero_gives_previous_band() -> None:
    w = World(make_config(stop_above_target=0.0))
    w.temps["office"] = 19.75
    assert not w.step().rooms["office"].demand
    w.temps["office"] = 19.65
    assert w.advance().rooms["office"].demand
