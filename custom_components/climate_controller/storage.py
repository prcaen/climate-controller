"""Versioned persistence of the engine state (`.storage/climate_controller.<entry_id>`)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, SAVE_DELAY_S, STORAGE_VERSION
from .engine.models import EngineState


class _VersionedStore(Store[dict[str, Any]]):
    async def _async_migrate_func(  # type: ignore[override]
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        # Version 1 is the first format; future migrations go here.
        return old_data


class StateStore:
    """Load / delayed-save / forced-save of the engine state."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Init."""
        self._store = _VersionedStore(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")
        self._pending: EngineState | None = None

    async def async_load(self) -> EngineState:
        """Restored state, or a fresh one."""
        data = await self._store.async_load()
        return EngineState.from_dict(data)

    def schedule_save(self, state: EngineState) -> None:
        """Write 30 s after the last change."""
        self._pending = state
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    async def async_save_now(self, state: EngineState) -> None:
        """Forced write (HA stop, unload)."""
        self._pending = state
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the file (entry removed)."""
        await self._store.async_remove()

    def _data(self) -> dict[str, Any]:
        return self._pending.to_dict() if self._pending is not None else {}
