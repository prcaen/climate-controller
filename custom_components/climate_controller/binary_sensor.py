"""Window indicators, summer mode."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .engine.models import Strategy
from .entity import ControllerEntity, RoomEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add binary sensors."""
    coordinator = entry.runtime_data
    for room in coordinator.config.rooms.values():
        async_add_entities([WindowSensor(coordinator, room)], config_subentry_id=room.id)
    async_add_entities([SummerSensor(coordinator)])


class WindowSensor(RoomEntity, BinarySensorEntity):
    """Window considered open (after the delays)."""

    _attr_device_class = BinarySensorDeviceClass.WINDOW

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "window")

    @property
    def is_on(self) -> bool | None:
        """Open."""
        return self.result.window_open if self.result else None


class SummerSensor(ControllerEntity, BinarySensorEntity):
    """Summer mode."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "summer_mode")

    @property
    def is_on(self) -> bool | None:
        """Outdoor above the summer threshold."""
        d = self.coordinator.decision
        return d.strategy == Strategy.SUMMER if d else None
