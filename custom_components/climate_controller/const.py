"""Constants for Climate Controller."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "climate_controller"
EVENT_DECISION: Final = f"{DOMAIN}_decision"

PLATFORMS: Final = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

STORAGE_VERSION: Final = 1
SAVE_DELAY_S: Final = 30
TICK_S: Final = 60
FORECAST_REFRESH_MIN: Final = 30
DEBOUNCE_S: Final = 2
STARTUP_GRACE_MIN: Final = 2
DECISION_BUFFER: Final = 200

SUBENTRY_ROOM: Final = "room"
SUBENTRY_SPLIT: Final = "split"
SUBENTRY_GROUP: Final = "group"

# Entry data (config flow)
CONF_OUTDOOR_SENSOR: Final = "outdoor_sensor"
CONF_WEATHER: Final = "weather_entity"
CONF_BOILER: Final = "boiler_entity"
CONF_ALARM: Final = "alarm_entity"
CONF_ALARM_STATES: Final = "alarm_away_states"
CONF_RETURN_ENTITY: Final = "return_time_entity"

# Options
OPT_GLOBAL: Final = "global"
OPT_PRESETS: Final = "presets"
OPT_SCHEDULES: Final = "schedules"
OPT_DEFAULT_SCHEDULE: Final = "default_schedule"
OPT_ADVANCED: Final = "advanced"
CONF_BOILER_REFERENCE_ROOM: Final = "boiler_reference_room"

# Group subentry
CONF_FORCED_MODE: Final = "forced_mode"

# Split subentry
CONF_GROUP: Final = "group"
CONF_SWITCH: Final = "switch_entity"
CONF_CLIMATE: Final = "climate_entity"
CONF_FAN: Final = "fan_entity"
CONF_TEMP_STEP: Final = "temp_step"

# Room subentry
CONF_AREA: Final = "area"
CONF_TEMP_SENSOR: Final = "temperature_sensor"
CONF_SPLITS: Final = "splits"
CONF_HAS_BOILER: Final = "has_boiler"
CONF_WINDOWS: Final = "window_sensors"
CONF_SCHEDULE: Final = "schedule"
CONF_ABSENCE_TEMP: Final = "absence_temp"
CONF_OVERRIDE_MIN: Final = "override_duration_min"
CONF_DND_MIN: Final = "dnd_default_duration_min"
CONF_SPLIT_OFFSET: Final = "split_setpoint_offset"
CONF_QUIET_START: Final = "quiet_start"
CONF_QUIET_END: Final = "quiet_end"

DEFAULT_ALARM_STATES: Final = ["armed_away"]
DEFAULT_SCHEDULE_ID: Final = "default"
DEFAULT_SCHEDULE_TEXT: Final = "all 07:00 comfort, 22:00 night"
DEFAULT_PRESETS: Final = {"comfort": 20.0, "night": 16.0, "eco": 16.0, "frost": 12.0}

# Settings exposed in the config flow (thresholds) and the advanced options.
THRESHOLD_KEYS: Final = ("balance_point", "summer_threshold", "frost_temp")
ADVANCED_KEYS: Final = (
    "balance_hysteresis",
    "split_setpoint_offset",
    "boiler_idle_setpoint",
    "min_cycle_min",
    "boiler_min_cycle_min",
    "window_open_delay_s",
    "window_close_delay_s",
    "override_duration_min",
    "dnd_default_duration_min",
    "long_absence_h",
    "absence_temp",
    "fault_check_min",
    "fault_min_rise",
    "share_margin",
    "fault_retry_min",
    "target_tolerance",
    "preheat_margin",
    "preheat_max_split_h",
    "preheat_max_boiler_h",
)

SERVICE_SET_RETURN_TIME: Final = "set_return_time"
SERVICE_SET_DND: Final = "set_dnd"
SERVICE_CLEAR_DND: Final = "clear_dnd"
SERVICE_CLEAR_OVERRIDE: Final = "clear_override"
SERVICE_RESET_LEARNING: Final = "reset_learning"
