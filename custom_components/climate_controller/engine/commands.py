"""State changes requested by the user (thermostat, actions, overrides).

They mutate an :class:`EngineState` in place; the coordinator then runs
:func:`decide` again.
"""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

from .models import EngineConfig, EngineState, RoomMode, Source
from .schedule import current_slot


def set_room_mode(state: EngineState, room_id: str, mode: RoomMode) -> None:
    """auto = follow the schedule, heat = keep the manual target, off = stopped."""
    room = state.room(room_id)
    room.hvac_mode = mode
    if mode == RoomMode.AUTO:
        room.manual_target = None
        room.manual_preset = None
        room.manual_slot_key = None


def set_room_target(
    cfg: EngineConfig, state: EngineState, room_id: str, target: float, now: datetime, tz: tzinfo
) -> None:
    """Manual target: until the next schedule transition (kept in heat mode)."""
    room = state.room(room_id)
    room.manual_target = target
    room.manual_preset = None
    if room.hvac_mode == RoomMode.OFF:
        room.hvac_mode = RoomMode.AUTO
    room.manual_slot_key = (
        None if room.hvac_mode == RoomMode.HEAT else current_slot(cfg.room_schedule(cfg.rooms[room_id]), now, tz).key
    )


def set_room_preset(
    cfg: EngineConfig, state: EngineState, room_id: str, preset: str, now: datetime, tz: tzinfo
) -> None:
    """Manual preset, same validity as a manual target."""
    if preset not in cfg.presets:
        raise ValueError(f"unknown preset {preset}")
    set_room_target(cfg, state, room_id, cfg.presets[preset], now, tz)
    state.room(room_id).manual_preset = preset


def set_dnd(state: EngineState, room_id: str, now: datetime, minutes: int) -> None:
    """Start DND for ``minutes``."""
    room = state.room(room_id)
    room.dnd_until = now + timedelta(minutes=minutes)
    room.dnd_duration_min = minutes


def clear_dnd(state: EngineState, room_id: str) -> None:
    """Stop DND now."""
    state.room(room_id).dnd_until = None


def register_split_override(cfg: EngineConfig, state: EngineState, split_id: str, now: datetime) -> datetime:
    """A change made outside the integration: hands off for the room's duration."""
    room = cfg.split_room(split_id)
    minutes = cfg.room_override_min(room) if room else cfg.settings.override_duration_min
    until = now + timedelta(minutes=minutes)
    state.split_overrides[split_id] = until
    return until


def clear_override(cfg: EngineConfig, state: EngineState, room_id: str) -> None:
    """Give the room back to the schedule now."""
    room_cfg = cfg.rooms[room_id]
    for split_id in room_cfg.split_ids:
        state.split_overrides.pop(split_id, None)
    room = state.room(room_id)
    if room.hvac_mode != RoomMode.HEAT:
        room.manual_target = None
        room.manual_preset = None
        room.manual_slot_key = None


def start_absence(state: EngineState, now: datetime, return_time: datetime | None, source: str = "action") -> bool:
    """Start an absence, or change its return time. True when it was not running yet."""
    ab = state.absence
    started = not ab.active
    if started:
        ab.active = True
        ab.armed_at = now
    if return_time is not None and return_time <= now:
        return_time = None
    ab.return_time = return_time
    ab.return_source = source if return_time else None
    return started


def end_absence(state: EngineState, now: datetime) -> bool:
    """Back home now. True when an absence was running, and whether it ended early is in the log."""
    ab = state.absence
    if not ab.active:
        return False
    ab.active = False
    ab.armed_at = None
    ab.return_time = None
    ab.return_source = None
    return True


def reset_learning(state: EngineState, room_id: str, source: Source | None = None) -> None:
    """Forget the learned heat rates of a room."""
    room = state.room(room_id)
    if source is None:
        room.learning = {}
        room.preheat_deviations = []
    else:
        room.learning.pop(str(source), None)
    room.episode = None


def forget_room(state: EngineState, room_id: str) -> None:
    """Room deleted from the configuration."""
    state.rooms.pop(room_id, None)


def forget_split(state: EngineState, split_id: str) -> None:
    """Split deleted from the configuration."""
    state.splits.pop(split_id, None)
    state.split_overrides.pop(split_id, None)
