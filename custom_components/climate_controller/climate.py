"""Virtual thermostat, one per room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .engine.models import RoomMode, Source
from .entity import RoomEntity

_TO_HA = {RoomMode.AUTO: HVACMode.AUTO, RoomMode.HEAT: HVACMode.HEAT, RoomMode.OFF: HVACMode.OFF}
_FROM_HA = {v: k for k, v in _TO_HA.items()}


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """One climate entity per room."""
    coordinator = entry.runtime_data
    for room in coordinator.config.rooms.values():
        async_add_entities([RoomClimate(coordinator, room)], config_subentry_id=room.id)


class RoomClimate(RoomEntity, ClimateEntity):
    """The only control point of a room."""

    _attr_name = None
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_min_temp = 5.0
    _attr_max_temp = 30.0
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator, room) -> None:  # type: ignore[no-untyped-def]
        """Init."""
        super().__init__(coordinator, room, "climate")
        self._attr_translation_key = "room"

    @property
    def _room_state(self):  # type: ignore[no-untyped-def]
        return self.coordinator.state.room(self.room.id)

    @property
    def hvac_mode(self) -> HVACMode:
        """auto / heat / off."""
        return _TO_HA[self._room_state.hvac_mode]

    @property
    def hvac_action(self) -> HVACAction | None:
        """Heating when the room is in demand with a source."""
        result = self.result
        if self._room_state.hvac_mode == RoomMode.OFF and (result is None or result.target is None):
            return HVACAction.OFF
        if result is None:
            return None
        if result.demand and result.source != Source.NONE:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def current_temperature(self) -> float | None:
        """Room sensor."""
        result = self.result
        return result.current_temp if result else None

    @property
    def target_temperature(self) -> float | None:
        """Effective target after every rule."""
        result = self.result
        return result.target if result else None

    @property
    def preset_modes(self) -> list[str]:
        """Configured presets."""
        return list(self.coordinator.config.presets)

    @property
    def preset_mode(self) -> str | None:
        """Preset in use, if any."""
        result = self.result
        return result.preset if result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Source, reason and timers."""
        result = self.result
        if result is None:
            return {}
        return {
            "active_source": str(result.source),
            "reason": str(result.reason),
            "override_until": result.override_until,
            "dnd_until": result.dnd_until,
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set mode."""
        self.coordinator.set_room_mode(self.room.id, _FROM_HA[hvac_mode])

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Manual target."""
        if (mode := kwargs.get("hvac_mode")) is not None:
            self.coordinator.set_room_mode(self.room.id, _FROM_HA[HVACMode(mode)])
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is not None:
            self.coordinator.set_room_target(self.room.id, float(temp))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Manual preset."""
        self.coordinator.set_room_preset(self.room.id, preset_mode)

    async def async_turn_on(self) -> None:
        """Back to auto."""
        self.coordinator.set_room_mode(self.room.id, RoomMode.AUTO)

    async def async_turn_off(self) -> None:
        """Room off (frost protection still active)."""
        self.coordinator.set_room_mode(self.room.id, RoomMode.OFF)
