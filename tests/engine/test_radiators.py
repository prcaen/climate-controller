"""Rooms with radiators: the boiler runs on its own thermostat, never commanded.

Above the balance point the splits heat; below it they step aside in rooms that
also have radiators, and keep heating rooms that only have splits.
"""

from __future__ import annotations

from custom_components.climate_controller.engine.models import Reason, Source, Strategy

from .helpers import World


def _cold_world() -> World:
    w = World()
    w.outdoor = 0.0  # below the 2 °C balance point
    return w


def test_below_balance_point_splits_step_aside_in_radiator_rooms() -> None:
    w = _cold_world()
    w.temps.update(living=18.0, bedroom=18.0, office=18.0)
    d = w.step()
    assert d.strategy == Strategy.BOILER
    for room in ("living", "bedroom"):
        assert d.rooms[room].source == Source.BOILER
        assert not d.rooms[room].demand
    assert not w.on("s_living") and not w.on("s_bed")
    # Split-only room: the split keeps heating.
    assert d.rooms["office"].source == Source.SPLIT
    assert w.on("s_office")
    assert d.rooms["bath"].source == Source.BOILER


def test_crossing_the_balance_point_stops_running_splits_after_min_cycle() -> None:
    w = World()
    w.temps["living"] = 18.0
    w.step()
    assert w.on("s_living")
    w.outdoor = 0.0
    d = w.advance(minutes=10)
    assert d.rooms["living"].source == Source.BOILER
    assert d.rooms["living"].reason == Reason.MIN_CYCLE_HOLD
    assert w.on("s_living")  # 30-min minimum cycle of the split kept
    w.advance(minutes=21)
    assert not w.on("s_living")


def test_frost_protection_uses_splits_even_below_balance_point() -> None:
    w = _cold_world()
    w.temps["bedroom"] = 11.0
    d = w.step()
    assert d.rooms["bedroom"].reason == Reason.FROST
    assert d.rooms["bedroom"].source == Source.SPLIT
    assert w.on("s_bed")


def test_never_any_boiler_command_or_event() -> None:
    w = _cold_world()
    w.temps.update(living=15.0, bath=15.0)
    w.step()
    w.advance(minutes=5, steps=40)
    codes = {e.code for d in w.history for e in d.events}
    assert not [c for c in codes if c.startswith("boiler")]
    assert not hasattr(w.last, "boiler_command")
