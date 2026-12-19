"""Global fan preset."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .entity import ControllerEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the select."""
    async_add_entities([FanPresetSelect(entry.runtime_data)])


class FanPresetSelect(ControllerEntity, SelectEntity):
    """One fan preset for every split, heating and cooling alike."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "fan_preset")

    @property
    def options(self) -> list[str]:
        """Presets shared by all split fans."""
        return self.coordinator.fan_preset_options()

    @property
    def current_option(self) -> str:
        """Selected preset."""
        return self.coordinator.state.fan_preset

    async def async_select_option(self, option: str) -> None:
        """Select."""
        self.coordinator.set_fan_preset(option)
