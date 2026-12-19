"""Idempotent service calls, sent with the integration's own Context.

Each command only calls the services whose state differs from the target,
following the split sequence: climate (mode, then setpoint), fan preset,
then switch on. Stopping a split = switch off only; the climate entity is
never used to turn a split off, and the boiler never receives ``off``.
"""

from __future__ import annotations

from collections import deque
import logging
import time
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_ON
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .engine.models import BoilerCommand, EngineConfig, SplitCommand

_LOGGER = logging.getLogger(__name__)
EXPECTATION_TTL_S = 600
TEMP_EPSILON = 0.05


class Actuator:
    """Sends commands and remembers what it asked for (override detection)."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Init."""
        self.hass = hass
        self._contexts: deque[str] = deque(maxlen=200)
        # entity_id -> {"state": ..., "hvac_mode": ..., "temperature": ..., "preset_mode": ..., "at": ts}
        self.expected: dict[str, dict[str, Any]] = {}

    def is_own_context(self, context: Context | None) -> bool:
        """True if a state change comes from one of our calls."""
        if context is None:
            return False
        return context.id in self._contexts or (context.parent_id is not None and context.parent_id in self._contexts)

    def matches_expectation(self, entity_id: str, attrs: dict[str, Any]) -> bool:
        """True if the new values are what we last asked for (late device echo)."""
        exp = self.expected.get(entity_id)
        if not exp or time.monotonic() - exp["at"] > EXPECTATION_TTL_S:
            return False
        for key, value in attrs.items():
            if key not in exp:
                continue
            want = exp[key]
            if isinstance(want, float) and isinstance(value, (int, float)):
                if abs(want - value) > TEMP_EPSILON:
                    return False
            elif want != value:
                return False
        return True

    def _expect(self, entity_id: str, **values: Any) -> None:
        exp = self.expected.setdefault(entity_id, {})
        exp.update(values)
        exp["at"] = time.monotonic()

    async def _call(self, domain: str, service: str, data: dict[str, Any], context: Context) -> bool:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True, context=context)
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("%s.%s %s failed: %s", domain, service, data.get(ATTR_ENTITY_ID), err)
            return False
        return True

    def _context(self) -> Context:
        context = Context()
        self._contexts.append(context.id)
        return context

    async def async_split(self, cfg: EngineConfig, cmd: SplitCommand) -> None:
        """Apply one split command."""
        split = cfg.splits[cmd.split_id]
        context = self._context()
        switch_domain = split.switch_entity.split(".")[0]
        if not cmd.on:
            self._expect(split.switch_entity, state="off")
            await self._call(switch_domain, "turn_off", {ATTR_ENTITY_ID: split.switch_entity}, context)
            return
        climate = self.hass.states.get(split.climate_entity)
        if climate is not None and cmd.hvac_mode and climate.state != cmd.hvac_mode:
            self._expect(split.climate_entity, hvac_mode=cmd.hvac_mode)
            await self._call(
                "climate", "set_hvac_mode", {ATTR_ENTITY_ID: split.climate_entity, "hvac_mode": cmd.hvac_mode}, context
            )
        climate = self.hass.states.get(split.climate_entity)
        current = climate.attributes.get(ATTR_TEMPERATURE) if climate else None
        if cmd.target_temp is not None and (current is None or abs(float(current) - cmd.target_temp) > TEMP_EPSILON):
            self._expect(split.climate_entity, temperature=float(cmd.target_temp))
            await self._call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: split.climate_entity, ATTR_TEMPERATURE: cmd.target_temp},
                context,
            )
        if split.fan_entity and cmd.fan_preset:
            fan = self.hass.states.get(split.fan_entity)
            modes = fan.attributes.get("preset_modes") or [] if fan else []
            if fan is not None and cmd.fan_preset in modes and fan.attributes.get("preset_mode") != cmd.fan_preset:
                self._expect(split.fan_entity, preset_mode=cmd.fan_preset)
                await self._call(
                    "fan", "set_preset_mode", {ATTR_ENTITY_ID: split.fan_entity, "preset_mode": cmd.fan_preset}, context
                )
        switch = self.hass.states.get(split.switch_entity)
        if switch is None or switch.state != STATE_ON:
            self._expect(split.switch_entity, state="on")
            await self._call(switch_domain, "turn_on", {ATTR_ENTITY_ID: split.switch_entity}, context)

    async def async_boiler(self, cfg: EngineConfig, cmd: BoilerCommand) -> None:
        """Mode heat and setpoint (never off)."""
        assert cfg.boiler_entity is not None
        context = self._context()
        boiler = self.hass.states.get(cfg.boiler_entity)
        data: dict[str, Any] = {ATTR_ENTITY_ID: cfg.boiler_entity, ATTR_TEMPERATURE: cmd.target_temp}
        if boiler is None or boiler.state != "heat":
            data["hvac_mode"] = "heat"
        self._expect(cfg.boiler_entity, hvac_mode="heat", temperature=float(cmd.target_temp))
        await self._call("climate", "set_temperature", data, context)
