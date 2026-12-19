"""Expected return time."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .entity import ControllerEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the datetime."""
    async_add_entities([ReturnTime(entry.runtime_data)])


class ReturnTime(ControllerEntity, DateTimeEntity):
    """Editable by hand or through climate_controller.set_return_time."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "return_time")

    @property
    def native_value(self) -> datetime | None:
        """Return time."""
        return self.coordinator.state.absence.return_time

    async def async_set_value(self, value: datetime) -> None:
        """Set."""
        self.coordinator.set_return_time(dt_util.as_utc(value))
