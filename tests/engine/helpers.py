"""Builders for engine scenarios (simulated clock)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.climate_controller.engine import decide
from custom_components.climate_controller.engine.models import (
    BoilerState,
    Decision,
    EngineConfig,
    EngineState,
    GroupConfig,
    RoomConfig,
    Settings,
    Snapshot,
    SplitCommand,
    SplitConfig,
    SplitState,
)
from custom_components.climate_controller.engine.schedule import parse_schedule

TZ = ZoneInfo("Europe/Paris")
PRESETS = {"comfort": 20.0, "night": 16.0, "eco": 16.0, "frost": 12.0, "bath": 21.0, "bath_base": 19.0, "bedroom": 18.0}
DEFAULT = "all 07:00 comfort, 22:00 night"


def make_config(**settings) -> EngineConfig:
    """Living room (split + boiler, boiler reference), bedroom (split + boiler),
    office (split only), bathroom (boiler only). Two splits share group north."""
    schedules = {
        "default": parse_schedule("default", "Default", DEFAULT, set(PRESETS)),
        "bath": parse_schedule(
            "bath", "Bath", "all 06:00 bath, 08:30 bath_base, 18:00 bath, 20:30 bath_base", set(PRESETS)
        ),
    }
    splits = {
        "s_living": SplitConfig(
            "s_living", "Living split", "north", "switch.s_living", "climate.s_living", "fan.s_living"
        ),
        "s_bed": SplitConfig("s_bed", "Bed split", "north", "switch.s_bed", "climate.s_bed", "fan.s_bed"),
        "s_office": SplitConfig(
            "s_office", "Office split", "south", "switch.s_office", "climate.s_office", "fan.s_office"
        ),
    }
    rooms = {
        "living": RoomConfig("living", "Living", "sensor.t_living", ("s_living",), True, ("binary_sensor.w_living",)),
        "bedroom": RoomConfig("bedroom", "Bedroom", "sensor.t_bed", ("s_bed",), True, ("binary_sensor.w_bed",)),
        "office": RoomConfig("office", "Office", "sensor.t_office", ("s_office",), False),
        "bath": RoomConfig("bath", "Bath", "sensor.t_bath", (), True, (), "bath"),
    }
    return EngineConfig(
        settings=Settings(**settings),
        rooms=rooms,
        groups={"north": GroupConfig("north", "North"), "south": GroupConfig("south", "South")},
        splits=splits,
        presets=dict(PRESETS),
        schedules=schedules,
        default_schedule_id="default",
        boiler_entity="climate.boiler",
        boiler_reference_room="living",
    )


def local(day: int, hour: int, minute: int = 0) -> datetime:
    """A Paris local time on Monday 2026-12-14 + ``day``, as UTC."""
    return datetime(2026, 12, 14 + day, hour, minute, tzinfo=TZ).astimezone(UTC)


class World:
    """Mutable simulated house; applies the engine's commands like real devices."""

    def __init__(self, cfg: EngineConfig | None = None, now: datetime | None = None) -> None:
        self.cfg = cfg or make_config()
        self.now = now or local(0, 12)
        self.state = EngineState()
        self.outdoor: float | None = 8.0
        self.weather: float | None = 7.0
        self.temps: dict[str, float | None] = {"living": 20.0, "bedroom": 20.0, "office": 20.0, "bath": 21.0}
        self.windows: dict[str, bool | None] = {}
        self.alarm = False
        self.return_entity: datetime | None = None
        self.splits = {sid: SplitState(True, False, "heat", 20.0, "auto") for sid in self.cfg.splits}
        self.boiler: BoilerState | None = BoilerState(True, "heat", 12.0)
        self.startup_grace = False
        self.forecast: tuple = ()
        self.last: Decision | None = None
        self.history: list[Decision] = []

    def snapshot(self) -> Snapshot:
        return Snapshot(
            now=self.now,
            tz=TZ,
            outdoor_sensor=self.outdoor,
            outdoor_weather=self.weather,
            room_temps=dict(self.temps),
            windows=dict(self.windows),
            alarm_armed=self.alarm,
            return_time_entity=self.return_entity,
            splits=dict(self.splits),
            boiler=self.boiler,
            startup_grace=self.startup_grace,
            outdoor_forecast=self.forecast,
        )

    def step(self, apply: bool = True) -> Decision:
        decision = decide(self.cfg, self.snapshot(), self.state)
        self.state = decision.state
        self.last = decision
        self.history.append(decision)
        if apply:
            self.apply(decision)
        return decision

    def apply(self, decision: Decision) -> None:
        for cmd in decision.split_commands:
            self.splits[cmd.split_id] = _apply_split(self.splits[cmd.split_id], cmd)
        if decision.boiler_command and self.boiler is not None:
            self.boiler = replace(self.boiler, hvac_mode="heat", target_temp=decision.boiler_command.target_temp)

    def advance(self, minutes: float = 1, steps: int = 1, apply: bool = True) -> Decision:
        decision = self.last
        for _ in range(steps):
            self.now += timedelta(minutes=minutes)
            decision = self.step(apply)
        assert decision is not None
        return decision

    def on(self, split_id: str) -> bool:
        return self.splits[split_id].switch_on

    def events(self, code: str) -> list:
        return [e for d in self.history for e in d.events if e.code == code]


def _apply_split(st: SplitState, cmd: SplitCommand) -> SplitState:
    if not cmd.on:
        return replace(st, switch_on=False)
    return replace(
        st,
        switch_on=True,
        hvac_mode=cmd.hvac_mode or st.hvac_mode,
        target_temp=cmd.target_temp if cmd.target_temp is not None else st.target_temp,
        fan_preset=cmd.fan_preset or st.fan_preset,
    )
