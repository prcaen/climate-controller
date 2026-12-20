"""Schedules, learning and persistence."""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.climate_controller.engine import commands, learning
from custom_components.climate_controller.engine.models import EngineState, Presence, RoomState, Settings, Source
from custom_components.climate_controller.engine.schedule import (
    ScheduleError,
    current_slot,
    format_schedule,
    parse_days,
    parse_schedule,
    upcoming_slots,
)

from .helpers import TZ, World, local

PRESETS = {"comfort", "night", "eco"}


def test_parse_days() -> None:
    assert parse_days("mon-fri") == frozenset(range(5))
    assert parse_days("sat,sun") == frozenset({5, 6})
    assert parse_days("lun-dim") == frozenset(range(7))
    assert parse_days("fri-mon") == frozenset({4, 5, 6, 0})
    with pytest.raises(ScheduleError):
        parse_days("xyz")


def test_parse_errors() -> None:
    with pytest.raises(ScheduleError, match="unknown preset"):
        parse_schedule("s", "s", "all 07:00 warm", PRESETS)
    with pytest.raises(ScheduleError, match="days without slot"):
        parse_schedule("s", "s", "mon-fri 07:00 comfort", PRESETS)
    with pytest.raises(ScheduleError, match="invalid time"):
        parse_schedule("s", "s", "all 25:00 comfort", PRESETS)


def test_slot_across_midnight_and_roundtrip() -> None:
    sched = parse_schedule("s", "s", "mon-fri 06:00 comfort, 22:00 night\nsat-sun 08:00 comfort, 23:30 night", PRESETS)
    assert current_slot(sched, local(0, 3), TZ).preset == "night"  # Monday 03:00, from Sunday 23:30
    assert current_slot(sched, local(5, 7), TZ).preset == "night"  # Saturday 07:00, from Friday 22:00
    assert current_slot(sched, local(5, 9), TZ).preset == "comfort"
    nxt = upcoming_slots(sched, local(0, 3), TZ, 24)
    assert nxt[0].preset == "comfort" and nxt[0].start == local(0, 6)
    again = parse_schedule("s", "s", format_schedule(sched), PRESETS)
    assert set(again.slots) == set(sched.slots)


def test_learning_lookup_defaults_and_interpolation() -> None:
    room = RoomState()
    assert learning.lookup(room, Source.SPLIT, 5.0) == (2.0, 10.0)
    for _ in range(3):
        learning.record_sample(room, Source.SPLIT, 0.0, 1.0, 20.0)
        learning.record_sample(room, Source.SPLIT, 8.0, 3.0, 20.0)
    rate, _dead = learning.lookup(room, Source.SPLIT, 4.0)
    assert 1.0 < rate < 3.0
    duration = learning.preheat_duration(room, Source.SPLIT, 0.0, 16.0, 18.0, Settings())
    assert duration == timedelta(minutes=(20 + 2 / 1.0 * 60) * 1.1)
    capped = learning.preheat_duration(room, Source.SPLIT, 0.0, 5.0, 20.0, Settings())
    assert capped == timedelta(hours=4)


def test_episode_is_learned() -> None:
    w = World()
    w.temps["office"] = 17.0
    w.step()
    for minute in range(1, 81):
        w.temps["office"] = 17.0 + (0 if minute < 10 else (minute - 10) * 0.05)
        w.advance(minutes=1)
    assert w.events("learned")
    table = w.state.room("office").learning["split"]
    entry = next(iter(table.values()))
    assert entry["samples"] == 1
    assert 2.5 < entry["rate"] < 3.5


def test_short_episode_ignored() -> None:
    w = World()
    w.temps["office"] = 17.0
    w.step()
    w.temps["office"] = 20.0
    w.advance(minutes=5)
    assert "split" not in w.state.room("office").learning


def test_state_roundtrip() -> None:
    w = World()
    w.temps["living"] = 18.0
    commands.set_dnd(w.state, "office", w.now, 30)
    w.step()
    commands.register_split_override(w.cfg, w.state, "s_bed", w.now)
    data = w.state.to_dict()
    restored = EngineState.from_dict(data)
    assert restored.to_dict() == data


def test_return_time_passed_resumes_schedule() -> None:
    w = World()
    commands.start_absence(w.state, w.now, w.now + timedelta(hours=2))
    w.step()
    d = w.advance(minutes=121)
    assert d.presence == Presence.HOME
    assert not w.state.absence.active
    assert w.events("absence_end")
    assert d.next_wakeup is None or d.next_wakeup > w.now


def test_absence_wakes_up_at_return_time() -> None:
    w = World()
    when = w.now + timedelta(hours=2)
    commands.start_absence(w.state, w.now, when)
    assert w.step().next_wakeup <= when


def test_past_return_time_means_unknown() -> None:
    w = World()
    commands.start_absence(w.state, w.now, w.now - timedelta(minutes=5))
    assert w.step().presence == Presence.AWAY_UNKNOWN_RETURN


def test_sensor_recovery_after_two_minutes() -> None:
    w = World()
    w.temps["office"] = None
    w.step()
    w.advance(minutes=6)
    w.temps["office"] = 20.0
    assert w.advance().rooms["office"].reason.value == "sensor_unavailable"
    w.advance(minutes=2)
    assert w.last.rooms["office"].reason.value != "sensor_unavailable"


def test_reset_learning() -> None:
    w = World()
    learning.record_sample(w.state.room("office"), Source.SPLIT, 0.0, 1.0, 20.0)
    commands.reset_learning(w.state, "office", Source.SPLIT)
    assert "split" not in w.state.room("office").learning
