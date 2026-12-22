"""Integration tests: setup, commands with our Context, override detection, restore."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.climate_controller.const import DOMAIN, EVENT_DECISION

ENTRY_DATA = {
    "outdoor_sensor": "sensor.outdoor",
    "weather_entity": "weather.home",
    "boiler_entity": "climate.boiler",  # legacy key from 0.1: ignored
    "alarm_entity": "alarm_control_panel.home",  # legacy key from 0.2: ignored
    "alarm_away_states": ["armed_away"],
    "balance_point": 2.0,
    "summer_threshold": 21.0,
    "frost_temp": 12.0,
}


def _subentries() -> list[ConfigSubentryData]:
    return [
        ConfigSubentryData(
            subentry_id="g1", subentry_type="group", title="North", data={"forced_mode": "auto"}, unique_id=None
        ),
        ConfigSubentryData(
            subentry_id="sp1",
            subentry_type="split",
            title="Living split",
            data={
                "group": "g1",
                "switch_entity": "switch.living_split",
                "climate_entity": "climate.living_split",
                "fan_entity": "fan.living_split",
            },
            unique_id=None,
        ),
        ConfigSubentryData(
            subentry_id="r1",
            subentry_type="room",
            title="Living",
            data={
                "temperature_sensor": "sensor.living_temp",
                "splits": ["sp1"],
                "has_boiler": True,
                "window_sensors": ["binary_sensor.living_window"],
            },
            unique_id=None,
        ),
    ]


class FakeDevices:
    """Fake split/boiler services that update states with the caller's context."""

    FAKE = {"switch.living_split", "climate.living_split", "fan.living_split", "climate.boiler"}

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def install(self) -> None:
        """Register after the integration's platforms (which own climate/switch services)."""
        for domain, service in (
            ("switch", "turn_on"),
            ("switch", "turn_off"),
            ("climate", "set_hvac_mode"),
            ("climate", "set_temperature"),
            ("fan", "set_preset_mode"),
        ):
            original = self.hass.services._services.get(domain, {}).get(service)
            self.hass.services.async_register(domain, service, self._handler(domain, service, original))

    def _handler(self, domain: str, service: str, original: Any):
        async def _call(call: ServiceCall) -> None:
            data = dict(call.data)
            entity_ids = data.pop(ATTR_ENTITY_ID)
            entity_ids = [entity_ids] if isinstance(entity_ids, str) else entity_ids
            others = [e for e in entity_ids if e not in self.FAKE]
            if others and original is not None:
                result = original.job.target(
                    ServiceCall(self.hass, domain, service, {**data, ATTR_ENTITY_ID: others}, call.context)
                )
                if hasattr(result, "__await__"):
                    await result
            for entity_id in [e for e in entity_ids if e in self.FAKE]:
                self.calls.append((domain, service, {"entity_id": entity_id, **data}))
                st = self.hass.states.get(entity_id)
                attrs = dict(st.attributes) if st else {}
                state = st.state if st else "off"
                if service == "turn_on":
                    state = "on"
                elif service == "turn_off":
                    state = "off"
                elif service == "set_hvac_mode":
                    state = data["hvac_mode"]
                elif service == "set_temperature":
                    attrs["temperature"] = data["temperature"]
                    state = data.get("hvac_mode", state)
                elif service == "set_preset_mode":
                    attrs["preset_mode"] = data["preset_mode"]
                self.hass.states.async_set(entity_id, state, attrs, context=call.context)

        return _call


@pytest.fixture
async def devices(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> FakeDevices:
    await hass.config.async_set_time_zone("Europe/Paris")
    freezer.move_to("2026-12-14 12:00:00+01:00")
    hass.states.async_set("sensor.outdoor", "8.0")
    hass.states.async_set("weather.home", "sunny", {"temperature": 7.0})
    hass.states.async_set("alarm_control_panel.home", "disarmed")
    hass.states.async_set("sensor.living_temp", "18.0")
    hass.states.async_set("binary_sensor.living_window", "off")
    hass.states.async_set("switch.living_split", "off")
    hass.states.async_set("climate.living_split", "heat", {"temperature": 20.0})
    hass.states.async_set("fan.living_split", "on", {"preset_mode": "low", "preset_modes": ["auto", "low", "high"]})
    hass.states.async_set("climate.boiler", "heat", {"temperature": 12.0})
    return FakeDevices(hass)


async def _setup(hass: HomeAssistant, devices: FakeDevices) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, subentries_data=_subentries(), title="Climate Controller")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    devices.install()
    return entry


async def _past_grace(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(minutes=3))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_setup_creates_entities_and_starts_split(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, devices)
    registry = er.async_get(hass)
    climate_id = registry.async_get_entity_id("climate", DOMAIN, f"{entry.entry_id}_r1_climate")
    assert climate_id is not None
    # Start-up grace: nothing sent yet.
    assert not devices.calls
    await _past_grace(hass, freezer)
    assert ("switch", "turn_on", {"entity_id": "switch.living_split"}) in devices.calls
    assert ("climate", "set_temperature", {"entity_id": "climate.living_split", "temperature": 22.0}) in devices.calls
    assert ("fan", "set_preset_mode", {"entity_id": "fan.living_split", "preset_mode": "auto"}) in devices.calls
    # Never the climate entity to switch off, never any call to the boiler.
    assert not any(c[1] == "set_hvac_mode" and c[2].get("hvac_mode") == "off" for c in devices.calls)
    assert not any(c[2].get("entity_id") == "climate.boiler" for c in devices.calls)
    state = hass.states.get(climate_id)
    assert state.state == "auto"
    assert state.attributes["active_source"] == "split"
    assert state.attributes["temperature"] == 20.0
    strategy = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith("heat_strategy")]
    assert strategy and strategy[0].state == "heat_pump"


async def test_manual_change_is_an_override(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    events = []
    hass.bus.async_listen(EVENT_DECISION, events.append)
    freezer.tick(timedelta(seconds=61))  # past the settle window of our own command
    hass.states.async_set("climate.living_split", "heat", {"temperature": 25.0}, context=Context())
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert "sp1" in coordinator.state.split_overrides
    assert any(e.data["code"] == "override" for e in events)
    # Our own commands are never overrides.
    hass.states.async_set("sensor.living_temp", "21.0")
    await _past_grace(hass, freezer)
    assert len(coordinator.state.split_overrides) == 1


async def test_own_echo_without_context_is_not_override(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    # A polled device re-reports what we sent, with a fresh context.
    hass.states.async_set("climate.living_split", "heat", {"temperature": 22.0}, context=Context())
    hass.states.async_set("switch.living_split", "on", context=Context())
    await hass.async_block_till_done()
    assert not entry.runtime_data.state.split_overrides


async def test_pause_switch_and_restore(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    registry = er.async_get(hass)
    pause = registry.async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_pause")
    dnd = registry.async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_r1_do_not_disturb")
    await hass.services.async_call("switch", "turn_on", {"entity_id": pause}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": dnd}, blocking=True)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.state.paused
    dnd_until = coordinator.state.room("r1").dnd_until
    assert dnd_until is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    restored = entry.runtime_data
    assert restored.state.paused
    assert restored.state.room("r1").dnd_until == dnd_until
    assert hass.states.get(pause).state == "on"


async def test_services(hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory) -> None:
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    registry = er.async_get(hass)
    climate_id = registry.async_get_entity_id("climate", DOMAIN, f"{entry.entry_id}_r1_climate")
    coordinator = entry.runtime_data
    # Arming the alarm changes nothing: absences come from actions only.
    hass.states.async_set("alarm_control_panel.home", "armed_away")
    await hass.async_block_till_done()
    assert not coordinator.state.absence.active
    absence_id = registry.async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_absence")
    await hass.services.async_call(DOMAIN, "set_absence", {}, blocking=True)
    assert coordinator.state.absence.active and coordinator.state.absence.return_time is None
    assert hass.states.get(absence_id).state == "on"
    await hass.services.async_call(DOMAIN, "set_absence", {"duration": {"hours": 4}}, blocking=True)
    assert coordinator.state.absence.return_time is not None
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "set_absence", {"return_time": "2020-01-01 10:00:00"}, blocking=True)
    await hass.services.async_call(DOMAIN, "end_absence", {}, blocking=True)
    assert not coordinator.state.absence.active
    await hass.services.async_call(DOMAIN, "set_return_time", {"duration": {"hours": 2}}, blocking=True)
    assert coordinator.state.absence.active
    await hass.services.async_call("switch", "turn_off", {"entity_id": absence_id}, blocking=True)
    assert not coordinator.state.absence.active
    await hass.services.async_call(
        DOMAIN, "set_dnd", {"entity_id": climate_id, "duration": {"minutes": 30}}, blocking=True
    )
    assert coordinator.state.room("r1").dnd_duration_min == 30
    await hass.services.async_call(DOMAIN, "clear_dnd", {"entity_id": climate_id}, blocking=True)
    assert coordinator.state.room("r1").dnd_until is None
    await hass.services.async_call(DOMAIN, "clear_override", {"entity_id": climate_id}, blocking=True)
    await hass.services.async_call(
        DOMAIN, "reset_learning", {"entity_id": climate_id, "source": "split"}, blocking=True
    )
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": climate_id, "temperature": 21.5}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(climate_id).attributes["temperature"] == 21.5


async def test_diagnostics_and_logbook(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    from custom_components.climate_controller.diagnostics import async_get_config_entry_diagnostics
    from custom_components.climate_controller.messages import describe

    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["alarm_entity"] == "**REDACTED**"
    assert diag["decision"]["rooms"]["r1"]["source"] == "split"
    assert diag["history"]
    text = describe("room", {"reason": "schedule", "source": "boiler", "target": 20.0, "heating": False}, "fr")
    assert text == "planning : chauffage laissé au thermostat de la chaudière"
    text = describe("override", {"split": "Salon gauche", "until": None, "temperature": 25.0}, "fr")
    assert text == "Salon gauche modifié hors de l'intégration (temperature → 25.0) : plus piloté jusqu'à ?"


async def test_switch_confirmed_before_mode_and_setpoint(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, devices)
    await _past_grace(hass, freezer)
    order = [c[1] for c in devices.calls if c[2]["entity_id"] in ("switch.living_split", "climate.living_split")]
    assert order[0] == "turn_on"
    assert "set_temperature" in order[1:]


async def test_switch_not_confirmed_sends_nothing_else(hass: HomeAssistant) -> None:
    from custom_components.climate_controller.actuator import Actuator
    from custom_components.climate_controller.engine.models import SplitCommand

    await hass.config.async_set_time_zone("Europe/Paris")
    hass.states.async_set("switch.s", "off")
    hass.states.async_set("climate.s", "heat", {"temperature": 20.0})
    calls: list[str] = []

    async def _record(call: ServiceCall) -> None:
        calls.append(f"{call.domain}.{call.service}")

    for domain, service in (("switch", "turn_on"), ("climate", "set_temperature"), ("climate", "set_hvac_mode")):
        hass.services.async_register(domain, service, _record)
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, subentries_data=_subentries())
    from custom_components.climate_controller.config_model import build_engine_config
    from custom_components.climate_controller.engine.models import SplitConfig

    cfg = build_engine_config(entry)
    cfg.splits["x"] = SplitConfig("x", "X", "g1", "switch.s", "climate.s")
    actuator = Actuator(hass)
    import custom_components.climate_controller.actuator as act

    act.SWITCH_CONFIRM_TIMEOUT_S = 0.05
    try:
        await actuator.async_split(cfg, SplitCommand("x", True, "heat", 22.0))
    finally:
        act.SWITCH_CONFIRM_TIMEOUT_S = 30
    assert calls == ["switch.turn_on"]


async def test_slow_call_is_abandoned_and_logged(hass: HomeAssistant) -> None:
    import asyncio

    import custom_components.climate_controller.actuator as act
    from custom_components.climate_controller.actuator import Actuator
    from custom_components.climate_controller.config_model import build_engine_config
    from custom_components.climate_controller.engine.models import SplitCommand

    hass.states.async_set("switch.living_split", "on")
    hass.states.async_set("climate.living_split", "heat", {"temperature": 20.0})

    async def _hang(call: ServiceCall) -> None:
        await asyncio.sleep(3600)

    hass.services.async_register("climate", "set_temperature", _hang)
    cfg = build_engine_config(MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, subentries_data=_subentries()))
    actuator = Actuator(hass)
    errors: list[tuple[str, str, str]] = []
    actuator.on_error = lambda *args: errors.append(args)
    act.CALL_TIMEOUT_S = 0.05
    try:
        await actuator.async_split(cfg, SplitCommand("sp1", True, "heat", 22.0))
    finally:
        act.CALL_TIMEOUT_S = 15
    assert errors == [("call_timeout", "climate.living_split", "climate.set_temperature")]


async def test_power_on_echo_is_not_override(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    # Right after we powered the split on, the unit reports its stored values
    # with a fresh context (Matter, cloud polling...).
    hass.states.async_set("climate.living_split", "heat", {"temperature": 19.0}, context=Context())
    hass.states.async_set(
        "fan.living_split", "on", {"preset_mode": "high", "preset_modes": ["auto", "high"]}, context=Context()
    )
    await hass.async_block_till_done()
    assert not entry.runtime_data.state.split_overrides


async def test_changes_on_powered_off_split_are_not_overrides(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set("sensor.living_temp", "22.0")  # no demand: split stays off
    entry = await _setup(hass, devices)
    await _past_grace(hass, freezer)
    hass.states.async_set("climate.living_split", "heat", {"temperature": 25.0}, context=Context())
    await hass.async_block_till_done()
    assert not entry.runtime_data.state.split_overrides


@pytest.mark.parametrize("suffix", ["boiler_fault", "split_fault"])
async def test_retired_entities_are_removed(
    hass: HomeAssistant, devices: FakeDevices, freezer: FrozenDateTimeFactory, suffix: str
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, subentries_data=_subentries(), title="Climate Controller")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create("binary_sensor", DOMAIN, f"{entry.entry_id}_r1_{suffix}", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.entity_id) is None
    assert registry.async_get_entity_id("climate", DOMAIN, f"{entry.entry_id}_r1_climate") is not None
