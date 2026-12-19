"""Per-room rules, by priority (frost first, schedule last)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from . import learning
from .models import (
    EngineConfig,
    EngineState,
    LogEvent,
    Presence,
    Reason,
    RoomConfig,
    RoomMode,
    RoomState,
    Snapshot,
    Source,
    Strategy,
)
from .schedule import current_slot, upcoming_slots

PREHEAT_HORIZON_H = 8


@dataclass
class Intent:
    """What a room wants, before source arbitration."""

    reason: Reason
    target: float | None
    preset: str | None = None
    frost: bool = False
    safety: bool = False
    window: bool = False
    dnd: bool = False
    allow_boiler: bool = True
    allow_split: bool = True
    next_preheat: datetime | None = None
    preheat_goal: datetime | None = None
    schedule_target: float | None = None
    quiet: bool = False


def expected_outdoor(snap: Snapshot, goal: datetime, fallback: float | None) -> float | None:
    """Mean forecast temperature over the 6 h before ``goal`` (preheat window),
    the current outdoor temperature when there is no forecast for it."""
    start = max(snap.now, goal - timedelta(hours=6))
    values = [t for when, t in snap.outdoor_forecast if start - timedelta(minutes=30) <= when <= goal]
    if not values:
        return fallback
    return sum(values) / len(values)


def in_quiet_hours(room_cfg: RoomConfig, now: datetime, tz: tzinfo) -> bool:
    """True inside the room's quiet window (splits never run), across midnight too."""
    start, end = room_cfg.quiet_start_min, room_cfg.quiet_end_min
    if start is None or end is None or start == end:
        return False
    local = now.astimezone(tz)
    minute = local.hour * 60 + local.minute
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def update_sensor_safety(room: RoomState, temp: float | None, now: datetime, cfg: EngineConfig) -> None:
    """Room sensor unavailable for 5 min -> safety; back for 2 min -> normal."""
    s = cfg.settings
    if temp is None:
        room.sensor_good_since = None
        room.sensor_bad_since = room.sensor_bad_since or now
        if now - room.sensor_bad_since >= timedelta(minutes=s.unavailable_delay_min):
            room.sensor_safety = True
        return
    room.sensor_bad_since = None
    if room.sensor_safety:
        room.sensor_good_since = room.sensor_good_since or now
        if now - room.sensor_good_since >= timedelta(minutes=s.sensor_recovery_min):
            room.sensor_safety = False
            room.sensor_good_since = None


def update_window(
    room_cfg: RoomConfig, room: RoomState, snap: Snapshot, cfg: EngineConfig, events: list[LogEvent]
) -> datetime | None:
    """Window state machine. Returns the next instant worth re-evaluating."""
    s = cfg.settings
    now = snap.now
    any_open = any(snap.windows.get(e) for e in room_cfg.window_sensors)
    if any_open:
        room.window_closed_since = None
        room.window_open_since = room.window_open_since or now
        deadline = room.window_open_since + timedelta(seconds=s.window_open_delay_s)
        if not room.window_active:
            if now >= deadline:
                room.window_active = True
                events.append(LogEvent("window_open", room_cfg.id, {"delay_s": s.window_open_delay_s}))
            else:
                return deadline
        return None
    room.window_open_since = None
    if room.window_active:
        room.window_closed_since = room.window_closed_since or now
        deadline = room.window_closed_since + timedelta(seconds=s.window_close_delay_s)
        if now >= deadline:
            room.window_active = False
            room.window_closed_since = None
            events.append(LogEvent("window_closed", room_cfg.id, {"delay_s": s.window_close_delay_s}))
        else:
            return deadline
    return None


def update_frost(room: RoomState, temp: float | None, cfg: EngineConfig) -> None:
    """Below 12 °C: frost protection until 12.5 °C."""
    if temp is None:
        return
    s = cfg.settings
    if temp < s.frost_temp:
        room.frost_active = True
    elif temp >= s.frost_temp + s.frost_margin:
        room.frost_active = False


def preferred_source(room_cfg: RoomConfig, cfg: EngineConfig, strategy: Strategy | None) -> Source:
    """Source the strategy designates for this room, ignoring health."""
    has_boiler = room_cfg.has_boiler and cfg.boiler_entity is not None
    if not room_cfg.split_ids:
        return Source.BOILER if has_boiler else Source.NONE
    if strategy == Strategy.BOILER and has_boiler:
        return Source.BOILER
    return Source.SPLIT


def compute_intent(
    cfg: EngineConfig,
    room_cfg: RoomConfig,
    room: RoomState,
    snap: Snapshot,
    state: EngineState,
    strategy: Strategy | None,
    presence: Presence,
    outdoor: float | None,
    return_time: datetime | None,
    events: list[LogEvent],
) -> Intent:
    """Apply the rules by priority."""
    s = cfg.settings
    now = snap.now
    schedule = cfg.room_schedule(room_cfg)
    slot = current_slot(schedule, now, snap.tz)
    schedule_target = cfg.presets.get(slot.preset, s.absence_temp)

    # A schedule transition clears temporary manual targets (not the heat mode).
    if room.manual_slot_key is not None and room.manual_slot_key != slot.key:
        room.manual_target = None
        room.manual_preset = None
        room.manual_slot_key = None
        events.append(LogEvent("manual_cleared", room_cfg.id, {"preset": slot.preset}))

    # 1. Frost protection, above everything.
    if room.frost_active:
        return Intent(Reason.FROST, s.frost_temp + s.frost_margin, frost=True, schedule_target=schedule_target)

    # 2. Room sensor unavailable: safety setpoint on the units' own sensor.
    if room.sensor_safety:
        if strategy == Strategy.SUMMER:
            return Intent(Reason.SENSOR_UNAVAILABLE, None, safety=True, schedule_target=schedule_target)
        return Intent(
            Reason.SENSOR_UNAVAILABLE,
            cfg.room_absence_temp(room_cfg),
            safety=True,
            schedule_target=schedule_target,
        )

    # 3. Open window.
    if room.window_active:
        return Intent(Reason.WINDOW, None, window=True, schedule_target=schedule_target)

    # 4. Summer: no heating, manual cooling kept.
    if strategy == Strategy.SUMMER:
        return Intent(Reason.SUMMER, None, schedule_target=schedule_target)

    # Virtual thermostat switched off by the user.
    if room.hvac_mode == RoomMode.OFF:
        return Intent(Reason.MANUAL_OFF, None, schedule_target=schedule_target)

    # 5. Do not disturb: splits untouched, boiler on the schedule target.
    if room.dnd_until is not None and now < room.dnd_until:
        return Intent(
            Reason.DND,
            schedule_target,
            preset=slot.preset,
            dnd=True,
            allow_split=False,
            schedule_target=schedule_target,
        )

    intent = _absence_or_schedule(
        cfg, room_cfg, room, snap, strategy, presence, outdoor, return_time, slot.preset, schedule_target
    )

    # 6. Manual override on one of the room's units (equipment-level).
    if any(state.split_overrides.get(sid) for sid in room_cfg.split_ids) or (
        room_cfg.has_boiler and state.boiler.override_until is not None
    ):
        intent.reason = Reason.OVERRIDE if intent.reason in (Reason.SCHEDULE, Reason.MANUAL) else intent.reason
    return intent


def _absence_or_schedule(
    cfg: EngineConfig,
    room_cfg: RoomConfig,
    room: RoomState,
    snap: Snapshot,
    strategy: Strategy | None,
    presence: Presence,
    outdoor: float | None,
    ret: datetime | None,
    slot_preset: str,
    schedule_target: float,
) -> Intent:
    s = cfg.settings
    now = snap.now
    temp = snap.room_temps.get(room_cfg.id)
    absence = cfg.room_absence_temp(room_cfg)
    split_only = not (room_cfg.has_boiler and cfg.boiler_entity is not None)

    # 7. Absence.
    if presence != Presence.HOME:
        short = presence in (Presence.AWAY_SHORT, Presence.AWAY_UNKNOWN_RETURN)
        intent = Intent(
            Reason.AWAY_SHORT if short else Reason.AWAY_LONG,
            absence,
            allow_boiler=not short,
            allow_split=(strategy == Strategy.HEAT_PUMP) or split_only or not short,
            schedule_target=schedule_target,
        )
        if ret is not None and temp is not None:
            goal_slot = current_slot(cfg.room_schedule(room_cfg), ret, snap.tz)
            goal_target = cfg.presets.get(goal_slot.preset, absence)
            if goal_target > absence:
                if short:
                    source = Source.SPLIT if intent.allow_split and room_cfg.split_ids else None
                else:
                    source = Source.BOILER if not split_only else Source.SPLIT
                if source is not None:
                    duration = learning.preheat_duration(
                        room, source, expected_outdoor(snap, ret, outdoor), temp, goal_target, s
                    )
                    start = ret - duration
                    intent.next_preheat = start
                    if now >= start:
                        intent.reason = Reason.PREHEAT
                        intent.target = goal_target
                        intent.preheat_goal = ret
                        if source == Source.BOILER:
                            intent.allow_split = strategy == Strategy.HEAT_PUMP
        return intent

    # Manual target / preset / heat mode on the virtual thermostat.
    if room.hvac_mode == RoomMode.HEAT:
        target = room.manual_target if room.manual_target is not None else schedule_target
        return Intent(Reason.MANUAL, target, preset=room.manual_preset, schedule_target=schedule_target)
    if room.manual_preset is not None and room.manual_preset in cfg.presets:
        return Intent(
            Reason.MANUAL,
            cfg.presets[room.manual_preset],
            preset=room.manual_preset,
            schedule_target=schedule_target,
        )
    if room.manual_target is not None:
        return Intent(Reason.MANUAL, room.manual_target, schedule_target=schedule_target)

    # 8. Adaptive preheating for the next warmer slot.
    intent = Intent(Reason.SCHEDULE, schedule_target, preset=slot_preset, schedule_target=schedule_target)
    if temp is None:
        return intent
    source = preferred_source(room_cfg, cfg, strategy)
    if source == Source.NONE:
        return intent
    reference = max(temp, schedule_target)
    for occ in upcoming_slots(cfg.room_schedule(room_cfg), now, snap.tz, PREHEAT_HORIZON_H):
        occ_target = cfg.presets.get(occ.preset)
        if occ_target is None:
            continue
        if occ_target <= schedule_target:
            # A cooler slot comes first: preheat only for the next one after it.
            if occ_target < schedule_target:
                break
            continue
        duration = learning.preheat_duration(
            room, source, expected_outdoor(snap, occ.start, outdoor), temp, occ_target, s
        )
        start = occ.start - duration
        intent.next_preheat = start if occ_target > reference else None
        if now >= start and occ_target > reference:
            intent.reason = Reason.PREHEAT
            intent.target = occ_target
            intent.preset = occ.preset
            intent.preheat_goal = occ.start
        break
    # 9. Schedule.
    return intent
