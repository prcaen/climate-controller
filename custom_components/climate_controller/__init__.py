"""Climate Controller: heat pump splits, room by room (the boiler runs on its own)."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    DOMAIN,
    PLATFORMS,
    SERVICE_CLEAR_DND,
    SERVICE_CLEAR_OVERRIDE,
    SERVICE_END_ABSENCE,
    SERVICE_RESET_LEARNING,
    SERVICE_SET_ABSENCE,
    SERVICE_SET_DND,
    SERVICE_SET_RETURN_TIME,
)
from .coordinator import ClimateControllerCoordinator
from .engine.models import Source

type ClimateControllerConfigEntry = ConfigEntry[ClimateControllerCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SET_ABSENCE_SCHEMA = vol.Schema(
    {
        vol.Exclusive("return_time", "when"): cv.datetime,
        vol.Exclusive("duration", "when"): cv.positive_time_period,
    }
)
SET_RETURN_SCHEMA = vol.All(SET_ABSENCE_SCHEMA, cv.has_at_least_one_key("return_time", "duration"))
ROOM_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids})
SET_DND_SCHEMA = ROOM_SCHEMA.extend({vol.Optional("duration"): cv.positive_time_period})
RESET_SCHEMA = ROOM_SCHEMA.extend({vol.Optional("source"): vol.In(["split"])})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""

    def _coordinator() -> ClimateControllerCoordinator:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
        return entries[0].runtime_data

    def _rooms(call: ServiceCall) -> tuple[ClimateControllerCoordinator, list[str]]:
        coordinator = _coordinator()
        rooms = []
        for entity_id in call.data[ATTR_ENTITY_ID]:
            room_id = coordinator.room_for_entity(entity_id)
            if room_id is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="not_a_room",
                    translation_placeholders={"entity_id": entity_id},
                )
            rooms.append(room_id)
        return coordinator, rooms

    def _return_time(call: ServiceCall) -> datetime | None:
        if "duration" in call.data:
            return dt_util.utcnow() + call.data["duration"]
        when: datetime | None = call.data.get("return_time")
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.get_default_time_zone())
        when = dt_util.as_utc(when)
        if when <= dt_util.utcnow():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="return_time_past")
        return when

    async def set_absence(call: ServiceCall) -> None:
        _coordinator().set_absence(_return_time(call))

    async def end_absence(call: ServiceCall) -> None:
        _coordinator().end_absence()

    async def set_dnd(call: ServiceCall) -> None:
        coordinator, rooms = _rooms(call)
        duration: timedelta | None = call.data.get("duration")
        for room_id in rooms:
            coordinator.set_dnd(room_id, int(duration.total_seconds() // 60) if duration else None)

    async def clear_dnd(call: ServiceCall) -> None:
        coordinator, rooms = _rooms(call)
        for room_id in rooms:
            coordinator.clear_dnd(room_id)

    async def clear_override(call: ServiceCall) -> None:
        coordinator, rooms = _rooms(call)
        for room_id in rooms:
            coordinator.clear_override(room_id)

    async def reset_learning(call: ServiceCall) -> None:
        coordinator, rooms = _rooms(call)
        source = Source(call.data["source"]) if call.data.get("source") else None
        for room_id in rooms:
            coordinator.reset_learning(room_id, source)

    hass.services.async_register(DOMAIN, SERVICE_SET_ABSENCE, set_absence, schema=SET_ABSENCE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_END_ABSENCE, end_absence, schema=vol.Schema({}))
    # Kept from 0.2: same as set_absence with a return time.
    hass.services.async_register(DOMAIN, SERVICE_SET_RETURN_TIME, set_absence, schema=SET_RETURN_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_DND, set_dnd, schema=SET_DND_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_DND, clear_dnd, schema=ROOM_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_OVERRIDE, clear_override, schema=ROOM_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RESET_LEARNING, reset_learning, schema=RESET_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ClimateControllerConfigEntry) -> bool:
    """Set up from a config entry."""
    _remove_retired_entities(hass, entry)
    coordinator = ClimateControllerCoordinator(hass, entry)
    await coordinator.async_setup()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await coordinator.async_evaluate()
    return True


# Entities of the boiler control and of the split fault detection, both removed.
RETIRED_SUFFIXES = ("_split_fault", "_boiler_fault", "_heat_rate_boiler")


@callback
def _remove_retired_entities(hass: HomeAssistant, entry: ClimateControllerConfigEntry) -> None:
    registry = er.async_get(hass)
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.unique_id.endswith(RETIRED_SUFFIXES):
            registry.async_remove(reg.entity_id)


async def _async_reload(hass: HomeAssistant, entry: ClimateControllerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ClimateControllerConfigEntry) -> bool:
    """Unload."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_unload()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ClimateControllerConfigEntry) -> None:
    """Delete the stored state with the entry."""
    from .storage import StateStore

    await StateStore(hass, entry.entry_id).async_remove()
