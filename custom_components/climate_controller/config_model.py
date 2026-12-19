"""Turn the config entry (data, options, subentries) into an EngineConfig."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from homeassistant.config_entries import ConfigEntry

from .const import (
    CONF_ABSENCE_TEMP,
    CONF_BOILER,
    CONF_BOILER_REFERENCE_ROOM,
    CONF_CLIMATE,
    CONF_DND_MIN,
    CONF_FAN,
    CONF_FORCED_MODE,
    CONF_GROUP,
    CONF_HAS_BOILER,
    CONF_OVERRIDE_MIN,
    CONF_QUIET_END,
    CONF_QUIET_START,
    CONF_SCHEDULE,
    CONF_SPLIT_OFFSET,
    CONF_SPLITS,
    CONF_SWITCH,
    CONF_TEMP_SENSOR,
    CONF_TEMP_STEP,
    CONF_WINDOWS,
    DEFAULT_PRESETS,
    DEFAULT_SCHEDULE_ID,
    DEFAULT_SCHEDULE_TEXT,
    OPT_ADVANCED,
    OPT_DEFAULT_SCHEDULE,
    OPT_GLOBAL,
    OPT_PRESETS,
    OPT_SCHEDULES,
    SUBENTRY_GROUP,
    SUBENTRY_ROOM,
    SUBENTRY_SPLIT,
    THRESHOLD_KEYS,
)
from .engine.models import (
    EngineConfig,
    GroupConfig,
    GroupMode,
    RoomConfig,
    Schedule,
    Settings,
    SplitConfig,
)
from .engine.schedule import ScheduleError, parse_schedule

_SETTING_FIELDS = {f.name: f.type for f in fields(Settings)}


def global_data(entry: ConfigEntry) -> dict[str, Any]:
    """Entry data with the options flow's global overrides applied."""
    return {**entry.data, **entry.options.get(OPT_GLOBAL, {})}


def presets_of(entry: ConfigEntry) -> dict[str, float]:
    """Configured presets."""
    raw = entry.options.get(OPT_PRESETS) or DEFAULT_PRESETS
    return {str(k): float(v) for k, v in raw.items()}


def schedules_raw(entry: ConfigEntry) -> dict[str, dict[str, str]]:
    """Schedules as stored: id -> {name, text}."""
    raw = entry.options.get(OPT_SCHEDULES)
    if not raw:
        return {DEFAULT_SCHEDULE_ID: {"name": "Default", "text": DEFAULT_SCHEDULE_TEXT}}
    return dict(raw)


def build_settings(data: dict[str, Any], advanced: dict[str, Any]) -> Settings:
    """Settings from thresholds and advanced options."""
    values: dict[str, Any] = {}
    for key in (*THRESHOLD_KEYS, *advanced.keys()):
        if key not in _SETTING_FIELDS:
            continue
        value = advanced.get(key, data.get(key))
        if value is None:
            continue
        values[key] = int(value) if _SETTING_FIELDS[key] in (int, "int") else float(value)
    return Settings(**values)


def build_engine_config(entry: ConfigEntry) -> EngineConfig:
    """Build the engine configuration."""
    data = global_data(entry)
    presets = presets_of(entry)
    schedules: dict[str, Schedule] = {}
    for sched_id, item in schedules_raw(entry).items():
        try:
            schedules[sched_id] = parse_schedule(sched_id, item.get("name", sched_id), item["text"], set(presets))
        except (ScheduleError, KeyError):
            continue
    default_id = entry.options.get(OPT_DEFAULT_SCHEDULE, DEFAULT_SCHEDULE_ID)
    if default_id not in schedules:
        if not schedules:
            fallback_presets = (
                presets
                if "comfort" in presets and "night" in presets
                else {
                    **presets,
                    **DEFAULT_PRESETS,
                }
            )
            presets = fallback_presets
            schedules[DEFAULT_SCHEDULE_ID] = parse_schedule(
                DEFAULT_SCHEDULE_ID, "Default", DEFAULT_SCHEDULE_TEXT, set(presets)
            )
        default_id = next(iter(schedules))

    groups: dict[str, GroupConfig] = {}
    splits: dict[str, SplitConfig] = {}
    rooms: dict[str, RoomConfig] = {}
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_GROUP:
            forced = sub.data.get(CONF_FORCED_MODE)
            groups[sub.subentry_id] = GroupConfig(
                id=sub.subentry_id,
                name=sub.title,
                forced_mode=GroupMode(forced) if forced in ("heat", "cool") else None,
            )
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_SPLIT:
            splits[sub.subentry_id] = SplitConfig(
                id=sub.subentry_id,
                name=sub.title,
                group_id=sub.data.get(CONF_GROUP) or f"solo_{sub.subentry_id}",
                switch_entity=sub.data[CONF_SWITCH],
                climate_entity=sub.data[CONF_CLIMATE],
                fan_entity=sub.data.get(CONF_FAN),
                temp_step=_opt_float(sub.data.get(CONF_TEMP_STEP)),
            )
    # Splits pointing to a deleted group get their own implicit group.
    for split in list(splits.values()):
        if split.group_id not in groups:
            groups[split.group_id] = GroupConfig(id=split.group_id, name=split.name)
    boiler = data.get(CONF_BOILER) or None
    for sub in entry.subentries.values():
        if sub.subentry_type != SUBENTRY_ROOM:
            continue
        d = sub.data
        rooms[sub.subentry_id] = RoomConfig(
            id=sub.subentry_id,
            name=sub.title,
            temp_sensor=d[CONF_TEMP_SENSOR],
            split_ids=tuple(s for s in d.get(CONF_SPLITS, []) if s in splits),
            has_boiler=bool(d.get(CONF_HAS_BOILER)) and boiler is not None,
            window_sensors=tuple(d.get(CONF_WINDOWS, [])),
            schedule_id=d.get(CONF_SCHEDULE) or None,
            absence_temp=_opt_float(d.get(CONF_ABSENCE_TEMP)),
            override_duration_min=_opt_int(d.get(CONF_OVERRIDE_MIN)),
            dnd_default_min=_opt_int(d.get(CONF_DND_MIN)),
            split_offset=_opt_float(d.get(CONF_SPLIT_OFFSET)),
            quiet_start_min=_minutes(d.get(CONF_QUIET_START)),
            quiet_end_min=_minutes(d.get(CONF_QUIET_END)),
        )
    return EngineConfig(
        settings=build_settings(data, entry.options.get(OPT_ADVANCED, {})),
        rooms=rooms,
        groups=groups,
        splits=splits,
        presets=presets,
        schedules=schedules,
        default_schedule_id=default_id,
        boiler_entity=boiler,
        boiler_reference_room=entry.options.get(CONF_BOILER_REFERENCE_ROOM),
    )


def _opt_float(value: Any) -> float | None:
    return None if value in (None, "") else float(value)


def _minutes(value: Any) -> int | None:
    """'HH:MM[:SS]' -> minutes after midnight."""
    if not value:
        return None
    try:
        parts = str(value).split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except (ValueError, IndexError):
        return None


def _opt_int(value: Any) -> int | None:
    return None if value in (None, "") else int(value)
