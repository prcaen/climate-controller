"""Describe decision events in the logbook."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT_DECISION
from .messages import describe


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, Any]]], None],
) -> None:
    """Register the decision event."""

    @callback
    def _describe(event: Event) -> dict[str, Any]:
        data = event.data
        result: dict[str, Any] = {
            "name": data.get("room") or "Climate Controller",
            "message": describe(data.get("code", ""), data.get("params", {}), hass.config.language),
        }
        if data.get("entity_id"):
            result["entity_id"] = data["entity_id"]
        return result

    async_describe_event(DOMAIN, EVENT_DECISION, _describe)
