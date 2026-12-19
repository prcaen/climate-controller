"""Cancel override per room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .entity import RoomEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add buttons."""
    coordinator = entry.runtime_data
    for room in coordinator.config.rooms.values():
        async_add_entities([CancelOverride(coordinator, room)], config_subentry_id=room.id)


class CancelOverride(RoomEntity, ButtonEntity):
    """Give the room back to the schedule now."""

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "cancel_override")

    async def async_press(self) -> None:
        """Press."""
        self.coordinator.clear_override(self.room.id)
