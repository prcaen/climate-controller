"""Data model of the decision engine.

Pure Python: nothing in this package imports Home Assistant, so every rule
can be tested scenario by scenario with a simulated clock.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, tzinfo
from enum import StrEnum
from typing import Any


class Strategy(StrEnum):
    """Global heat strategy, from the outdoor temperature."""

    HEAT_PUMP = "heat_pump"
    BOILER = "boiler"
    SUMMER = "summer"


class Source(StrEnum):
    """What heats a room."""

    SPLIT = "split"
    BOILER = "boiler"
    NONE = "none"


class Presence(StrEnum):
    """Household presence, from the alarm."""

    HOME = "home"
    AWAY_SHORT = "away_short"
    AWAY_LONG = "away_long"
    AWAY_UNKNOWN_RETURN = "away_unknown_return"


class Reason(StrEnum):
    """Why a room is in its current state."""

    SCHEDULE = "schedule"
    MANUAL = "manual"
    MANUAL_OFF = "manual_off"
    PREHEAT = "preheat"
    AWAY_SHORT = "away_short"
    AWAY_LONG = "away_long"
    OVERRIDE = "override"
    DND = "dnd"
    WINDOW = "window"
    FROST = "frost"
    SUMMER = "summer"
    FAULT_FALLBACK = "fault_fallback"
    SENSOR_UNAVAILABLE = "sensor_unavailable"
    MIN_CYCLE_HOLD = "min_cycle_hold"
    QUIET_HOURS = "quiet_hours"


class GroupMode(StrEnum):
    """Mode locked on a compressor group."""

    HEAT = "heat"
    COOL = "cool"
    IDLE = "idle"


class RoomMode(StrEnum):
    """HVAC mode of the virtual room thermostat."""

    AUTO = "auto"
    HEAT = "heat"
    OFF = "off"


class BoilerPhase(StrEnum):
    """State of the boiler as the integration sees it."""

    HEATING = "heating"
    IDLE = "idle"


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """Global tunables (see the spec's parameter table)."""

    balance_point: float = 2.0
    balance_hysteresis: float = 0.3
    summer_threshold: float = 21.0
    frost_temp: float = 12.0
    frost_margin: float = 0.5
    split_setpoint_offset: float = 2.0
    boiler_idle_setpoint: float = 12.0
    min_cycle_min: int = 30
    boiler_min_cycle_min: int = 30
    window_open_delay_s: int = 30
    window_close_delay_s: int = 180
    override_duration_min: int = 120
    dnd_default_duration_min: int = 90
    long_absence_h: float = 8.0
    absence_temp: float = 16.0
    fault_check_min: int = 30
    fault_min_rise: float = 0.2
    share_margin: float = 0.1
    fault_retry_min: int = 120
    target_tolerance: float = 0.3
    unavailable_delay_min: int = 5
    sensor_recovery_min: int = 2
    preheat_margin: float = 0.1
    preheat_max_split_h: float = 4.0
    preheat_max_boiler_h: float = 6.0

    def __post_init__(self) -> None:
        # The boiler goes into fault with shorter cycles: never below 30 min.
        if self.boiler_min_cycle_min < 30:
            object.__setattr__(self, "boiler_min_cycle_min", 30)


@dataclass(frozen=True)
class SplitConfig:
    """One indoor heat pump unit, driven through three entities."""

    id: str
    name: str
    group_id: str
    switch_entity: str
    climate_entity: str
    fan_entity: str | None = None
    temp_step: float | None = None


@dataclass(frozen=True)
class GroupConfig:
    """Splits sharing one outdoor unit."""

    id: str
    name: str
    forced_mode: GroupMode | None = None


@dataclass(frozen=True)
class RoomConfig:
    """A controlled room."""

    id: str
    name: str
    temp_sensor: str
    split_ids: tuple[str, ...] = ()
    has_boiler: bool = False
    window_sensors: tuple[str, ...] = ()
    schedule_id: str | None = None
    absence_temp: float | None = None
    override_duration_min: int | None = None
    dnd_default_min: int | None = None
    split_offset: float | None = None
    quiet_start_min: int | None = None
    quiet_end_min: int | None = None


@dataclass(frozen=True)
class ScheduleSlot:
    """Starts at ``start_min`` (minutes after midnight) on ``days`` (0=Mon)."""

    days: frozenset[int]
    start_min: int
    preset: str


@dataclass(frozen=True)
class Schedule:
    """A named list of slots."""

    id: str
    name: str
    slots: tuple[ScheduleSlot, ...]


@dataclass(frozen=True)
class EngineConfig:
    """Everything the user configured."""

    settings: Settings
    rooms: dict[str, RoomConfig]
    groups: dict[str, GroupConfig]
    splits: dict[str, SplitConfig]
    presets: dict[str, float]
    schedules: dict[str, Schedule]
    default_schedule_id: str
    boiler_entity: str | None = None
    boiler_reference_room: str | None = None

    def room_schedule(self, room: RoomConfig) -> Schedule:
        """Schedule of a room, the default one when unset or unknown."""
        if room.schedule_id and room.schedule_id in self.schedules:
            return self.schedules[room.schedule_id]
        return self.schedules[self.default_schedule_id]

    def reference_room(self) -> str | None:
        """Room holding the boiler's thermostat."""
        if self.boiler_entity is None:
            return None
        if self.boiler_reference_room in self.rooms:
            return self.boiler_reference_room
        for room in self.rooms.values():
            if room.has_boiler:
                return room.id
        return None

    def room_absence_temp(self, room: RoomConfig) -> float:
        """Reduced target while away."""
        return room.absence_temp if room.absence_temp is not None else self.settings.absence_temp

    def room_offset(self, room: RoomConfig) -> float:
        """Offset added to the target sent to the room's splits when heating."""
        return room.split_offset if room.split_offset is not None else self.settings.split_setpoint_offset

    def room_override_min(self, room: RoomConfig) -> int:
        """Override duration for a room."""
        if room.override_duration_min is not None:
            return room.override_duration_min
        return self.settings.override_duration_min

    def room_dnd_min(self, room: RoomConfig) -> int:
        """Default DND duration for a room."""
        if room.dnd_default_min is not None:
            return room.dnd_default_min
        return self.settings.dnd_default_duration_min

    def group_splits(self, group_id: str) -> list[SplitConfig]:
        """Splits of a compressor group."""
        return [s for s in self.splits.values() if s.group_id == group_id]

    def split_room(self, split_id: str) -> RoomConfig | None:
        """Room a split belongs to."""
        for room in self.rooms.values():
            if split_id in room.split_ids:
                return room
        return None


# --------------------------------------------------------------------------
# Snapshot of the real world
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitState:
    """Observed state of a split's three entities."""

    available: bool = True
    switch_on: bool = False
    hvac_mode: str | None = None
    target_temp: float | None = None
    fan_preset: str | None = None
    temp_step: float | None = None
    min_temp: float | None = None
    max_temp: float | None = None


@dataclass(frozen=True)
class BoilerState:
    """Observed state of the boiler climate entity."""

    available: bool = True
    hvac_mode: str | None = None
    target_temp: float | None = None


@dataclass(frozen=True)
class Snapshot:
    """Inputs of one evaluation."""

    now: datetime
    tz: tzinfo
    outdoor_sensor: float | None = None
    outdoor_weather: float | None = None
    room_temps: dict[str, float | None] = field(default_factory=dict)
    windows: dict[str, bool | None] = field(default_factory=dict)
    alarm_armed: bool | None = False
    return_time_entity: datetime | None = None
    splits: dict[str, SplitState] = field(default_factory=dict)
    boiler: BoilerState | None = None
    startup_grace: bool = False
    # Hourly outdoor forecast (time, °C), from the weather entity.
    outdoor_forecast: tuple[tuple[datetime, float], ...] = ()


# --------------------------------------------------------------------------
# Persisted state
# --------------------------------------------------------------------------


def _dt(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass
class FaultState:
    """Fault of one source (a room's splits, or the boiler)."""

    active: bool = False
    cause: str | None = None
    since: datetime | None = None
    retry_at: datetime | None = None
    retrying: bool = False
    timer_min: float = 0.0
    baseline_temp: float | None = None
    unavailable_since: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize."""
        return {
            "active": self.active,
            "cause": self.cause,
            "since": _iso(self.since),
            "retry_at": _iso(self.retry_at),
            "retrying": self.retrying,
            "timer_min": self.timer_min,
            "baseline_temp": self.baseline_temp,
            "unavailable_since": _iso(self.unavailable_since),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FaultState:
        """Deserialize."""
        data = data or {}
        return cls(
            active=bool(data.get("active", False)),
            cause=data.get("cause"),
            since=_dt(data.get("since")),
            retry_at=_dt(data.get("retry_at")),
            retrying=bool(data.get("retrying", False)),
            timer_min=float(data.get("timer_min", 0.0)),
            baseline_temp=data.get("baseline_temp"),
            unavailable_since=_dt(data.get("unavailable_since")),
        )


@dataclass
class Episode:
    """A heating episode being measured for learning (never persisted)."""

    source: Source
    start: datetime
    start_temp: float
    target: float
    outdoor_start: float | None
    dead_time_min: float | None = None
    disturbed: bool = False
    outdoor_min: float | None = None
    outdoor_max: float | None = None


@dataclass
class RoomState:
    """Everything persisted for one room."""

    hvac_mode: RoomMode = RoomMode.AUTO
    manual_target: float | None = None
    manual_preset: str | None = None
    manual_slot_key: str | None = None
    dnd_until: datetime | None = None
    dnd_duration_min: int | None = None
    window_open_since: datetime | None = None
    window_closed_since: datetime | None = None
    window_active: bool = False
    sensor_bad_since: datetime | None = None
    sensor_good_since: datetime | None = None
    sensor_safety: bool = False
    demand: bool = False
    frost_active: bool = False
    split_fault: FaultState = field(default_factory=FaultState)
    learning: dict[str, dict[str, dict[str, float]]] = field(default_factory=dict)
    preheat_deviations: list[float] = field(default_factory=list)
    preheat_goal: datetime | None = None
    preheat_started: bool = False
    episode: Episode | None = None
    last_signature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize (the running episode is never saved)."""
        return {
            "hvac_mode": str(self.hvac_mode),
            "manual_target": self.manual_target,
            "manual_preset": self.manual_preset,
            "manual_slot_key": self.manual_slot_key,
            "dnd_until": _iso(self.dnd_until),
            "dnd_duration_min": self.dnd_duration_min,
            "window_open_since": _iso(self.window_open_since),
            "window_closed_since": _iso(self.window_closed_since),
            "window_active": self.window_active,
            "sensor_bad_since": _iso(self.sensor_bad_since),
            "sensor_good_since": _iso(self.sensor_good_since),
            "sensor_safety": self.sensor_safety,
            "demand": self.demand,
            "frost_active": self.frost_active,
            "split_fault": self.split_fault.to_dict(),
            "learning": self.learning,
            "preheat_deviations": self.preheat_deviations,
            "preheat_goal": _iso(self.preheat_goal),
            "preheat_started": self.preheat_started,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RoomState:
        """Deserialize."""
        data = data or {}
        return cls(
            hvac_mode=RoomMode(data.get("hvac_mode", RoomMode.AUTO)),
            manual_target=data.get("manual_target"),
            manual_preset=data.get("manual_preset"),
            manual_slot_key=data.get("manual_slot_key"),
            dnd_until=_dt(data.get("dnd_until")),
            dnd_duration_min=data.get("dnd_duration_min"),
            window_open_since=_dt(data.get("window_open_since")),
            window_closed_since=_dt(data.get("window_closed_since")),
            window_active=bool(data.get("window_active", False)),
            sensor_bad_since=_dt(data.get("sensor_bad_since")),
            sensor_good_since=_dt(data.get("sensor_good_since")),
            sensor_safety=bool(data.get("sensor_safety", False)),
            demand=bool(data.get("demand", False)),
            frost_active=bool(data.get("frost_active", False)),
            split_fault=FaultState.from_dict(data.get("split_fault")),
            learning=data.get("learning", {}),
            preheat_deviations=list(data.get("preheat_deviations", [])),
            preheat_goal=_dt(data.get("preheat_goal")),
            preheat_started=bool(data.get("preheat_started", False)),
        )


@dataclass
class SplitRuntime:
    """Cycle timestamps of a split (measured on its switch)."""

    last_on: datetime | None = None
    last_off: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize."""
        return {"last_on": _iso(self.last_on), "last_off": _iso(self.last_off)}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SplitRuntime:
        """Deserialize."""
        data = data or {}
        return cls(last_on=_dt(data.get("last_on")), last_off=_dt(data.get("last_off")))


@dataclass
class BoilerRuntime:
    """Boiler anti-short-cycle counter, override and fault."""

    phase: BoilerPhase | None = None
    last_change: datetime | None = None
    override_until: datetime | None = None
    fault: FaultState = field(default_factory=FaultState)
    deferred_logged: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize."""
        return {
            "phase": str(self.phase) if self.phase else None,
            "last_change": _iso(self.last_change),
            "override_until": _iso(self.override_until),
            "fault": self.fault.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BoilerRuntime:
        """Deserialize."""
        data = data or {}
        phase = data.get("phase")
        return cls(
            phase=BoilerPhase(phase) if phase else None,
            last_change=_dt(data.get("last_change")),
            override_until=_dt(data.get("override_until")),
            fault=FaultState.from_dict(data.get("fault")),
        )


@dataclass
class AbsenceState:
    """Alarm-driven absence."""

    active: bool = False
    armed_at: datetime | None = None
    return_time: datetime | None = None
    return_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize."""
        return {
            "active": self.active,
            "armed_at": _iso(self.armed_at),
            "return_time": _iso(self.return_time),
            "return_source": self.return_source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AbsenceState:
        """Deserialize."""
        data = data or {}
        return cls(
            active=bool(data.get("active", False)),
            armed_at=_dt(data.get("armed_at")),
            return_time=_dt(data.get("return_time")),
            return_source=data.get("return_source"),
        )


@dataclass
class EngineState:
    """Everything the engine remembers between evaluations."""

    rooms: dict[str, RoomState] = field(default_factory=dict)
    splits: dict[str, SplitRuntime] = field(default_factory=dict)
    split_overrides: dict[str, datetime] = field(default_factory=dict)
    groups: dict[str, str] = field(default_factory=dict)
    boiler: BoilerRuntime = field(default_factory=BoilerRuntime)
    absence: AbsenceState = field(default_factory=AbsenceState)
    strategy: Strategy | None = None
    paused: bool = False
    fan_preset: str = "auto"
    last_eval: datetime | None = None
    last_strategy_logged: str | None = None
    last_presence_logged: str | None = None

    def room(self, room_id: str) -> RoomState:
        """Room state, created on first use."""
        return self.rooms.setdefault(room_id, RoomState())

    def split(self, split_id: str) -> SplitRuntime:
        """Split runtime, created on first use."""
        return self.splits.setdefault(split_id, SplitRuntime())

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible data."""
        return {
            "rooms": {k: v.to_dict() for k, v in self.rooms.items()},
            "splits": {k: v.to_dict() for k, v in self.splits.items()},
            "split_overrides": {k: v.isoformat() for k, v in self.split_overrides.items()},
            "groups": dict(self.groups),
            "boiler": self.boiler.to_dict(),
            "absence": self.absence.to_dict(),
            "strategy": str(self.strategy) if self.strategy else None,
            "paused": self.paused,
            "fan_preset": self.fan_preset,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> EngineState:
        """Deserialize."""
        data = data or {}
        strategy = data.get("strategy")
        return cls(
            rooms={k: RoomState.from_dict(v) for k, v in data.get("rooms", {}).items()},
            splits={k: SplitRuntime.from_dict(v) for k, v in data.get("splits", {}).items()},
            split_overrides={k: v for k, v in ((k, _dt(v)) for k, v in data.get("split_overrides", {}).items()) if v},
            groups=dict(data.get("groups", {})),
            boiler=BoilerRuntime.from_dict(data.get("boiler")),
            absence=AbsenceState.from_dict(data.get("absence")),
            strategy=Strategy(strategy) if strategy else None,
            paused=bool(data.get("paused", False)),
            fan_preset=data.get("fan_preset", "auto"),
        )


# --------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitCommand:
    """Desired state of a split.

    ``on=False`` only turns the switch off; mode, setpoint and fan preset are
    left as they are. ``on=True`` sets mode, setpoint and fan preset (each
    only if different) and then turns the switch on.
    """

    split_id: str
    on: bool
    hvac_mode: str | None = None
    target_temp: float | None = None
    fan_preset: str | None = None
    frost: bool = False


@dataclass(frozen=True)
class BoilerCommand:
    """Boiler setpoint (always mode heat; never off)."""

    target_temp: float
    phase: BoilerPhase
    frost: bool = False


@dataclass(frozen=True)
class LogEvent:
    """One logbook entry."""

    code: str
    room_id: str | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Plain dict, for the HA event bus."""
        return asdict(self)


@dataclass
class RoomResult:
    """What the engine decided for a room (for entities)."""

    room_id: str
    reason: Reason
    source: Source
    target: float | None
    demand: bool
    current_temp: float | None
    hvac_mode: RoomMode
    next_preheat: datetime | None = None
    window_open: bool = False
    split_fault: bool = False
    split_fault_retry: datetime | None = None
    split_fault_cause: str | None = None
    boiler_fault: bool = False
    heat_rate_split: float | None = None
    heat_rate_boiler: float | None = None
    override_until: datetime | None = None
    dnd_until: datetime | None = None
    preset: str | None = None


@dataclass
class GroupResult:
    """Group lock, for entities."""

    group_id: str
    mode: GroupMode
    active_splits: int


@dataclass
class Decision:
    """Result of one evaluation."""

    state: EngineState
    split_commands: list[SplitCommand]
    boiler_command: BoilerCommand | None
    events: list[LogEvent]
    rooms: dict[str, RoomResult]
    groups: dict[str, GroupResult]
    strategy: Strategy | None
    presence: Presence
    outdoor_temp: float | None
    outdoor_origin: str | None
    boiler_demand: bool
    next_wakeup: datetime | None = None
    suppressed: list[str] = field(default_factory=list)
