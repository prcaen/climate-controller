"""Idempotent service calls, sent with the integration's own Context.

Each command only calls the services whose state differs from the target,
following the split sequence: switch on, wait until it confirms 'on', then
climate (mode, then setpoint) and fan preset. Stopping a split = switch off only; the climate entity is
never used to turn a split off, and the boiler never receives ``off``.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import logging
import time
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_ON
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .engine.models import BoilerCommand, EngineConfig, SplitCommand

_LOGGER = logging.getLogger(__name__)
EXPECTATION_TTL_S = 600
TEMP_EPSILON = 0.05
SWITCH_CONFIRM_TIMEOUT_S = 30
CALL_TIMEOUT_S = 15
# After the integration powers a split on or off, its entities keep settling
# (the climate entity reports its stored mode/setpoint, the fan its preset...).
# Changes in that window are echoes of our command, never overrides.
SETTLE_S = 60


class Actuator:
    """Sends commands and remembers what it asked for (override detection)."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Init."""
        self.hass = hass
        self._contexts: deque[str] = deque(maxlen=200)
        # entity_id -> {"state": ..., "hvac_mode": ..., "temperature": ..., "preset_mode": ..., "at": ts}
        self.expected: dict[str, dict[str, Any]] = {}
        # Called with (code, entity_id, service) when a call fails or times out.
        self.on_error: Callable[[str, str, str], None] | None = None
        # split_id -> monotonic time until which its changes are our own echoes
        self._busy: dict[str, float] = {}

    def is_own_context(self, context: Context | None) -> bool:
        """True if a state change comes from one of our calls."""
        if context is None:
            return False
        return context.id in self._contexts or (context.parent_id is not None and context.parent_id in self._contexts)

    def is_settling(self, split_id: str) -> bool:
        """True while a command to this split runs, and for SETTLE_S after it."""
        until = self._busy.get(split_id)
        return until is not None and time.monotonic() < until

    def _settle(self, split_id: str, seconds: float) -> None:
        self._busy[split_id] = max(self._busy.get(split_id, 0.0), time.monotonic() + seconds)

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
        """One service call, given up after CALL_TIMEOUT_S so other rooms keep being regulated."""
        entity_id = data.get(ATTR_ENTITY_ID)
        try:
            async with asyncio.timeout(CALL_TIMEOUT_S):
                await self.hass.services.async_call(domain, service, data, blocking=True, context=context)
        except TimeoutError:
            _LOGGER.warning("%s.%s %s gave no answer within %s s", domain, service, entity_id, CALL_TIMEOUT_S)
            self._report("call_timeout", entity_id, f"{domain}.{service}")
            return False
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("%s.%s %s failed: %s", domain, service, entity_id, err)
            self._report("call_failed", entity_id, f"{domain}.{service}")
            return False
        return True

    def _report(self, code: str, entity_id: Any, service: str) -> None:
        if self.on_error is not None:
            self.on_error(code, str(entity_id), service)

    def _context(self) -> Context:
        context = Context()
        self._contexts.append(context.id)
        return context

    async def async_split(self, cfg: EngineConfig, cmd: SplitCommand) -> None:
        """Apply one split command."""
        split = cfg.splits[cmd.split_id]
        context = self._context()
        # Covers the whole sequence (switch wait + calls), then the settle window.
        self._settle(cmd.split_id, SWITCH_CONFIRM_TIMEOUT_S + 4 * CALL_TIMEOUT_S + SETTLE_S)
        try:
            await self._async_split(split, cmd, context)
        finally:
            self._busy[cmd.split_id] = time.monotonic() + SETTLE_S

    async def _async_split(self, split: Any, cmd: SplitCommand, context: Context) -> None:
        switch_domain = split.switch_entity.split(".")[0]
        if not cmd.on:
            self._expect(split.switch_entity, state="off")
            await self._call(switch_domain, "turn_off", {ATTR_ENTITY_ID: split.switch_entity}, context)
            return
        # 1. Switch on first, and wait until it reports 'on' before touching the
        #    climate entity: many units ignore mode/setpoint while powered off.
        switch = self.hass.states.get(split.switch_entity)
        if switch is None or switch.state != STATE_ON:
            self._expect(split.switch_entity, state="on")
            if not await self._call(switch_domain, "turn_on", {ATTR_ENTITY_ID: split.switch_entity}, context):
                return
            if not await self._wait_for_state(split.switch_entity, STATE_ON, SWITCH_CONFIRM_TIMEOUT_S):
                _LOGGER.warning(
                    "%s did not confirm 'on' within %s s: mode and setpoint not sent, retried at the next evaluation",
                    split.switch_entity,
                    SWITCH_CONFIRM_TIMEOUT_S,
                )
                return
        # 2. Mode, then setpoint.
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
        # 3. Global fan preset.
        if split.fan_entity and cmd.fan_preset:
            fan = self.hass.states.get(split.fan_entity)
            modes = fan.attributes.get("preset_modes") or [] if fan else []
            if fan is not None and cmd.fan_preset in modes and fan.attributes.get("preset_mode") != cmd.fan_preset:
                self._expect(split.fan_entity, preset_mode=cmd.fan_preset)
                await self._call(
                    "fan", "set_preset_mode", {ATTR_ENTITY_ID: split.fan_entity, "preset_mode": cmd.fan_preset}, context
                )

    async def _wait_for_state(self, entity_id: str, target: str, timeout_s: float) -> bool:
        """Wait until ``entity_id`` reports ``target`` (True) or the timeout expires (False)."""
        state = self.hass.states.get(entity_id)
        if state is not None and state.state == target:
            return True
        reached = asyncio.Event()

        @callback
        def _changed(event: Event[EventStateChangedData]) -> None:
            new = event.data["new_state"]
            if new is not None and new.state == target:
                reached.set()

        unsub = async_track_state_change_event(self.hass, [entity_id], _changed)
        try:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state == target:
                return True
            async with asyncio.timeout(timeout_s):
                await reached.wait()
        except TimeoutError:
            return False
        finally:
            unsub()
        return True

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
