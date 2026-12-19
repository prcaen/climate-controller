"""DND duration per room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .entity import RoomEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add numbers."""
    coordinator = entry.runtime_data
    for room in coordinator.config.rooms.values():
        async_add_entities([DndDuration(coordinator, room)], config_subentry_id=room.id)


class DndDuration(RoomEntity, NumberEntity):
    """Duration used at the next DND activation."""

    _attr_native_min_value = 5
    _attr_native_max_value = 1440
    _attr_native_step = 5
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "dnd_duration")

    @property
    def native_value(self) -> float:
        """Minutes."""
        return self.coordinator.dnd_duration(self.room.id)

    async def async_set_native_value(self, value: float) -> None:
        """Set."""
        self.coordinator.set_dnd_duration(self.room.id, int(value))
