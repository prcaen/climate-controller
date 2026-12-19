"""Config flow, subentry flows (rooms, splits, compressor groups) and options."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .config_model import global_data, presets_of, schedules_raw
from .const import (
    ADVANCED_KEYS,
    CONF_ABSENCE_TEMP,
    CONF_ALARM,
    CONF_ALARM_STATES,
    CONF_AREA,
    CONF_BOILER,
    CONF_BOILER_REFERENCE_ROOM,
    CONF_CLIMATE,
    CONF_DND_MIN,
    CONF_FAN,
    CONF_FORCED_MODE,
    CONF_GROUP,
    CONF_HAS_BOILER,
    CONF_OUTDOOR_SENSOR,
    CONF_OVERRIDE_MIN,
    CONF_QUIET_END,
    CONF_QUIET_START,
    CONF_RETURN_ENTITY,
    CONF_SCHEDULE,
    CONF_SPLIT_OFFSET,
    CONF_SPLITS,
    CONF_SWITCH,
    CONF_TEMP_SENSOR,
    CONF_TEMP_STEP,
    CONF_WEATHER,
    CONF_WINDOWS,
    DEFAULT_ALARM_STATES,
    DOMAIN,
    OPT_ADVANCED,
    OPT_DEFAULT_SCHEDULE,
    OPT_GLOBAL,
    OPT_PRESETS,
    OPT_SCHEDULES,
    SUBENTRY_GROUP,
    SUBENTRY_ROOM,
    SUBENTRY_SPLIT,
)
from .engine.models import Settings
from .engine.schedule import ScheduleError, format_schedule, parse_schedule

ALARM_STATE_OPTIONS = ["armed_away", "armed_vacation", "armed_custom_bypass", "armed_home", "armed_night"]
_NEW = "__new__"
_DEFAULTS = Settings()


def _entity(domain: str | list[str], multiple: bool = False) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain, multiple=multiple))


def _temp_sensor() -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class="temperature"))


def _number(min_v: float, max_v: float, step: float, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(min=min_v, max=max_v, step=step, mode=selector.NumberSelectorMode.BOX)
    if unit is not None:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _validate_entities(hass: Any, values: dict[str, Any], keys: dict[str, str]) -> dict[str, str]:
    """Check that the chosen entities exist and have the right domain."""
    errors: dict[str, str] = {}
    for key, domain in keys.items():
        raw = values.get(key)
        if not raw:
            continue
        for entity_id in raw if isinstance(raw, list) else [raw]:
            if not entity_id.startswith(f"{domain}."):
                errors[key] = "wrong_domain"
            elif hass.states.get(entity_id) is None:
                errors[key] = "entity_not_found"
    return errors


def _global_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_OUTDOOR_SENSOR, default=defaults.get(CONF_OUTDOOR_SENSOR, vol.UNDEFINED)): _temp_sensor(),
            vol.Optional(CONF_WEATHER, description={"suggested_value": defaults.get(CONF_WEATHER)}): _entity("weather"),
            vol.Optional(CONF_BOILER, description={"suggested_value": defaults.get(CONF_BOILER)}): _entity("climate"),
        }
    )


def _absence_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_ALARM, description={"suggested_value": defaults.get(CONF_ALARM)}): _entity(
                "alarm_control_panel"
            ),
            vol.Required(CONF_ALARM_STATES, default=defaults.get(CONF_ALARM_STATES, DEFAULT_ALARM_STATES)): (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=ALARM_STATE_OPTIONS, multiple=True, translation_key="alarm_states"
                    )
                )
            ),
            vol.Optional(CONF_RETURN_ENTITY, description={"suggested_value": defaults.get(CONF_RETURN_ENTITY)}): (
                _entity(["datetime", "input_datetime"])
            ),
        }
    )


def _threshold_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("balance_point", default=defaults.get("balance_point", _DEFAULTS.balance_point)): _number(
                -15, 15, 0.5, "°C"
            ),
            vol.Required(
                "summer_threshold", default=defaults.get("summer_threshold", _DEFAULTS.summer_threshold)
            ): _number(15, 30, 0.5, "°C"),
            vol.Required("frost_temp", default=defaults.get("frost_temp", _DEFAULTS.frost_temp)): _number(
                5, 15, 0.5, "°C"
            ),
        }
    )


class ClimateControllerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial setup: global entities, absence, thresholds."""

    VERSION = 1

    def __init__(self) -> None:
        """Init."""
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Options flow."""
        return ClimateControllerOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms, splits and compressor groups are subentries."""
        return {
            SUBENTRY_GROUP: GroupSubentryFlow,
            SUBENTRY_SPLIT: SplitSubentryFlow,
            SUBENTRY_ROOM: RoomSubentryFlow,
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Global entities."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_entities(
                self.hass, user_input, {CONF_OUTDOOR_SENSOR: "sensor", CONF_WEATHER: "weather", CONF_BOILER: "climate"}
            )
            if not errors:
                self._data.update(user_input)
                return await self.async_step_absence()
        return self.async_show_form(step_id="user", data_schema=_global_schema(user_input or {}), errors=errors)

    async def async_step_absence(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Alarm and return time."""
        errors: dict[str, str] = {}
        if user_input is not None:
            domain = (user_input.get(CONF_RETURN_ENTITY) or "datetime.").split(".")[0]
            errors = _validate_entities(
                self.hass, user_input, {CONF_ALARM: "alarm_control_panel", CONF_RETURN_ENTITY: domain}
            )
            if not errors:
                self._data.update(user_input)
                return await self.async_step_thresholds()
        return self.async_show_form(step_id="absence", data_schema=_absence_schema(user_input or {}), errors=errors)

    async def async_step_thresholds(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Balance point, summer threshold, frost protection."""
        if user_input is not None:
            self._data.update(user_input)
            return self.async_create_entry(title="Climate Controller", data=self._data)
        return self.async_show_form(step_id="thresholds", data_schema=_threshold_schema({}))


# --------------------------------------------------------------------------
# Subentries
# --------------------------------------------------------------------------


def _subentry_options(entry: ConfigEntry, subentry_type: str) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=sub.subentry_id, label=sub.title)
        for sub in entry.subentries.values()
        if sub.subentry_type == subentry_type
    ]


class _BaseSubentryFlow(ConfigSubentryFlow):
    """Shared create / reconfigure plumbing."""

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        raise NotImplementedError

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        return {}

    def _data_of(self, user_input: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in user_input.items() if k != "name"}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Create."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._validate(user_input)
            if not errors:
                return self.async_create_entry(title=user_input["name"], data=self._data_of(user_input))
        return self.async_show_form(step_id="user", data_schema=self._schema(user_input or {}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Edit."""
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._validate(user_input)
            if not errors:
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=user_input["name"], data=self._data_of(user_input)
                )
        defaults = user_input or {"name": subentry.title, **subentry.data}
        return self.async_show_form(step_id="reconfigure", data_schema=self._schema(defaults), errors=errors)


class GroupSubentryFlow(_BaseSubentryFlow):
    """A compressor group (outdoor unit)."""

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required("name", default=defaults.get("name", vol.UNDEFINED)): str,
                vol.Required(CONF_FORCED_MODE, default=defaults.get(CONF_FORCED_MODE, "auto")): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=["auto", "heat", "cool"], translation_key="forced_mode")
                ),
            }
        )


class SplitSubentryFlow(_BaseSubentryFlow):
    """An indoor unit: switch (on/off), climate (mode, setpoint), fan (preset)."""

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        groups = _subentry_options(self._get_entry(), SUBENTRY_GROUP)
        schema: dict[Any, Any] = {
            vol.Required("name", default=defaults.get("name", vol.UNDEFINED)): str,
        }
        if groups:
            schema[vol.Required(CONF_GROUP, default=defaults.get(CONF_GROUP, groups[0]["value"]))] = (
                selector.SelectSelector(selector.SelectSelectorConfig(options=groups))
            )
        schema[vol.Required(CONF_SWITCH, default=defaults.get(CONF_SWITCH, vol.UNDEFINED))] = _entity(
            ["switch", "input_boolean"]
        )
        schema[vol.Required(CONF_CLIMATE, default=defaults.get(CONF_CLIMATE, vol.UNDEFINED))] = _entity("climate")
        schema[vol.Optional(CONF_FAN, description={"suggested_value": defaults.get(CONF_FAN)})] = _entity("fan")
        schema[vol.Optional(CONF_TEMP_STEP, description={"suggested_value": defaults.get(CONF_TEMP_STEP)})] = (
            selector.SelectSelector(selector.SelectSelectorConfig(options=["0.1", "0.5", "1"]))
        )
        return vol.Schema(schema)

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        if not _subentry_options(self._get_entry(), SUBENTRY_GROUP):
            return {"base": "no_group"}
        switch_domain = user_input.get(CONF_SWITCH, "switch.").split(".")[0]
        errors = _validate_entities(
            self.hass, user_input, {CONF_SWITCH: switch_domain, CONF_CLIMATE: "climate", CONF_FAN: "fan"}
        )
        current = self._reconfigure_id()
        for sub in self._get_entry().subentries.values():
            if sub.subentry_type != SUBENTRY_SPLIT or sub.subentry_id == current:
                continue
            if sub.data.get(CONF_CLIMATE) == user_input.get(CONF_CLIMATE):
                errors[CONF_CLIMATE] = "split_already_used"
        return errors

    def _reconfigure_id(self) -> str | None:
        return self._reconfigure_subentry_id if self.source == "reconfigure" else None


class RoomSubentryFlow(_BaseSubentryFlow):
    """A room."""

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        entry = self._get_entry()
        splits = _subentry_options(entry, SUBENTRY_SPLIT)
        schedules = [
            selector.SelectOptionDict(value=sid, label=item.get("name", sid))
            for sid, item in schedules_raw(entry).items()
        ]
        schema: dict[Any, Any] = {
            vol.Required("name", default=defaults.get("name", vol.UNDEFINED)): str,
            vol.Optional(CONF_AREA, description={"suggested_value": defaults.get(CONF_AREA)}): selector.AreaSelector(),
            vol.Required(CONF_TEMP_SENSOR, default=defaults.get(CONF_TEMP_SENSOR, vol.UNDEFINED)): _temp_sensor(),
        }
        if splits:
            schema[vol.Optional(CONF_SPLITS, default=defaults.get(CONF_SPLITS, []))] = selector.SelectSelector(
                selector.SelectSelectorConfig(options=splits, multiple=True)
            )
        schema[vol.Required(CONF_HAS_BOILER, default=defaults.get(CONF_HAS_BOILER, False))] = bool
        schema[vol.Optional(CONF_WINDOWS, default=defaults.get(CONF_WINDOWS, []))] = _entity(
            "binary_sensor", multiple=True
        )
        schema[vol.Optional(CONF_SCHEDULE, description={"suggested_value": defaults.get(CONF_SCHEDULE)})] = (
            selector.SelectSelector(selector.SelectSelectorConfig(options=schedules))
        )
        schema[vol.Optional(CONF_QUIET_START, description={"suggested_value": defaults.get(CONF_QUIET_START)})] = (
            selector.TimeSelector()
        )
        schema[vol.Optional(CONF_QUIET_END, description={"suggested_value": defaults.get(CONF_QUIET_END)})] = (
            selector.TimeSelector()
        )
        schema[vol.Optional(CONF_ABSENCE_TEMP, description={"suggested_value": defaults.get(CONF_ABSENCE_TEMP)})] = (
            _number(5, 25, 0.5, "°C")
        )
        schema[vol.Optional(CONF_SPLIT_OFFSET, description={"suggested_value": defaults.get(CONF_SPLIT_OFFSET)})] = (
            _number(0, 5, 0.5, "°C")
        )
        schema[vol.Optional(CONF_OVERRIDE_MIN, description={"suggested_value": defaults.get(CONF_OVERRIDE_MIN)})] = (
            _number(5, 1440, 5, "min")
        )
        schema[vol.Optional(CONF_DND_MIN, description={"suggested_value": defaults.get(CONF_DND_MIN)})] = _number(
            5, 1440, 5, "min"
        )
        return vol.Schema(schema)

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        errors = _validate_entities(self.hass, user_input, {CONF_TEMP_SENSOR: "sensor", CONF_WINDOWS: "binary_sensor"})
        has_boiler = user_input.get(CONF_HAS_BOILER) and global_data(self._get_entry()).get(CONF_BOILER)
        if not user_input.get(CONF_SPLITS) and not has_boiler:
            errors["base"] = "no_source"
        if bool(user_input.get(CONF_QUIET_START)) != bool(user_input.get(CONF_QUIET_END)):
            errors[CONF_QUIET_END] = "quiet_incomplete"
        current = self._reconfigure_subentry_id if self.source == "reconfigure" else None
        for sub in self._get_entry().subentries.values():
            if sub.subentry_type != SUBENTRY_ROOM or sub.subentry_id == current:
                continue
            if set(sub.data.get(CONF_SPLITS, [])) & set(user_input.get(CONF_SPLITS, [])):
                errors[CONF_SPLITS] = "split_in_other_room"
        return errors


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

_PRESET_LINE = re.compile(r"^\s*([a-z0-9_]+)\s*[:=]\s*(-?\d+(?:[.,]\d+)?)\s*$")


def parse_presets(text: str) -> dict[str, float]:
    """``name: temp`` per line."""
    presets: dict[str, float] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = _PRESET_LINE.match(line.lower())
        if not match:
            raise ValueError(line)
        presets[match.group(1)] = float(match.group(2).replace(",", "."))
    if not presets:
        raise ValueError("empty")
    return presets


class ClimateControllerOptionsFlow(OptionsFlow):
    """Global settings, presets, schedules, advanced parameters."""

    def __init__(self) -> None:
        """Init."""
        self._schedule_id: str | None = None

    def _save(self, **changes: Any) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Menu."""
        return self.async_show_menu(step_id="init", menu_options=["global", "presets", "schedules", "advanced"])

    async def async_step_global(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Entities, thresholds and the boiler's reference room."""
        entry = self.config_entry
        current = global_data(entry)
        errors: dict[str, str] = {}
        rooms = _subentry_options(entry, SUBENTRY_ROOM)
        if user_input is not None:
            ref = user_input.pop(CONF_BOILER_REFERENCE_ROOM, None)
            errors = _validate_entities(
                self.hass,
                user_input,
                {
                    CONF_OUTDOOR_SENSOR: "sensor",
                    CONF_WEATHER: "weather",
                    CONF_BOILER: "climate",
                    CONF_ALARM: "alarm_control_panel",
                },
            )
            if not errors:
                return self._save(**{OPT_GLOBAL: user_input, CONF_BOILER_REFERENCE_ROOM: ref})
        schema = (
            _global_schema(current).extend(_absence_schema(current).schema).extend(_threshold_schema(current).schema)
        )
        if rooms:
            schema = schema.extend(
                {
                    vol.Optional(
                        CONF_BOILER_REFERENCE_ROOM,
                        description={"suggested_value": entry.options.get(CONF_BOILER_REFERENCE_ROOM)},
                    ): selector.SelectSelector(selector.SelectSelectorConfig(options=rooms))
                }
            )
        return self.async_show_form(step_id="global", data_schema=schema, errors=errors)

    async def async_step_presets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Presets as ``name: temperature`` lines."""
        errors: dict[str, str] = {}
        presets = presets_of(self.config_entry)
        if user_input is not None:
            try:
                new = parse_presets(user_input["presets"])
            except ValueError:
                errors["presets"] = "invalid_presets"
            else:
                for item in schedules_raw(self.config_entry).values():
                    try:
                        parse_schedule("check", "check", item["text"], set(new))
                    except ScheduleError:
                        errors["presets"] = "preset_in_use"
                if not errors:
                    return self._save(**{OPT_PRESETS: new})
        text = "\n".join(f"{name}: {temp:g}" for name, temp in presets.items())
        schema = vol.Schema(
            {vol.Required("presets", default=text): selector.TextSelector(selector.TextSelectorConfig(multiline=True))}
        )
        return self.async_show_form(step_id="presets", data_schema=schema, errors=errors)

    async def async_step_schedules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the schedule to edit, and the default one."""
        schedules = schedules_raw(self.config_entry)
        if user_input is not None:
            self._schedule_id = user_input["schedule"]
            default = user_input.get(OPT_DEFAULT_SCHEDULE)
            if default and default != self.config_entry.options.get(OPT_DEFAULT_SCHEDULE):
                self.hass.config_entries.async_update_entry(
                    self.config_entry, options={**self.config_entry.options, OPT_DEFAULT_SCHEDULE: default}
                )
            return await self.async_step_schedule_edit()
        options = [selector.SelectOptionDict(value=sid, label=item.get("name", sid)) for sid, item in schedules.items()]
        schema = vol.Schema(
            {
                vol.Required("schedule"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[*options, selector.SelectOptionDict(value=_NEW, label="+")],
                    )
                ),
                vol.Required(
                    OPT_DEFAULT_SCHEDULE,
                    default=self.config_entry.options.get(OPT_DEFAULT_SCHEDULE, next(iter(schedules))),
                ): selector.SelectSelector(selector.SelectSelectorConfig(options=options)),
            }
        )
        return self.async_show_form(step_id="schedules", data_schema=schema)

    async def async_step_schedule_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit (or delete) one schedule."""
        schedules = schedules_raw(self.config_entry)
        presets = presets_of(self.config_entry)
        sched_id = self._schedule_id or _NEW
        item = schedules.get(sched_id, {"name": "", "text": ""})
        errors: dict[str, str] = {}
        placeholders = {"presets": ", ".join(presets)}
        if user_input is not None:
            if user_input.get("delete") and sched_id in schedules:
                if len(schedules) == 1:
                    errors["base"] = "last_schedule"
                else:
                    schedules = {k: v for k, v in schedules.items() if k != sched_id}
                    default = self.config_entry.options.get(OPT_DEFAULT_SCHEDULE)
                    changes: dict[str, Any] = {OPT_SCHEDULES: schedules}
                    if default == sched_id:
                        changes[OPT_DEFAULT_SCHEDULE] = next(iter(schedules))
                    return self._save(**changes)
            else:
                try:
                    parsed = parse_schedule(sched_id, user_input["name"], user_input["text"], set(presets))
                except ScheduleError as err:
                    errors["text"] = "invalid_schedule"
                    placeholders["error"] = str(err)
                else:
                    if sched_id == _NEW:
                        sched_id = _slug(user_input["name"], schedules)
                    schedules = {**schedules, sched_id: {"name": user_input["name"], "text": format_schedule(parsed)}}
                    return self._save(**{OPT_SCHEDULES: schedules})
        placeholders.setdefault("error", "")
        schema = vol.Schema(
            {
                vol.Required("name", default=item.get("name", "")): str,
                vol.Required("text", default=item.get("text", "")): selector.TextSelector(
                    selector.TextSelectorConfig(multiline=True)
                ),
                vol.Optional("delete", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="schedule_edit", data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    async def async_step_advanced(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Every tunable parameter."""
        current = {
            **{k: getattr(_DEFAULTS, k) for k in ADVANCED_KEYS},
            **self.config_entry.options.get(OPT_ADVANCED, {}),
        }
        if user_input is not None:
            return self._save(**{OPT_ADVANCED: user_input})
        limits: dict[str, tuple[float, float, float, str | None]] = {
            "balance_hysteresis": (0, 2, 0.1, "°C"),
            "split_setpoint_offset": (0, 5, 0.5, "°C"),
            "boiler_idle_setpoint": (5, 16, 0.5, "°C"),
            "min_cycle_min": (0, 120, 1, "min"),
            "boiler_min_cycle_min": (30, 180, 1, "min"),
            "window_open_delay_s": (0, 600, 5, "s"),
            "window_close_delay_s": (0, 1800, 5, "s"),
            "override_duration_min": (5, 1440, 5, "min"),
            "dnd_default_duration_min": (5, 1440, 5, "min"),
            "long_absence_h": (1, 72, 0.5, "h"),
            "absence_temp": (5, 25, 0.5, "°C"),
            "fault_check_min": (10, 240, 5, "min"),
            "fault_min_rise": (0.1, 2, 0.1, "°C"),
            "share_margin": (0, 1, 0.1, "°C"),
            "fault_retry_min": (10, 1440, 5, "min"),
            "target_tolerance": (0, 2, 0.1, "°C"),
            "preheat_margin": (0, 1, 0.05, None),
            "preheat_max_split_h": (0.5, 12, 0.5, "h"),
            "preheat_max_boiler_h": (0.5, 12, 0.5, "h"),
        }
        schema = vol.Schema({vol.Required(key, default=current[key]): _number(*limits[key]) for key in ADVANCED_KEYS})
        return self.async_show_form(step_id="advanced", data_schema=schema)


def _slug(name: str, existing: dict[str, Any]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "schedule"
    slug, i = base, 2
    while slug in existing:
        slug, i = f"{base}_{i}", i + 1
    return slug
