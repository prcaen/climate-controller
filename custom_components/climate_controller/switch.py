"""Do-not-disturb per room, global pause, absence."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .entity import ControllerEntity, RoomEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add switches."""
    coordinator = entry.runtime_data
    for room in coordinator.config.rooms.values():
        async_add_entities([DndSwitch(coordinator, room)], config_subentry_id=room.id)
    async_add_entities([PauseSwitch(coordinator), AbsenceSwitch(coordinator)])


class DndSwitch(RoomEntity, SwitchEntity):
    """DND for the configured duration; turns itself off when it expires."""

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any) -> None:
        """Init."""
        super().__init__(coordinator, room, "do_not_disturb")

    @property
    def is_on(self) -> bool:
        """Active."""
        until = self.coordinator.state.room(self.room.id).dnd_until
        return until is not None and dt_util.utcnow() < until

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """End time."""
        return {"until": self.coordinator.state.room(self.room.id).dnd_until}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start."""
        self.coordinator.set_dnd(self.room.id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop."""
        self.coordinator.clear_dnd(self.room.id)


class PauseSwitch(ControllerEntity, SwitchEntity):
    """Global pause: no command sent, frost protection excepted."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "pause")

    @property
    def is_on(self) -> bool:
        """Paused."""
        return self.coordinator.state.paused

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """What the engine would have done."""
        d = self.coordinator.decision
        return {"suppressed": d.suppressed if d else []}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Pause."""
        self.coordinator.set_paused(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Resume."""
        self.coordinator.set_paused(False)


class AbsenceSwitch(ControllerEntity, SwitchEntity):
    """Absence: on = away (return time unknown until set), off = back home now."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "absence")

    @property
    def is_on(self) -> bool:
        """Away."""
        return self.coordinator.state.absence.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Start and return time."""
        ab = self.coordinator.state.absence
        return {"since": ab.armed_at, "return_time": ab.return_time}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start (keeps the return time if already away)."""
        if not self.coordinator.state.absence.active:
            self.coordinator.set_absence(None)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Back home."""
        self.coordinator.end_absence()
