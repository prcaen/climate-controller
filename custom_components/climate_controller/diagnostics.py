"""Diagnostics download."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from . import ClimateControllerConfigEntry
from .const import CONF_ALARM, CONF_RETURN_ENTITY

TO_REDACT = {CONF_ALARM, CONF_RETURN_ENTITY}


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry
) -> dict[str, Any]:
    """Config, current state, learning and the last 200 decisions."""
    coordinator = entry.runtime_data
    cfg = coordinator.config
    decision = coordinator.decision
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
            "subentries": [
                {"type": s.subentry_type, "id": s.subentry_id, "title": s.title, "data": dict(s.data)}
                for s in entry.subentries.values()
            ],
        },
        "config": _jsonable(asdict(cfg)),
        "state": coordinator.state.to_dict(),
        "decision": _jsonable(
            {
                "strategy": decision.strategy,
                "presence": decision.presence,
                "outdoor": decision.outdoor_temp,
                "outdoor_origin": decision.outdoor_origin,
                "boiler_demand": decision.boiler_demand,
                "rooms": {k: asdict(v) for k, v in decision.rooms.items()},
                "groups": {k: asdict(v) for k, v in decision.groups.items()},
                "suppressed": decision.suppressed,
            }
        )
        if decision
        else None,
        "history": _jsonable(list(coordinator.history)),
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Same content, for a device."""
    return await async_get_config_entry_diagnostics(hass, entry)
