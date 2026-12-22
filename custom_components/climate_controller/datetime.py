"""Expected return time."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ClimateControllerConfigEntry
from .const import DOMAIN
from .coordinator import ClimateControllerCoordinator
from .entity import ControllerEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the datetime."""
    async_add_entities([ReturnTime(entry.runtime_data)])


class ReturnTime(ControllerEntity, DateTimeEntity):
    """Return time of the current absence. Setting it starts an absence."""

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "return_time")

    @property
    def native_value(self) -> datetime | None:
        """Return time."""
        return self.coordinator.state.absence.return_time

    async def async_set_value(self, value: datetime) -> None:
        """Set."""
        when = dt_util.as_utc(value)
        if when <= dt_util.utcnow():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="return_time_past")
        self.coordinator.set_absence(when)
