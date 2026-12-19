"""Config flow, subentries and options."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.climate_controller.const import DOMAIN


async def _states(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.outdoor", "5", {"device_class": "temperature"})
    hass.states.async_set("sensor.room", "19", {"device_class": "temperature"})
    hass.states.async_set("climate.boiler", "heat")
    hass.states.async_set("alarm_control_panel.home", "disarmed")
    hass.states.async_set("switch.split", "off")
    hass.states.async_set("climate.split", "heat")
    hass.states.async_set("fan.split", "on")


async def test_full_flow(hass: HomeAssistant) -> None:
    await _states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"outdoor_sensor": "sensor.outdoor", "boiler_entity": "climate.boiler"}
    )
    assert result["step_id"] == "absence"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"alarm_entity": "alarm_control_panel.home", "alarm_away_states": ["armed_away"]}
    )
    assert result["step_id"] == "thresholds"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"balance_point": 2, "summer_threshold": 21, "frost_temp": 12}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    # A split needs a group first.
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "split"), context={"source": "user"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "S", "switch_entity": "switch.split", "climate_entity": "climate.split"}
    )
    assert result["errors"] == {"base": "no_group"}

    result = await hass.config_entries.subentries.async_init((entry.entry_id, "group"), context={"source": "user"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "North", "forced_mode": "auto"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    group_id = next(s.subentry_id for s in entry.subentries.values() if s.subentry_type == "group")

    result = await hass.config_entries.subentries.async_init((entry.entry_id, "split"), context={"source": "user"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Living split",
            "group": group_id,
            "switch_entity": "switch.split",
            "climate_entity": "climate.split",
            "fan_entity": "fan.split",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    split_id = next(s.subentry_id for s in entry.subentries.values() if s.subentry_type == "split")

    result = await hass.config_entries.subentries.async_init((entry.entry_id, "room"), context={"source": "user"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Empty", "temperature_sensor": "sensor.room", "has_boiler": False}
    )
    assert result["errors"] == {"base": "no_source"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Living", "temperature_sensor": "sensor.room", "splits": [split_id], "has_boiler": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_single_instance(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, data={"outdoor_sensor": "sensor.outdoor"}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT


async def test_options_presets_and_schedule(hass: HomeAssistant) -> None:
    await _states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={"outdoor_sensor": "sensor.outdoor"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "presets"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"presets": "nonsense"})
    assert result["errors"] == {"presets": "invalid_presets"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"presets": "comfort: 20\nnight: 16\nbath: 21\nbath_base: 19"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["presets"]["bath"] == 21.0

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "schedules"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"schedule": "__new__", "default_schedule": "default"}
    )
    assert result["step_id"] == "schedule_edit"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Bathroom", "text": "all 06:00 unknown", "delete": False}
    )
    assert result["errors"] == {"text": "invalid_schedule"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"name": "Bathroom", "text": "all 06:00 bath, 08:30 bath_base, 18:00 bath, 20:30 bath_base", "delete": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "bathroom" in entry.options["schedules"]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "advanced"})
    assert result["step_id"] == "advanced"
