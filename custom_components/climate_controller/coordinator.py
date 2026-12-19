"""Event-driven coordinator: snapshot -> engine -> actuator -> entities/logbook.

Not a DataUpdateCoordinator: nothing is polled. Evaluations run on tracked
state changes (debounced 2 s), every 60 s, and at the instants the engine
asks for (window delays, end of a min-cycle hold).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    EVENT_HOMEASSISTANT_STARTED,
    EVENT_HOMEASSISTANT_STOP,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .actuator import Actuator
from .config_model import build_engine_config, global_data
from .const import (
    CONF_ALARM,
    CONF_ALARM_STATES,
    CONF_OUTDOOR_SENSOR,
    CONF_RETURN_ENTITY,
    CONF_WEATHER,
    DEBOUNCE_S,
    DECISION_BUFFER,
    DEFAULT_ALARM_STATES,
    DOMAIN,
    EVENT_DECISION,
    STARTUP_GRACE_MIN,
    TICK_S,
)
from .engine import commands
from .engine.engine import decide
from .engine.models import (
    BoilerState,
    Decision,
    EngineConfig,
    EngineState,
    LogEvent,
    RoomMode,
    Snapshot,
    Source,
    SplitState,
)
from .storage import StateStore

_LOGGER = logging.getLogger(__name__)
_BAD = (STATE_UNAVAILABLE, STATE_UNKNOWN)


def _float(state: State | None) -> float | None:
    if state is None or state.state in _BAD:
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


def _attr_float(state: State | None, attr: str) -> float | None:
    if state is None or state.state in _BAD:
        return None
    value = state.attributes.get(attr)
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class ClimateControllerCoordinator:
    """Owns the engine state for one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Init."""
        self.hass = hass
        self.entry = entry
        self.config: EngineConfig = build_engine_config(entry)
        self.data = global_data(entry)
        self.state = EngineState()
        self.store = StateStore(hass, entry.entry_id)
        self.actuator = Actuator(hass)
        self.actuator.on_error = self._on_actuator_error
        self.decision: Decision | None = None
        self.forecast: tuple[tuple[datetime, float], ...] = ()
        self.history: deque[dict[str, Any]] = deque(maxlen=DECISION_BUFFER)
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._wakeup_unsub: CALLBACK_TYPE | None = None
        self._lock = asyncio.Lock()
        self._started_at: datetime | None = None
        self._running = False
        self._debouncer: Debouncer[Any] = Debouncer(
            hass, _LOGGER, cooldown=DEBOUNCE_S, immediate=False, function=self.async_evaluate
        )
        self._entity_by_split: dict[str, tuple[str, str]] = {}
        for split in self.config.splits.values():
            self._entity_by_split[split.switch_entity] = (split.id, "switch")
            self._entity_by_split[split.climate_entity] = (split.id, "climate")
            if split.fan_entity:
                self._entity_by_split[split.fan_entity] = (split.id, "fan")

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    async def async_setup(self) -> None:
        """Restore state and start listening."""
        self.state = await self.store.async_load()
        self._prune()
        now = dt_util.utcnow()
        for room_id, room in list(self.state.rooms.items()):
            if room.dnd_until is not None and room.dnd_until <= now:
                self._fire(LogEvent("dnd_expired_while_stopped", room_id, {}))
        self._unsubs.append(
            async_track_state_change_event(self.hass, self._tracked_entities(), self._async_state_changed)
        )
        self._unsubs.append(async_track_time_interval(self.hass, self._async_tick, timedelta(seconds=TICK_S)))
        self._unsubs.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._async_stop))
        if self.hass.is_running:
            self._start()
            await self._async_refresh_forecast()
        else:
            self._unsubs.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self._async_started))

    async def _async_started(self, _event: Event) -> None:
        self._start()
        await self._async_refresh_forecast()
        await self.async_evaluate()

    async def _async_refresh_forecast(self, _now: datetime | None = None) -> None:
        """Cache the hourly forecast of the weather entity (used for preheating)."""
        entity_id = self.data.get(CONF_WEATHER)
        if not entity_id or self.hass.states.get(entity_id) is None:
            self.forecast = ()
            return
        try:
            async with asyncio.timeout(15):
                response = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": entity_id, "type": "hourly"},
                    blocking=True,
                    return_response=True,
                )
        except (HomeAssistantError, TimeoutError, ValueError) as err:
            _LOGGER.debug("No hourly forecast from %s: %s", entity_id, err)
            self.forecast = ()
            return
        points: list[tuple[datetime, float]] = []
        data: Any = response or {}
        for item in (data.get(entity_id) or {}).get("forecast", []):
            when = dt_util.parse_datetime(str(item.get("datetime", "")))
            temp = item.get("temperature")
            if when is not None and isinstance(temp, (int, float)):
                points.append((dt_util.as_utc(when), float(temp)))
        self.forecast = tuple(points)

    @callback
    def _start(self) -> None:
        self._running = True
        self._started_at = dt_util.utcnow()

    async def _async_stop(self, _event: Event) -> None:
        await self.store.async_save_now(self.state)

    async def async_unload(self) -> None:
        """Stop and save."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._wakeup_unsub:
            self._wakeup_unsub()
            self._wakeup_unsub = None
        self._debouncer.async_cancel()
        await self.store.async_save_now(self.state)

    def _prune(self) -> None:
        for room_id in list(self.state.rooms):
            if room_id not in self.config.rooms:
                commands.forget_room(self.state, room_id)
        for split_id in list(self.state.splits) + list(self.state.split_overrides):
            if split_id not in self.config.splits:
                commands.forget_split(self.state, split_id)
        for group_id in list(self.state.groups):
            if group_id not in self.config.groups:
                del self.state.groups[group_id]

    def _tracked_entities(self) -> list[str]:
        cfg = self.config
        ids: set[str] = set(self._entity_by_split)
        for key in (CONF_OUTDOOR_SENSOR, CONF_WEATHER, CONF_ALARM, CONF_RETURN_ENTITY):
            if self.data.get(key):
                ids.add(self.data[key])
        if cfg.boiler_entity:
            ids.add(cfg.boiler_entity)
        for room in cfg.rooms.values():
            ids.add(room.temp_sensor)
            ids.update(room.window_sensors)
        return sorted(ids)

    # ------------------------------------------------------------------
    # listeners (entities)
    # ------------------------------------------------------------------

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Entities register here to be refreshed after each evaluation."""
        self._listeners.append(update)

        @callback
        def _remove() -> None:
            self._listeners.remove(update)

        return _remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # ------------------------------------------------------------------
    # triggers
    # ------------------------------------------------------------------

    async def _async_tick(self, _now: datetime) -> None:
        await self.async_evaluate()

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        self._detect_override(event)
        self._debouncer.async_schedule_call()

    @callback
    def async_request_evaluation(self) -> None:
        """Re-evaluate soon (debounced)."""
        self._debouncer.async_schedule_call()

    # ------------------------------------------------------------------
    # override detection
    # ------------------------------------------------------------------

    @callback
    def _detect_override(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        if old is None or new is None or old.state in _BAD or new.state in _BAD:
            return
        if not self._running or self._in_grace() or self.state.paused:
            return
        if self.actuator.is_own_context(new.context):
            return
        now = dt_util.utcnow()
        if entity_id == self.config.boiler_entity:
            changed = self._climate_changes(old, new, ignore_off=False)
            if changed and not self.actuator.matches_expectation(entity_id, changed):
                until = commands.register_boiler_override(self.config, self.state, now)
                self._fire(LogEvent("boiler_override", None, {"until": until.isoformat(), **_jsonable(changed)}))
                self._notify()
            return
        if entity_id not in self._entity_by_split:
            return
        split_id, role = self._entity_by_split[entity_id]
        if self.actuator.is_settling(split_id):
            # Echo of a command we just sent (device reporting its own values
            # with a fresh context while it powers on or off).
            return
        split = self.config.splits[split_id]
        if role != "switch":
            switch = self.hass.states.get(split.switch_entity)
            if switch is None or switch.state != STATE_ON:
                # Mode/setpoint/preset of a powered-off unit are not a user action on the heating.
                return
        room = self.config.split_room(split_id)
        if room is not None:
            rstate = self.state.room(room.id)
            if rstate.dnd_until is not None and now < rstate.dnd_until:
                return
        if role == "switch":
            changed = {"state": new.state} if new.state != old.state else {}
        elif role == "fan":
            old_p, new_p = old.attributes.get("preset_mode"), new.attributes.get("preset_mode")
            changed = {"preset_mode": new_p} if old_p is not None and new_p is not None and new_p != old_p else {}
        else:
            changed = self._climate_changes(old, new, ignore_off=True)
        if not changed or self.actuator.matches_expectation(entity_id, changed):
            return
        until = commands.register_split_override(self.config, self.state, split_id, now)
        self._fire(
            LogEvent(
                "override",
                room.id if room else None,
                {"split": self.config.splits[split_id].name, "until": until.isoformat(), **_jsonable(changed)},
            )
        )
        self._notify()

    @staticmethod
    def _climate_changes(old: State, new: State, ignore_off: bool) -> dict[str, Any]:
        """Relevant climate changes. For splits, the climate entity following
        the switch to/from 'off' is an echo, not a user action."""
        changed: dict[str, Any] = {}
        if new.state != old.state and not (ignore_off and "off" in (old.state, new.state)):
            changed["hvac_mode"] = new.state
        old_t, new_t = old.attributes.get(ATTR_TEMPERATURE), new.attributes.get(ATTR_TEMPERATURE)
        if (
            new_t is not None
            and old_t is not None
            and abs(float(new_t) - float(old_t)) >= 0.05
            and not (ignore_off and new.state == "off")
        ):
            changed["temperature"] = float(new_t)
        return changed

    # ------------------------------------------------------------------
    # snapshot
    # ------------------------------------------------------------------

    def _in_grace(self) -> bool:
        if self._started_at is None:
            return True
        return dt_util.utcnow() < self._started_at + timedelta(minutes=STARTUP_GRACE_MIN)

    def build_snapshot(self) -> Snapshot:
        """Read every tracked entity."""
        hass = self.hass
        cfg = self.config
        data = self.data
        get = hass.states.get
        outdoor = _float(get(data[CONF_OUTDOOR_SENSOR])) if data.get(CONF_OUTDOOR_SENSOR) else None
        weather = _attr_float(get(data[CONF_WEATHER]), "temperature") if data.get(CONF_WEATHER) else None
        alarm: bool | None = False
        if data.get(CONF_ALARM):
            st = get(data[CONF_ALARM])
            if st is None or st.state in _BAD:
                alarm = None
            else:
                alarm = st.state in (data.get(CONF_ALARM_STATES) or DEFAULT_ALARM_STATES)
        return_time = self._read_return_entity()
        splits: dict[str, SplitState] = {}
        for split in cfg.splits.values():
            sw, cl = get(split.switch_entity), get(split.climate_entity)
            fan = get(split.fan_entity) if split.fan_entity else None
            available = (
                sw is not None
                and cl is not None
                and sw.state not in _BAD
                and cl.state not in _BAD
                and (split.fan_entity is None or (fan is not None and fan.state not in _BAD))
            )
            splits[split.id] = SplitState(
                available=available,
                switch_on=sw is not None and sw.state == STATE_ON,
                hvac_mode=cl.state if cl else None,
                target_temp=_attr_float(cl, ATTR_TEMPERATURE),
                fan_preset=self._fan_preset(fan),
                temp_step=_attr_float(cl, "target_temp_step"),
                min_temp=_attr_float(cl, "min_temp"),
                max_temp=_attr_float(cl, "max_temp"),
            )
        boiler = None
        if cfg.boiler_entity:
            st = get(cfg.boiler_entity)
            boiler = BoilerState(
                available=st is not None and st.state not in _BAD,
                hvac_mode=st.state if st else None,
                target_temp=_attr_float(st, ATTR_TEMPERATURE),
            )
        windows: dict[str, bool | None] = {}
        temps: dict[str, float | None] = {}
        for room in cfg.rooms.values():
            temps[room.id] = _float(get(room.temp_sensor))
            for w in room.window_sensors:
                ws = get(w)
                windows[w] = None if ws is None or ws.state in _BAD else ws.state == STATE_ON
        return Snapshot(
            now=dt_util.utcnow(),
            tz=dt_util.get_default_time_zone(),
            outdoor_sensor=outdoor,
            outdoor_weather=weather,
            room_temps=temps,
            windows=windows,
            alarm_armed=alarm,
            return_time_entity=return_time,
            splits=splits,
            boiler=boiler,
            startup_grace=self._in_grace(),
            outdoor_forecast=self.forecast,
        )

    def _fan_preset(self, fan: State | None) -> str | None:
        """Current preset, or None when the global preset is not supported by this fan."""
        if fan is None or self.state.fan_preset not in (fan.attributes.get("preset_modes") or []):
            return None
        return fan.attributes.get("preset_mode")

    def _read_return_entity(self) -> datetime | None:
        entity_id = self.data.get(CONF_RETURN_ENTITY)
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        if st is None or st.state in _BAD:
            return None
        if entity_id.startswith("input_datetime."):
            ts = st.attributes.get("timestamp")
            if ts is not None and st.attributes.get("has_date") and st.attributes.get("has_time"):
                return dt_util.as_utc(dt_util.utc_from_timestamp(float(ts)))
            parsed_local = dt_util.parse_datetime(st.state)
            if parsed_local is None:
                return None
            return dt_util.as_utc(parsed_local.replace(tzinfo=dt_util.get_default_time_zone()))
        parsed = dt_util.parse_datetime(st.state)
        return dt_util.as_utc(parsed) if parsed else None

    # ------------------------------------------------------------------
    # evaluation
    # ------------------------------------------------------------------

    async def async_evaluate(self) -> None:
        """One full cycle."""
        async with self._lock:
            snap = self.build_snapshot()
            decision = decide(self.config, snap, self.state)
            self.state = decision.state
            self.decision = decision
            # Splits are independent: send in parallel, a slow unit does not delay the others.
            await asyncio.gather(*(self.actuator.async_split(self.config, cmd) for cmd in decision.split_commands))
            if decision.boiler_command is not None:
                await self.actuator.async_boiler(self.config, decision.boiler_command)
            for event in decision.events:
                self._fire(event)
            self._record(snap, decision)
            self.store.schedule_save(self.state)
            self._schedule_wakeup(decision.next_wakeup)
        self._notify()

    @callback
    def _schedule_wakeup(self, when: datetime | None) -> None:
        if self._wakeup_unsub:
            self._wakeup_unsub()
            self._wakeup_unsub = None
        if when is None:
            return

        async def _wake(_now: datetime) -> None:
            self._wakeup_unsub = None
            await self.async_evaluate()

        self._wakeup_unsub = async_track_point_in_utc_time(self.hass, _wake, when + timedelta(seconds=1))

    def _record(self, snap: Snapshot, decision: Decision) -> None:
        if not (decision.split_commands or decision.boiler_command or decision.events):
            return
        self.history.append(
            {
                "time": snap.now.isoformat(),
                "strategy": str(decision.strategy) if decision.strategy else None,
                "presence": str(decision.presence),
                "outdoor": decision.outdoor_temp,
                "room_temps": snap.room_temps,
                "paused": self.state.paused,
                "split_commands": [c.__dict__ for c in decision.split_commands],
                "boiler_command": decision.boiler_command.__dict__ if decision.boiler_command else None,
                "events": [e.as_dict() for e in decision.events],
                "suppressed": decision.suppressed,
            }
        )

    @callback
    def _fire(self, event: LogEvent) -> None:
        data: dict[str, Any] = {"code": event.code, "params": _jsonable(event.params)}
        if event.room_id and event.room_id in self.config.rooms:
            data["room"] = self.config.rooms[event.room_id].name
            entity_id = self.room_entity_id(event.room_id)
            if entity_id:
                data["entity_id"] = entity_id
        _LOGGER.debug("decision %s", data)
        self.hass.bus.async_fire(EVENT_DECISION, data)

    @callback
    def _on_actuator_error(self, code: str, entity_id: str, service: str) -> None:
        room_id = None
        if entity_id in self._entity_by_split:
            room = self.config.split_room(self._entity_by_split[entity_id][0])
            room_id = room.id if room else None
        self._fire(LogEvent(code, room_id, {"entity": entity_id, "service": service}))

    def room_entity_id(self, room_id: str) -> str | None:
        """Entity id of a room's virtual thermostat."""
        registry = er.async_get(self.hass)
        return registry.async_get_entity_id("climate", DOMAIN, f"{self.entry.entry_id}_{room_id}_climate")

    def room_for_entity(self, entity_id: str) -> str | None:
        """Room id behind any of the integration's room entities."""
        registry = er.async_get(self.hass)
        entry = registry.async_get(entity_id)
        if entry is None or entry.config_entry_id != self.entry.entry_id:
            return None
        for room_id in self.config.rooms:
            if entry.unique_id.startswith(f"{self.entry.entry_id}_{room_id}_"):
                return room_id
        return None

    # ------------------------------------------------------------------
    # user commands
    # ------------------------------------------------------------------

    def _changed(self) -> None:
        self.store.schedule_save(self.state)
        self._notify()
        self.hass.async_create_task(self.async_evaluate())

    def tz_now(self) -> tuple[datetime, Any]:
        """(utc now, local tz)."""
        return dt_util.utcnow(), dt_util.get_default_time_zone()

    def set_room_mode(self, room_id: str, mode: RoomMode) -> None:
        """Virtual thermostat HVAC mode."""
        commands.set_room_mode(self.state, room_id, mode)
        self._changed()

    def set_room_target(self, room_id: str, target: float) -> None:
        """Virtual thermostat target."""
        now, tz = self.tz_now()
        commands.set_room_target(self.config, self.state, room_id, target, now, tz)
        self._changed()

    def set_room_preset(self, room_id: str, preset: str) -> None:
        """Virtual thermostat preset."""
        now, tz = self.tz_now()
        commands.set_room_preset(self.config, self.state, room_id, preset, now, tz)
        self._changed()

    def set_dnd(self, room_id: str, minutes: int | None = None) -> None:
        """Start DND."""
        if minutes is None:
            minutes = self.dnd_duration(room_id)
        commands.set_dnd(self.state, room_id, dt_util.utcnow(), minutes)
        self._fire(LogEvent("dnd_start", room_id, {"minutes": minutes}))
        self._changed()

    def clear_dnd(self, room_id: str) -> None:
        """Stop DND."""
        commands.clear_dnd(self.state, room_id)
        self._fire(LogEvent("dnd_end", room_id, {}))
        self._changed()

    def dnd_duration(self, room_id: str) -> int:
        """Duration used at the next DND activation."""
        room = self.state.room(room_id)
        return room.dnd_duration_min or self.config.room_dnd_min(self.config.rooms[room_id])

    def set_dnd_duration(self, room_id: str, minutes: int) -> None:
        """Number entity."""
        self.state.room(room_id).dnd_duration_min = minutes
        self.store.schedule_save(self.state)
        self._notify()

    def clear_override(self, room_id: str) -> None:
        """Back to the schedule now."""
        commands.clear_override(self.config, self.state, room_id)
        self._fire(LogEvent("override_cleared", room_id, {}))
        self._changed()

    def set_return_time(self, when: datetime | None) -> None:
        """Expected return time."""
        commands.set_return_time(self.state, when)
        self._fire(LogEvent("return_time_set", None, {"return_time": when.isoformat() if when else None}))
        self._changed()

    def reset_learning(self, room_id: str, source: Source | None) -> None:
        """Forget learned heat rates."""
        commands.reset_learning(self.state, room_id, source)
        self._fire(LogEvent("learning_reset", room_id, {"source": str(source) if source else None}))
        self._changed()

    def set_paused(self, paused: bool) -> None:
        """Global pause switch."""
        self.state.paused = paused
        self._fire(LogEvent("pause" if paused else "resume", None, {}))
        self._changed()

    def set_fan_preset(self, preset: str) -> None:
        """Global fan preset."""
        self.state.fan_preset = preset
        self._changed()

    def fan_preset_options(self) -> list[str]:
        """Presets common to every split fan entity."""
        common: set[str] | None = None
        for split in self.config.splits.values():
            if not split.fan_entity:
                continue
            st = self.hass.states.get(split.fan_entity)
            modes = set(st.attributes.get("preset_modes") or []) if st else set()
            common = modes if common is None else common & modes
        options = sorted(common or [])
        if self.state.fan_preset not in options:
            options = [self.state.fan_preset, *options]
        return options


def _jsonable(params: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in params.items():
        out[key] = value.isoformat() if isinstance(value, datetime) else value
    return out
