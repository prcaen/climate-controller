"""Window and fault indicators, summer mode."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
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
        entities: list[BinarySensorEntity] = [WindowSensor(coordinator, room)]
        if room.split_ids:
            entities.append(SplitFaultSensor(coordinator, room))
        if room.has_boiler:
            entities.append(BoilerFaultSensor(coordinator, room))
        async_add_entities(entities, config_subentry_id=room.id)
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


class SplitFaultSensor(RoomEntity, BinarySensorEntity):
    """Split fault, with next retry."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "split_fault")

    @property
    def is_on(self) -> bool | None:
        """Faulty."""
        return self.result.split_fault if self.result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Cause and retry time."""
        fault = self.coordinator.state.room(self.room.id).split_fault
        return {"cause": fault.cause if fault.active else None, "retry_at": fault.retry_at if fault.active else None}


class BoilerFaultSensor(RoomEntity, BinarySensorEntity):
    """Boiler fault (shared), seen from the room."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "boiler_fault")

    @property
    def is_on(self) -> bool | None:
        """Faulty."""
        return self.coordinator.state.boiler.fault.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Cause and retry time."""
        fault = self.coordinator.state.boiler.fault
        return {"cause": fault.cause if fault.active else None, "retry_at": fault.retry_at if fault.active else None}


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
