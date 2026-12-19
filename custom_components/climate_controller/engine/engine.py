"""The decision engine: ``decide(config, snapshot, state) -> Decision``.

Pure function: the input state is never mutated, time always comes from the
snapshot. The coordinator turns the returned commands into service calls.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
import math

from . import learning
from .models import (
    BoilerCommand,
    BoilerPhase,
    Decision,
    EngineConfig,
    EngineState,
    FaultState,
    GroupMode,
    GroupResult,
    LogEvent,
    Presence,
    Reason,
    RoomConfig,
    RoomResult,
    Snapshot,
    Source,
    SplitCommand,
    SplitState,
    Strategy,
)
from .rules import Intent, compute_intent, in_quiet_hours, update_frost, update_sensor_safety, update_window

HEAT = "heat"
COOL = "cool"
MAX_STEP_MIN = 5.0


# --------------------------------------------------------------------------
# Outdoor temperature and strategy
# --------------------------------------------------------------------------


def outdoor_temperature(snap: Snapshot) -> tuple[float | None, str | None]:
    """Sensor first, weather entity as fallback."""
    if snap.outdoor_sensor is not None:
        return snap.outdoor_sensor, "sensor"
    if snap.outdoor_weather is not None:
        return snap.outdoor_weather, "weather"
    return None, None


def update_strategy(cfg: EngineConfig, state: EngineState, outdoor: float | None) -> Strategy | None:
    """Global strategy with 0.3 °C hysteresis on both thresholds."""
    s = cfg.settings
    prev = state.strategy
    if outdoor is None:
        return prev
    h = s.balance_hysteresis
    if prev == Strategy.SUMMER:
        if outdoor >= s.summer_threshold - h:
            return Strategy.SUMMER
        prev = None
    elif outdoor > s.summer_threshold + h:
        return Strategy.SUMMER
    if outdoor > s.balance_point + h:
        return Strategy.HEAT_PUMP
    if outdoor < s.balance_point - h:
        return Strategy.BOILER
    if prev in (Strategy.HEAT_PUMP, Strategy.BOILER):
        return prev
    return Strategy.HEAT_PUMP if outdoor >= s.balance_point else Strategy.BOILER


# --------------------------------------------------------------------------
# Absence
# --------------------------------------------------------------------------


def update_absence(cfg: EngineConfig, state: EngineState, snap: Snapshot, events: list[LogEvent]) -> Presence:
    """Alarm armed -> absent; the return time comes from an action or an entity."""
    now = snap.now
    ab = state.absence
    long_h = timedelta(hours=cfg.settings.long_absence_h)
    if snap.alarm_armed and not ab.active:
        ab.active = True
        ab.armed_at = now
        if ab.return_time is not None and ab.return_time <= now:
            ab.return_time = None
            ab.return_source = None
        events.append(LogEvent("absence_start", None, {"return_time": _iso(ab.return_time)}))
    elif snap.alarm_armed is False and ab.active:
        early = ab.return_time is not None and now < ab.return_time
        events.append(LogEvent("absence_end", None, {"early": early}))
        ab.active = False
        ab.armed_at = None
        ab.return_time = None
        ab.return_source = None
    if not ab.active:
        return Presence.HOME
    entity_time = snap.return_time_entity
    if (
        entity_time is not None
        and ab.armed_at is not None
        and entity_time > ab.armed_at
        and entity_time != ab.return_time
        and (ab.return_source != "action" or ab.return_time is None)
    ):
        ab.return_time = entity_time
        ab.return_source = "entity"
        events.append(LogEvent("return_time_set", None, {"return_time": _iso(entity_time)}))
    armed_at = ab.armed_at or now
    if ab.return_time is not None:
        if now >= ab.return_time:
            return Presence.HOME
        return Presence.AWAY_SHORT if ab.return_time - armed_at < long_h else Presence.AWAY_LONG
    return Presence.AWAY_UNKNOWN_RETURN if now - armed_at < long_h else Presence.AWAY_LONG


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# --------------------------------------------------------------------------
# Faults
# --------------------------------------------------------------------------


def _fault_unavailable(
    fault: FaultState,
    available: bool,
    now: datetime,
    cfg: EngineConfig,
    events: list[LogEvent],
    room_id: str | None,
    kind: str,
) -> None:
    s = cfg.settings
    if available:
        fault.unavailable_since = None
        return
    fault.unavailable_since = fault.unavailable_since or now
    if not fault.active and now - fault.unavailable_since >= timedelta(minutes=s.unavailable_delay_min):
        _raise_fault(fault, "unavailable", now, cfg, events, room_id, kind)


def _raise_fault(
    fault: FaultState,
    cause: str,
    now: datetime,
    cfg: EngineConfig,
    events: list[LogEvent],
    room_id: str | None,
    kind: str,
) -> None:
    fault.active = True
    fault.retrying = False
    fault.cause = cause
    fault.since = now
    fault.retry_at = now + timedelta(minutes=cfg.settings.fault_retry_min)
    fault.timer_min = 0.0
    fault.baseline_temp = None
    events.append(LogEvent(f"{kind}_fault", room_id, {"cause": cause, "retry_at": _iso(fault.retry_at)}))


def _fault_retry(fault: FaultState, now: datetime, events: list[LogEvent], room_id: str | None, kind: str) -> None:
    if fault.active and fault.retry_at is not None and now >= fault.retry_at:
        fault.active = False
        fault.retrying = True
        fault.timer_min = 0.0
        fault.unavailable_since = now if fault.unavailable_since else None
        events.append(LogEvent(f"{kind}_retry", room_id, {}))


def _fault_progress(
    fault: FaultState,
    running_in_demand: bool,
    reached: bool,
    paused: bool,
    temp: float | None,
    step_min: float,
    now: datetime,
    cfg: EngineConfig,
    events: list[LogEvent],
    room_id: str | None,
    kind: str,
) -> None:
    """Progress check: the room must gain ``fault_min_rise`` every ``fault_check_min``
    of running in demand. Restarted after a window, override or DND."""
    s = cfg.settings
    if fault.active:
        return
    if reached:
        if fault.retrying:
            fault.retrying = False
            events.append(LogEvent(f"{kind}_fault_cleared", room_id, {}))
        fault.timer_min = 0.0
        fault.baseline_temp = None
        return
    if not running_in_demand or paused or temp is None:
        fault.timer_min = 0.0
        fault.baseline_temp = None
        return
    if fault.baseline_temp is None:
        fault.baseline_temp = temp
        fault.timer_min = 0.0
        return
    fault.timer_min += step_min
    if fault.timer_min < s.fault_check_min:
        return
    rise = temp - fault.baseline_temp
    if rise < s.fault_min_rise:
        _raise_fault(fault, "no_progress", now, cfg, events, room_id, kind)
        events[-1].params.update({"rise": round(rise, 2), "minutes": s.fault_check_min})
        fault.baseline_temp = None
        return
    fault.baseline_temp = temp
    fault.timer_min = 0.0


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _split_state(snap: Snapshot, split_id: str) -> SplitState:
    return snap.splits.get(split_id, SplitState(available=False))


def _boiler_phase(cfg: EngineConfig, snap: Snapshot) -> BoilerPhase | None:
    b = snap.boiler
    if b is None or not b.available:
        return None
    if b.hvac_mode == "off" or b.target_temp is None:
        return BoilerPhase.IDLE
    if b.target_temp <= cfg.settings.boiler_idle_setpoint + 0.5:
        return BoilerPhase.IDLE
    return BoilerPhase.HEATING


def _expired(until: datetime | None, now: datetime) -> bool:
    return until is not None and now >= until


# --------------------------------------------------------------------------
# decide()
# --------------------------------------------------------------------------


def decide(cfg: EngineConfig, snap: Snapshot, prev: EngineState) -> Decision:
    """Evaluate every room and return the commands to send."""
    state = copy.deepcopy(prev)
    s = cfg.settings
    now = snap.now
    events: list[LogEvent] = []
    wakeups: list[datetime] = []
    step_min = 0.0
    if state.last_eval is not None:
        step_min = min(max((now - state.last_eval).total_seconds() / 60, 0.0), MAX_STEP_MIN)
    state.last_eval = now

    # ---- outdoor, strategy, presence ----------------------------------
    outdoor, origin = outdoor_temperature(snap)
    strategy = update_strategy(cfg, state, outdoor)
    if strategy != state.strategy and strategy is not None:
        events.append(LogEvent("strategy", None, {"strategy": str(strategy), "outdoor": outdoor}))
    state.strategy = strategy
    presence = update_absence(cfg, state, snap, events)

    # ---- timers -------------------------------------------------------
    for split_id, until in list(state.split_overrides.items()):
        if now >= until:
            del state.split_overrides[split_id]
            room_cfg = cfg.split_room(split_id)
            events.append(
                LogEvent(
                    "override_end",
                    room_cfg.id if room_cfg else None,
                    {"split": cfg.splits[split_id].name if split_id in cfg.splits else split_id},
                )
            )
    if _expired(state.boiler.override_until, now):
        state.boiler.override_until = None
        events.append(LogEvent("boiler_override_end", None, {}))
    for room_id in cfg.rooms:
        room = state.room(room_id)
        if _expired(room.dnd_until, now):
            room.dnd_until = None
            events.append(LogEvent("dnd_end", room_id, {}))

    # ---- boiler health ------------------------------------------------
    boiler_cfgd = cfg.boiler_entity is not None
    boiler_phase_obs = _boiler_phase(cfg, snap)
    boiler_available = boiler_cfgd and snap.boiler is not None and snap.boiler.available
    if boiler_cfgd:
        _fault_retry(state.boiler.fault, now, events, None, "boiler")
        _fault_unavailable(state.boiler.fault, boiler_available, now, cfg, events, None, "boiler")
        if boiler_phase_obs is not None and state.boiler.phase != boiler_phase_obs:
            # Real state taken as-is (start-up, boiler's own change, override):
            # the anti-short-cycle counter is kept.
            state.boiler.phase = boiler_phase_obs
    boiler_override = state.boiler.override_until is not None

    # ---- group lock (observed) ----------------------------------------
    group_lock: dict[str, GroupMode] = {}
    conflict_off: set[str] = set()
    for group_id, group in cfg.groups.items():
        on = [
            (sp.id, _split_state(snap, sp.id))
            for sp in cfg.group_splits(group_id)
            if _split_state(snap, sp.id).available and _split_state(snap, sp.id).switch_on
        ]
        cool_on = [sid for sid, st in on if st.hvac_mode == COOL]
        heat_on = [sid for sid, st in on if st.hvac_mode != COOL]
        if group.forced_mode is not None:
            lock = group.forced_mode
        elif cool_on:
            lock = GroupMode.COOL
        elif heat_on:
            lock = GroupMode.HEAT
        else:
            lock = GroupMode.IDLE
        if lock == GroupMode.COOL:
            for sid in heat_on:
                if sid not in state.split_overrides:
                    conflict_off.add(sid)
            if heat_on and state.groups.get(group_id) != "conflict":
                events.append(LogEvent("group_conflict", None, {"group": group.name, "splits": heat_on}))
        group_lock[group_id] = lock
        state.groups[group_id] = "conflict" if (lock == GroupMode.COOL and heat_on) else str(lock)

    # ---- per-room intent and source -----------------------------------
    intents: dict[str, Intent] = {}
    sources: dict[str, Source] = {}
    fallback: dict[str, bool] = {}
    for room_id, room_cfg in cfg.rooms.items():
        room = state.room(room_id)
        temp = snap.room_temps.get(room_id)
        update_sensor_safety(room, temp, now, cfg)
        wake = update_window(room_cfg, room, snap, cfg, events)
        if wake:
            wakeups.append(wake)
        update_frost(room, temp, cfg)

        # Split faults: unavailability and retry.
        if room_cfg.split_ids:
            _fault_retry(room.split_fault, now, events, room_id, "split")
            all_available = all(_split_state(snap, sid).available for sid in room_cfg.split_ids)
            _fault_unavailable(room.split_fault, all_available, now, cfg, events, room_id, "split")

        intent = compute_intent(
            cfg, room_cfg, room, snap, state, strategy, presence, outdoor, state.absence.return_time, events
        )
        # Quiet hours: the room's splits never run (frost protection excepted).
        if room_cfg.split_ids and not intent.frost and in_quiet_hours(room_cfg, now, snap.tz):
            intent.quiet = True
            intent.allow_split = False
            if intent.reason in (Reason.SCHEDULE, Reason.MANUAL, Reason.PREHEAT):
                intent.reason = Reason.QUIET_HOURS
        intents[room_id] = intent
        source, is_fallback = _select_source(cfg, room_cfg, room.split_fault, intent, strategy, snap, state, group_lock)
        if is_fallback and intent.reason in (Reason.SCHEDULE, Reason.MANUAL, Reason.PREHEAT):
            intent.reason = Reason.FAULT_FALLBACK
        sources[room_id] = source
        fallback[room_id] = is_fallback

        # Demand with hysteresis.
        target = intent.target
        if target is None or source == Source.NONE:
            room.demand = False
        elif intent.safety:
            room.demand = True
        elif temp is not None:
            if temp < target - s.target_tolerance:
                room.demand = True
            elif temp >= target:
                room.demand = False

    # ---- compressor sharing -------------------------------------------
    # A group whose compressor already runs (or is about to) for one room lets
    # another room of the group close to its target start now, rather than
    # starting on its own a bit later.
    if s.share_margin > 0:
        running_groups: set[str] = set()
        for room_id, room_cfg in cfg.rooms.items():
            for sid in room_cfg.split_ids:
                st = _split_state(snap, sid)
                group_id = cfg.splits[sid].group_id
                if group_lock.get(group_id) == GroupMode.COOL or not st.available:
                    continue
                if (st.switch_on and st.hvac_mode != COOL) or (
                    sources[room_id] == Source.SPLIT and state.room(room_id).demand
                ):
                    running_groups.add(group_id)
        for room_id, room_cfg in cfg.rooms.items():
            room = state.room(room_id)
            intent = intents[room_id]
            temp = snap.room_temps.get(room_id)
            if (
                room.demand
                or sources[room_id] != Source.SPLIT
                or intent.target is None
                or temp is None
                or intent.frost
                or intent.safety
                or temp > intent.target - s.share_margin
            ):
                continue
            if any(cfg.splits[sid].group_id in running_groups for sid in room_cfg.split_ids):
                room.demand = True
                events.append(LogEvent("compressor_share", room_id, {"target": intent.target}))

    # ---- split commands -----------------------------------------------
    split_commands: list[SplitCommand] = []
    suppressed: list[str] = []
    held_rooms: set[str] = set()
    min_cycle = timedelta(minutes=s.min_cycle_min)
    will_be_on: dict[str, bool] = {}

    for room_id, room_cfg in cfg.rooms.items():
        room = state.room(room_id)
        intent = intents[room_id]
        source = sources[room_id]
        offset = cfg.room_offset(room_cfg)
        for split_id in room_cfg.split_ids:
            st = _split_state(snap, split_id)
            will_be_on[split_id] = st.available and st.switch_on
            if not st.available:
                continue
            rt = state.split(split_id)
            overridden = split_id in state.split_overrides
            manual_cool = st.switch_on and st.hvac_mode == COOL

            # Safety stops first: window, mode conflict.
            if st.switch_on and (intent.window or split_id in conflict_off):
                cmd = SplitCommand(split_id, on=False)
                if _emit(cmd, split_commands, suppressed, state, snap, frost=False):
                    will_be_on[split_id] = False
                    rt.last_off = now
                continue
            if overridden or manual_cool:
                continue
            if intent.dnd:
                continue
            # Quiet hours: stop at once (noise), without waiting for the min cycle.
            if intent.quiet:
                if st.switch_on and _emit(
                    SplitCommand(split_id, on=False), split_commands, suppressed, state, snap, frost=False
                ):
                    will_be_on[split_id] = False
                    rt.last_off = now
                continue
            if intent.target is None and intent.frost is False and not st.switch_on:
                continue

            lock = group_lock.get(cfg.splits[split_id].group_id, GroupMode.IDLE)
            want_on = source == Source.SPLIT and room.demand and intent.target is not None and lock != GroupMode.COOL
            setpoint = split_setpoint((intent.target or 0) + offset, st, cfg.splits[split_id].temp_step)
            if want_on and not st.switch_on:
                if not intent.frost and rt.last_off is not None and now - rt.last_off < min_cycle:
                    held_rooms.add(room_id)
                    wakeups.append(rt.last_off + min_cycle)
                    continue
                cmd = SplitCommand(split_id, True, HEAT, setpoint, state.fan_preset, frost=intent.frost)
                if _emit(cmd, split_commands, suppressed, state, snap, frost=intent.frost):
                    rt.last_on = now
                    will_be_on[split_id] = True
            elif want_on and st.switch_on:
                if (
                    st.hvac_mode != HEAT
                    or st.target_temp is None
                    or abs(st.target_temp - setpoint) >= 0.05
                    or (st.fan_preset is not None and st.fan_preset != state.fan_preset)
                ):
                    cmd = SplitCommand(split_id, True, HEAT, setpoint, state.fan_preset, frost=intent.frost)
                    _emit(cmd, split_commands, suppressed, state, snap, frost=intent.frost)
            elif not want_on and st.switch_on:
                if rt.last_on is not None and now - rt.last_on < min_cycle:
                    held_rooms.add(room_id)
                    wakeups.append(rt.last_on + min_cycle)
                    continue
                cmd = SplitCommand(split_id, on=False)
                if _emit(cmd, split_commands, suppressed, state, snap, frost=False):
                    rt.last_off = now
                    will_be_on[split_id] = False

    # ---- boiler -------------------------------------------------------
    boiler_command: BoilerCommand | None = None
    boiler_demand = False
    frost_boiler = False
    ref_id = cfg.reference_room()
    if boiler_cfgd:
        for room_id in cfg.rooms:
            if sources[room_id] == Source.BOILER and state.room(room_id).demand:
                boiler_demand = True
                frost_boiler = frost_boiler or intents[room_id].frost
        ref_target = _reference_target(cfg, intents, ref_id)
        desired_phase = BoilerPhase.HEATING if boiler_demand else BoilerPhase.IDLE
        heat_target = max(ref_target, s.frost_temp + s.frost_margin)
        desired_target = heat_target if boiler_demand else s.boiler_idle_setpoint
        boiler_command = _boiler_control(
            cfg,
            state,
            snap,
            desired_phase,
            desired_target,
            ref_id,
            boiler_override,
            frost_boiler,
            events,
            wakeups,
            suppressed,
        )
        # Boiler 'target not reached' timer, on the reference room only.
        ref_temp = snap.room_temps.get(ref_id) if ref_id else None
        if ref_id is not None and not state.boiler.fault.active:
            ref_room = state.room(ref_id)
            ref_intent = intents[ref_id]
            heating = state.boiler.phase == BoilerPhase.HEATING
            reached = ref_temp is not None and ref_temp >= heat_target - s.target_tolerance
            _fault_progress(
                state.boiler.fault,
                running_in_demand=heating and ref_temp is not None and boiler_demand,
                reached=reached,
                paused=ref_intent.window or boiler_override or ref_room.sensor_safety,
                temp=ref_temp,
                step_min=step_min,
                now=now,
                cfg=cfg,
                events=events,
                room_id=None,
                kind="boiler",
            )

    # ---- split fault timers, learning, results --------------------------
    rooms: dict[str, RoomResult] = {}
    for room_id, room_cfg in cfg.rooms.items():
        room = state.room(room_id)
        intent = intents[room_id]
        source = sources[room_id]
        temp = snap.room_temps.get(room_id)
        any_split_on = any(will_be_on.get(sid) for sid in room_cfg.split_ids)
        overridden = any(sid in state.split_overrides for sid in room_cfg.split_ids)
        if room_cfg.split_ids:
            target = intent.target
            reached = target is not None and temp is not None and temp >= target - s.target_tolerance
            _fault_progress(
                room.split_fault,
                running_in_demand=source == Source.SPLIT and any_split_on and room.demand,
                reached=reached or not room.demand,
                paused=intent.window or intent.dnd or overridden or room.sensor_safety,
                temp=temp,
                step_min=step_min,
                now=now,
                cfg=cfg,
                events=events,
                room_id=room_id,
                kind="split",
            )

        # Learning (suspended in pause, without outdoor temperature or room sensor).
        running: Source | None = None
        if source == Source.SPLIT and any_split_on:
            running = Source.SPLIT
        elif source == Source.BOILER and state.boiler.phase == BoilerPhase.HEATING:
            running = Source.BOILER
        boiler_heating = state.boiler.phase == BoilerPhase.HEATING
        disturbed = (
            intent.window
            or intent.dnd
            or overridden
            or room.sensor_safety
            or (running == Source.SPLIT and boiler_heating and room_cfg.has_boiler)
            or state.paused
            or outdoor is None
        )
        if room.episode is not None:
            sample = learning.update_episode(room, running, now, temp, outdoor, disturbed)
            if sample is not None:
                events.append(
                    LogEvent("learned", room_id, {"rate": round(sample[0], 2), "dead_time": round(sample[1], 1)})
                )
        elif running is not None and room.demand and temp is not None and intent.target is not None and not disturbed:
            learning.start_episode(room, running, now, temp, intent.target, outdoor)

        # Preheat quality.
        if intent.preheat_goal is not None and room.preheat_goal is None:
            room.preheat_goal = intent.preheat_goal
            events.append(
                LogEvent(
                    "preheat_start",
                    room_id,
                    {"goal": _iso(intent.preheat_goal), "target": intent.target, "source": str(source)},
                )
            )
        if room.preheat_goal is not None:
            if temp is not None and intent.target is not None and temp >= intent.target:
                deviation = (now - room.preheat_goal).total_seconds() / 60
                learning.record_deviation(room, deviation)
                events.append(LogEvent("preheat_reached", room_id, {"deviation_min": round(deviation)}))
                room.preheat_goal = None
            elif now > room.preheat_goal + timedelta(hours=3):
                room.preheat_goal = None

        reason = intent.reason
        if room_id in held_rooms and reason not in (Reason.FROST, Reason.WINDOW):
            reason = Reason.MIN_CYCLE_HOLD
        rate_split = rate_boiler = None
        if room_cfg.split_ids:
            rate_split = round(learning.lookup(room, Source.SPLIT, outdoor)[0], 2)
        if room_cfg.has_boiler and boiler_cfgd:
            rate_boiler = round(learning.lookup(room, Source.BOILER, outdoor)[0], 2)
        override_until = min(
            (state.split_overrides[sid] for sid in room_cfg.split_ids if sid in state.split_overrides),
            default=None,
        )
        if override_until is None and room_cfg.has_boiler:
            override_until = state.boiler.override_until
        result = RoomResult(
            room_id=room_id,
            reason=reason,
            source=source,
            target=intent.target,
            demand=room.demand,
            current_temp=temp,
            hvac_mode=room.hvac_mode,
            next_preheat=intent.next_preheat,
            window_open=room.window_active,
            split_fault=room.split_fault.active,
            split_fault_retry=room.split_fault.retry_at if room.split_fault.active else None,
            split_fault_cause=room.split_fault.cause if room.split_fault.active else None,
            boiler_fault=room_cfg.has_boiler and state.boiler.fault.active,
            heat_rate_split=rate_split,
            heat_rate_boiler=rate_boiler,
            override_until=override_until,
            dnd_until=room.dnd_until,
            preset=intent.preset or room.manual_preset,
        )
        rooms[room_id] = result

        signature = f"{reason}|{source}|{intent.target}|{room.demand}|{any_split_on}"
        if signature != room.last_signature:
            room.last_signature = signature
            params = {
                "reason": str(reason),
                "source": str(source),
                "target": intent.target,
                "temperature": temp,
                "heating": room.demand and source != Source.NONE,
                "paused": state.paused,
            }
            if source == Source.BOILER and ref_id and ref_id != room_id:
                params["boiler_limited_by"] = cfg.rooms[ref_id].name
            if fallback[room_id]:
                params["fallback"] = True
            events.append(LogEvent("room", room_id, params))

    # ---- group results ------------------------------------------------
    groups: dict[str, GroupResult] = {}
    for group_id, group in cfg.groups.items():
        active = [sp.id for sp in cfg.group_splits(group_id) if will_be_on.get(sp.id)]
        if group.forced_mode is not None:
            mode = group.forced_mode
        elif group_lock[group_id] == GroupMode.COOL:
            mode = GroupMode.COOL
        elif active:
            mode = GroupMode.HEAT
        else:
            mode = GroupMode.IDLE
        groups[group_id] = GroupResult(group_id, mode, len(active))

    if strategy is not None and str(strategy) != state.last_strategy_logged:
        state.last_strategy_logged = str(strategy)
    if str(presence) != state.last_presence_logged:
        if state.last_presence_logged is not None:
            events.append(LogEvent("presence", None, {"presence": str(presence)}))
        state.last_presence_logged = str(presence)

    for until in state.split_overrides.values():
        wakeups.append(until)
    for room in state.rooms.values():
        if room.dnd_until:
            wakeups.append(room.dnd_until)
    future = [w for w in wakeups if w > now]
    return Decision(
        state=state,
        split_commands=split_commands,
        boiler_command=boiler_command,
        events=events,
        rooms=rooms,
        groups=groups,
        strategy=strategy,
        presence=presence,
        outdoor_temp=outdoor,
        outdoor_origin=origin,
        boiler_demand=boiler_demand,
        next_wakeup=min(future) if future else None,
        suppressed=suppressed,
    )


def split_setpoint(value: float, st: SplitState, step_override: float | None = None) -> float:
    """Round up to the split's step (heating: never below the wanted value) and clamp."""
    step = step_override or st.temp_step or 0.5
    rounded = math.ceil(round(value / step, 6)) * step
    if st.min_temp is not None:
        rounded = max(rounded, st.min_temp)
    if st.max_temp is not None:
        rounded = min(rounded, st.max_temp)
    return round(rounded, 2)


def _emit(
    cmd: SplitCommand,
    out: list[SplitCommand],
    suppressed: list[str],
    state: EngineState,
    snap: Snapshot,
    frost: bool,
) -> bool:
    """Queue a split command unless paused / starting up (frost excepted)."""
    if (state.paused or snap.startup_grace) and not frost:
        suppressed.append(f"split {cmd.split_id} -> {'on' if cmd.on else 'off'}")
        return False
    out.append(cmd)
    return True


def _select_source(
    cfg: EngineConfig,
    room_cfg: RoomConfig,
    split_fault: FaultState,
    intent: Intent,
    strategy: Strategy | None,
    snap: Snapshot,
    state: EngineState,
    group_lock: dict[str, GroupMode],
) -> tuple[Source, bool]:
    """Pick the room's source; the bool tells whether it is a fallback."""
    if intent.target is None:
        return Source.NONE, False
    has_boiler = room_cfg.has_boiler and cfg.boiler_entity is not None
    boiler_ok = (
        has_boiler
        and snap.boiler is not None
        and snap.boiler.available
        and (not state.boiler.fault.active or not room_cfg.split_ids)
    )
    usable_splits = [
        sid
        for sid in room_cfg.split_ids
        if _split_state(snap, sid).available
        and group_lock.get(cfg.splits[sid].group_id, GroupMode.IDLE) != GroupMode.COOL
    ]
    split_ok = bool(usable_splits) and not split_fault.active

    if intent.dnd:
        return (Source.BOILER, False) if has_boiler else (Source.NONE, False)

    if not room_cfg.split_ids:
        order = [Source.BOILER]
    elif strategy == Strategy.BOILER and has_boiler:
        order = [Source.BOILER, Source.SPLIT]
    else:
        order = [Source.SPLIT, Source.BOILER] if has_boiler else [Source.SPLIT]

    allowed = []
    for src in order:
        if src == Source.BOILER and not intent.allow_boiler and not intent.frost:
            continue
        if src == Source.SPLIT and not intent.allow_split and not intent.frost:
            continue
        allowed.append(src)
    if not allowed:
        return Source.NONE, False
    for index, src in enumerate(allowed):
        healthy = boiler_ok if src == Source.BOILER else split_ok
        if healthy:
            return src, index > 0
    return Source.NONE, False


def _reference_target(cfg: EngineConfig, intents: dict[str, Intent], ref_id: str | None) -> float:
    """Boiler setpoint: the reference room's effective target, else its schedule."""
    s = cfg.settings
    if ref_id is None or ref_id not in intents:
        return s.absence_temp
    intent = intents[ref_id]
    if intent.target is not None and not intent.window and intent.reason != Reason.MANUAL_OFF:
        return intent.target
    return intent.schedule_target if intent.schedule_target is not None else s.absence_temp


def _boiler_control(
    cfg: EngineConfig,
    state: EngineState,
    snap: Snapshot,
    desired_phase: BoilerPhase,
    desired_target: float,
    ref_id: str | None,
    overridden: bool,
    frost: bool,
    events: list[LogEvent],
    wakeups: list[datetime],
    suppressed: list[str],
) -> BoilerCommand | None:
    """Apply the absolute anti-short-cycle rule: no state change < 30 min apart."""
    s = cfg.settings
    now = snap.now
    b = snap.boiler
    rt = state.boiler
    if b is None or not b.available or overridden:
        return None
    current = rt.phase or BoilerPhase.IDLE
    gate = timedelta(minutes=s.boiler_min_cycle_min)
    gate_open = rt.last_change is None or now - rt.last_change >= gate
    observed_target = b.target_temp
    desired_target = round(desired_target, 1)
    paused = (state.paused or snap.startup_grace) and not frost

    def _send(phase: BoilerPhase, change: bool) -> BoilerCommand | None:
        if paused:
            suppressed.append(f"boiler -> {phase} {desired_target}")
            return None
        if change:
            rt.phase = phase
            rt.last_change = now
        rt.deferred_logged = None
        return BoilerCommand(desired_target, phase, frost=frost)

    if desired_phase != current:
        if not gate_open:
            assert rt.last_change is not None
            remaining = rt.last_change + gate - now
            wakeups.append(rt.last_change + gate)
            key = f"{desired_phase}"
            if rt.deferred_logged != key:
                rt.deferred_logged = key
                events.append(
                    LogEvent(
                        "boiler_deferred",
                        ref_id,
                        {"to": str(desired_phase), "remaining_min": max(1, round(remaining.total_seconds() / 60))},
                    )
                )
            return None
        events.append(LogEvent("boiler_phase", ref_id, {"phase": str(desired_phase), "target": desired_target}))
        return _send(desired_phase, change=True)

    if observed_target is not None and abs(observed_target - desired_target) < 0.05 and b.hvac_mode == HEAT:
        return None
    if current == BoilerPhase.HEATING:
        lowering = observed_target is not None and desired_target < observed_target
        ref_temp = snap.room_temps.get(ref_id) if ref_id else None
        would_stop = lowering and (ref_temp is None or ref_temp >= desired_target)
        if would_stop:
            if not gate_open:
                assert rt.last_change is not None
                wakeups.append(rt.last_change + gate)
                return None
            return _send(BoilerPhase.HEATING, change=True)
        return _send(BoilerPhase.HEATING, change=False)
    # Idle: adjust the idle setpoint / mode without changing state.
    return _send(BoilerPhase.IDLE, change=False)
