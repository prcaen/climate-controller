"""Decision sensors: room, compressor group, global."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ClimateControllerConfigEntry
from .coordinator import ClimateControllerCoordinator
from .engine.models import GroupMode, Presence, Reason, RoomResult, Source, Strategy
from .entity import ControllerEntity, GroupEntity, RoomEntity


@dataclass(frozen=True, kw_only=True)
class RoomSensorDesc:
    """Room sensor description."""

    key: str
    value: Callable[[RoomResult], Any]
    device_class: SensorDeviceClass | None = None
    unit: str | None = None
    options: list[str] | None = None
    diagnostic: bool = False
    needs_split: bool = False
    needs_boiler: bool = False


ROOM_SENSORS = (
    RoomSensorDesc(
        key="active_source",
        value=lambda r: str(r.source),
        device_class=SensorDeviceClass.ENUM,
        options=[str(s) for s in Source],
    ),
    RoomSensorDesc(
        key="decision",
        value=lambda r: str(r.reason),
        device_class=SensorDeviceClass.ENUM,
        options=[str(s) for s in Reason],
    ),
    RoomSensorDesc(
        key="target",
        value=lambda r: r.target,
        device_class=SensorDeviceClass.TEMPERATURE,
        unit=UnitOfTemperature.CELSIUS,
    ),
    RoomSensorDesc(key="next_preheat", value=lambda r: r.next_preheat, device_class=SensorDeviceClass.TIMESTAMP),
    RoomSensorDesc(
        key="heat_rate_split", value=lambda r: r.heat_rate_split, unit="°C/h", diagnostic=True, needs_split=True
    ),
    RoomSensorDesc(
        key="heat_rate_boiler", value=lambda r: r.heat_rate_boiler, unit="°C/h", diagnostic=True, needs_boiler=True
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ClimateControllerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add sensors."""
    coordinator = entry.runtime_data
    cfg = coordinator.config
    for room in cfg.rooms.values():
        entities = [
            RoomSensor(coordinator, room, desc)
            for desc in ROOM_SENSORS
            if (not desc.needs_split or room.split_ids) and (not desc.needs_boiler or room.has_boiler)
        ]
        async_add_entities(entities, config_subentry_id=room.id)
    subentries = entry.subentries
    for group in cfg.groups.values():
        group_entities: list[SensorEntity] = [
            GroupModeSensor(coordinator, group.id, group.name),
            GroupActiveSensor(coordinator, group.id, group.name),
        ]
        if group.id in subentries:
            async_add_entities(group_entities, config_subentry_id=group.id)
        else:
            async_add_entities(group_entities)
    async_add_entities([OutdoorSensor(coordinator), StrategySensor(coordinator), PresenceSensor(coordinator)])


class RoomSensor(RoomEntity, SensorEntity):
    """A room decision sensor."""

    def __init__(self, coordinator: ClimateControllerCoordinator, room: Any, desc: RoomSensorDesc) -> None:
        """Init."""
        super().__init__(coordinator, room, desc.key)
        self.desc = desc
        self._attr_device_class = desc.device_class
        self._attr_native_unit_of_measurement = desc.unit
        self._attr_options = desc.options
        if desc.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if desc.unit and desc.device_class is None:
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> Any:
        """Value from the last decision."""
        result = self.result
        return self.desc.value(result) if result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Learning details on the rate sensors."""
        if self.desc.key == "heat_rate_split" or self.desc.key == "heat_rate_boiler":
            room = self.coordinator.state.room(self.room.id)
            return {"preheat_deviations_min": list(room.preheat_deviations)}
        return None


class GroupModeSensor(GroupEntity, SensorEntity):
    """Locked mode of a compressor group."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [str(m) for m in GroupMode]

    def __init__(self, coordinator: ClimateControllerCoordinator, group_id: str, name: str) -> None:
        """Init."""
        super().__init__(coordinator, group_id, name, "group_mode")

    @property
    def native_value(self) -> str | None:
        """heat / cool / idle."""
        d = self.coordinator.decision
        return str(d.groups[self.group_id].mode) if d and self.group_id in d.groups else None


class GroupActiveSensor(GroupEntity, SensorEntity):
    """Number of running splits of a group."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ClimateControllerCoordinator, group_id: str, name: str) -> None:
        """Init."""
        super().__init__(coordinator, group_id, name, "active_splits")

    @property
    def native_value(self) -> int | None:
        """Count."""
        d = self.coordinator.decision
        return d.groups[self.group_id].active_splits if d and self.group_id in d.groups else None


class OutdoorSensor(ControllerEntity, SensorEntity):
    """Outdoor temperature retained (sensor or weather)."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "outdoor_temp")

    @property
    def native_value(self) -> float | None:
        """Temperature."""
        d = self.coordinator.decision
        return d.outdoor_temp if d else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Where it comes from."""
        d = self.coordinator.decision
        return {"origin": d.outdoor_origin if d else None}


class StrategySensor(ControllerEntity, SensorEntity):
    """Global heat strategy."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [str(s) for s in Strategy]

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "heat_strategy")

    @property
    def native_value(self) -> str | None:
        """heat_pump / boiler / summer."""
        d = self.coordinator.decision
        return str(d.strategy) if d and d.strategy else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Boiler demand and anti-short-cycle info."""
        st = self.coordinator.state.boiler
        d = self.coordinator.decision
        return {
            "boiler_demand": d.boiler_demand if d else None,
            "boiler_phase": str(st.phase) if st.phase else None,
            "boiler_last_change": st.last_change,
            "boiler_override_until": st.override_until,
        }


class PresenceSensor(ControllerEntity, SensorEntity):
    """home / away_short / away_long / away_unknown_return."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [str(p) for p in Presence]

    def __init__(self, coordinator: ClimateControllerCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "presence")

    @property
    def native_value(self) -> str | None:
        """Presence."""
        d = self.coordinator.decision
        return str(d.presence) if d else None

    @property
    def extra_state_attributes(self) -> dict[str, datetime | str | None]:
        """Absence details."""
        ab = self.coordinator.state.absence
        return {"armed_at": ab.armed_at, "return_time": ab.return_time, "return_source": ab.return_source}
