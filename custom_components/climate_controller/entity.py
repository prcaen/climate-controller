"""Base entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import ClimateControllerCoordinator
from .engine.models import RoomConfig, RoomResult


class ControllerEntity(Entity):
    """Refreshed after every evaluation."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: ClimateControllerCoordinator, key: str) -> None:
        """Global entity, on the 'Climate Controller' device."""
        self.coordinator = coordinator
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Climate Controller",
            manufacturer="Climate Controller",
            model="Controller",
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to evaluations."""
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))


class RoomEntity(ControllerEntity):
    """Entity of a room device."""

    def __init__(self, coordinator: ClimateControllerCoordinator, room: RoomConfig, key: str) -> None:
        """Init."""
        super().__init__(coordinator, key)
        self.room = room
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{room.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}_{room.id}")},
            name=room.name,
            manufacturer="Climate Controller",
            model="Room",
            via_device=(DOMAIN, entry_id),
        )

    @property
    def result(self) -> RoomResult | None:
        """Last decision for this room."""
        decision = self.coordinator.decision
        return decision.rooms.get(self.room.id) if decision else None


class GroupEntity(ControllerEntity):
    """Entity of a compressor group device."""

    def __init__(self, coordinator: ClimateControllerCoordinator, group_id: str, name: str, key: str) -> None:
        """Init."""
        super().__init__(coordinator, key)
        self.group_id = group_id
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{group_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}_{group_id}")},
            name=name,
            manufacturer="Climate Controller",
            model="Compressor group",
            via_device=(DOMAIN, entry_id),
        )
