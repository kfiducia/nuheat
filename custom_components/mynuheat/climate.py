"""Thermostat entity plus schedule services."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .api import NuheatApiError, NuheatError
from .const import (
    ATTR_ACTIVATE,
    ATTR_COPY_FROM,
    ATTR_DAYS,
    ATTR_DURATION,
    ATTR_NAME,
    ATTR_SCHEDULE,
    PRESET_MODES,
    PRESET_PERMANENT_HOLD,
    PRESET_RUN_SCHEDULE,
    PRESET_TEMPORARY_HOLD,
    SAFE_MAX_C,
    SAFE_MIN_C,
)
from .coordinator import NuheatConfigEntry
from .entity import NuheatEntity
from .model import Period, Schedule, ThermostatState, parse_day

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1
STANDBY_ATTEMPTS = 2
# A little past REFRESH_AFTER_WRITE: the bad Manual state appeared ~4 s after the request.
STANDBY_CONFIRM_DELAY = 6.0

_STATE_TO_HVAC = {
    ThermostatState.SCHEDULE: HVACMode.AUTO,
    ThermostatState.TEMPORARY_HOLD: HVACMode.HEAT,
    ThermostatState.PERMANENT_HOLD: HVACMode.HEAT,
    ThermostatState.MANUAL: HVACMode.HEAT,
    ThermostatState.STANDBY: HVACMode.OFF,
}
_STATE_TO_PRESET = {
    ThermostatState.SCHEDULE: PRESET_RUN_SCHEDULE,
    ThermostatState.TEMPORARY_HOLD: PRESET_TEMPORARY_HOLD,
    ThermostatState.PERMANENT_HOLD: PRESET_PERMANENT_HOLD,
    # A fixed temperature with no end: shown as a permanent hold (Auto resumes the schedule).
    ThermostatState.MANUAL: PRESET_PERMANENT_HOLD,
}
# Shorthand keys accepted by set_schedule's `days`
_DAY_GROUPS = {
    "weekdays": [1, 2, 3, 4, 5],
    "weekend": [6, 0],
    "everyday": list(range(7)),
}

PERIOD_SCHEMA = vol.Schema(
    {vol.Required("start"): cv.string, vol.Required("end"): cv.string, vol.Required("temperature"): vol.Coerce(float)}
)


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(NuheatClimate(coordinator, tid) for tid in coordinator.data.thermostats)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "get_schedule",
        {vol.Optional(ATTR_SCHEDULE): cv.string},
        "async_get_schedule",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "set_schedule",
        {
            vol.Optional(ATTR_SCHEDULE): cv.string,
            vol.Required(ATTR_DAYS): {cv.string: vol.All(cv.ensure_list, [PERIOD_SCHEMA])},
        },
        "async_set_schedule",
    )
    platform.async_register_entity_service(
        "create_schedule",
        {
            vol.Required(ATTR_NAME): cv.string,
            vol.Optional(ATTR_COPY_FROM): cv.string,
            vol.Optional(ATTR_ACTIVATE, default=False): cv.boolean,
        },
        "async_create_schedule",
    )
    platform.async_register_entity_service(
        "set_temporary_hold",
        {
            vol.Required(ATTR_TEMPERATURE): vol.Coerce(float),
            vol.Optional(ATTR_DURATION): cv.positive_time_period,
        },
        "async_set_temporary_hold",
    )
    platform.async_register_entity_service(
        "delete_schedule",
        {vol.Required(ATTR_SCHEDULE): cv.string},
        "async_delete_schedule",
    )


class NuheatClimate(NuheatEntity, ClimateEntity):
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_preset_modes = PRESET_MODES
    _attr_translation_key = "thermostat"
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )

    def __init__(self, coordinator, thermostat_id: str) -> None:
        super().__init__(coordinator, thermostat_id, None)

    # ------------------------------------------------------------ state
    @property
    def native_current_temperature(self) -> float | None:
        return self.thermostat.control.get("currentTemperature")

    @property
    def native_target_temperature(self) -> float | None:
        return self.thermostat.control.get("setpoint")

    @property
    def min_temp(self) -> float:
        return max(float(self.thermostat.control.get("minimumPossibleSetPoint") or SAFE_MIN_C), SAFE_MIN_C)

    @property
    def max_temp(self) -> float:
        return min(float(self.thermostat.control.get("maximumPossibleSetPoint") or SAFE_MAX_C), SAFE_MAX_C)

    @property
    def hvac_mode(self) -> HVACMode | None:
        return _STATE_TO_HVAC.get(self.thermostat.state)

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.thermostat.state is ThermostatState.STANDBY:
            return HVACAction.OFF
        return HVACAction.HEATING if self.thermostat.control.get("isHeatRelayActive") else HVACAction.IDLE

    @property
    def preset_mode(self) -> str | None:
        return _STATE_TO_PRESET.get(self.thermostat.state)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sd = self.thermostat.schedule_data
        mode = self.thermostat.control.get("mode") or {}
        next_c = sd.get("nextEventSetPoint")
        return {
            # The thermostat's own state (OnSchedule / Timer / Infinity / Manual / Standby, or
            # whatever new value it reports), so an unmapped one is visible, not just "unknown".
            "thermostat_status": self.thermostat.status,
            "schedule_name": sd.get("scheduleName"),
            "hold_until": mode.get("holdUntilEndTime"),
            "next_event_day": sd.get("nextEventDayOfWeek"),
            "next_event_time": sd.get("nextEventStartTime"),
            # Attributes aren't unit-converted by HA (unlike the entity's temperatures), so convert here.
            "next_event_temperature": self._from_c(next_c) if next_c is not None else None,
        }

    # ------------------------------------------------------------ commands
    async def _run(self, coro) -> None:
        try:
            await coro
        except (NuheatError, ValueError) as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        self.coordinator.async_refresh_after_write()

    def _checked_c(self, value: float) -> float:
        """Convert a temperature in HA's unit to °C and refuse anything outside the thermostat's safe range."""
        temp_c = self._to_c(value)
        if not self.min_temp <= temp_c <= self.max_temp:
            lo, hi = self._from_c(self.min_temp), self._from_c(self.max_temp)
            raise ServiceValidationError(
                f"temperature {value} {self._unit()} is outside {lo}-{hi} {self._unit()}"
                " (temperatures are in your Home Assistant unit)"
            )
        return temp_c

    async def _enter_standby(self) -> None:
        """Standby, confirmed by a live read: once (2026-12-02) the thermostat answered a
        standby request by going to Manual at the old setpoint instead, and kept heating.
        Retry once, then raise so the caller (an automation trace) sees it didn't take.
        A failed confirmation read isn't a failed standby: that's only logged.
        The display is refreshed whatever happens (the state may have changed)."""
        client = self.coordinator.client
        mode: dict[str, Any] = {}
        try:
            for _attempt in range(STANDBY_ATTEMPTS):
                await client.set_standby(self._tid, True)
                await asyncio.sleep(STANDBY_CONFIRM_DELAY)  # reads lag writes
                try:
                    mode = (await client.get_control(self._tid)).get("mode") or {}
                except NuheatError as err:
                    _LOGGER.warning("Standby sent but couldn't be confirmed: %s", err)
                    return
                if mode.get("isInStandby"):
                    return
        finally:
            self.coordinator.async_refresh_after_write()
        raise NuheatApiError(
            f"standby didn't take after {STANDBY_ATTEMPTS} tries: thermostat reports "
            f"fallbackMode={mode.get('fallbackMode')!r}, isInStandby={mode.get('isInStandby')!r}"
        )

    async def _leave_standby(self) -> None:
        if self.thermostat.state is ThermostatState.STANDBY:
            await self.coordinator.client.set_standby(self._tid, False)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        if (mode := kwargs.get("hvac_mode")) == HVACMode.OFF:
            await self.async_set_hvac_mode(mode)
            return

        # hvac_mode AUTO with a temperature is contradictory; it's treated as a plain set.

        async def _do() -> None:
            await self._leave_standby()
            # Like the app: keep a permanent hold permanent, otherwise hold until the next event.
            permanent = (
                self.thermostat.state in (ThermostatState.PERMANENT_HOLD, ThermostatState.MANUAL)
                or mode == HVACMode.HEAT
            )
            await self.coordinator.client.set_hold(self._tid, temp, permanent=permanent)

        await self._run(_do())

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        client = self.coordinator.client
        if hvac_mode == HVACMode.OFF:
            await self._run(self._enter_standby())
            return

        async def _do() -> None:
            await self._leave_standby()
            if hvac_mode == HVACMode.AUTO:
                await client.resume_schedule(self._tid)
            else:
                await client.set_hold(self._tid, self.native_target_temperature or self.min_temp, permanent=True)

        await self._run(_do())

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        client = self.coordinator.client
        temp = self.native_target_temperature or self.min_temp

        async def _do() -> None:
            await self._leave_standby()
            if preset_mode == PRESET_RUN_SCHEDULE:
                await client.resume_schedule(self._tid)
            elif preset_mode == PRESET_TEMPORARY_HOLD:
                await client.set_hold(self._tid, temp)
            elif preset_mode == PRESET_PERMANENT_HOLD:
                await client.set_hold(self._tid, temp, permanent=True)
            else:
                raise ServiceValidationError(f"unknown preset {preset_mode}")

        await self._run(_do())

    async def async_set_temporary_hold(self, temperature: float, duration: timedelta | None = None) -> None:
        """Hold a temperature (in HA's unit) for a duration, or until the next scheduled event."""
        temp_c = self._checked_c(temperature)
        until = dt_util.utcnow() + duration if duration else None

        async def _do() -> None:
            await self._leave_standby()
            await self.coordinator.client.set_hold(self._tid, temp_c, until=until)

        await self._run(_do())

    # ------------------------------------------------------------ schedules
    def _unit(self) -> str:
        return self.hass.config.units.temperature_unit

    def _to_c(self, value: float) -> float:
        return TemperatureConverter.convert(value, self._unit(), UnitOfTemperature.CELSIUS)

    def _from_c(self, value: float) -> float:
        return round(TemperatureConverter.convert(value, UnitOfTemperature.CELSIUS, self._unit()), 1)

    def _schedule_meta(self, name_or_id: str | None) -> dict[str, Any]:
        """Find a schedule by name or id; default is the one the thermostat runs."""
        schedules = self.coordinator.data.schedules
        if not name_or_id:
            name_or_id = self.thermostat.schedule_data.get("scheduleId")
            if not name_or_id:
                raise ServiceValidationError("the thermostat has no active schedule; pass `schedule`")
        matches = [s for s in schedules if s.get("id") == name_or_id] or [
            s
            for s in schedules
            if (s.get("name") or "").lower() == name_or_id.lower()
            and s.get("targetThermostatType") == self.thermostat.thermostat_type
        ]
        if len(matches) != 1:
            names = sorted({s.get("name") for s in schedules})
            raise ServiceValidationError(
                f"schedule {name_or_id!r} {'is ambiguous' if matches else 'not found'}; use its id. Known: {names}"
            )
        return matches[0]

    async def async_get_schedule(self, schedule: str | None = None) -> ServiceResponse:
        try:
            sched = await self.coordinator.client.get_schedule(self._schedule_meta(schedule))
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        out = sched.as_dict()
        for periods in out["days"].values():
            for p in periods:
                p["temperature"] = self._from_c(p["temperature"])
        out["unit"] = self._unit()
        out["active"] = sched.id == self.thermostat.schedule_data.get("scheduleId")
        return out

    async def async_set_schedule(self, days: dict[str, list[dict[str, Any]]], schedule: str | None = None) -> None:
        """Replace the periods of the given days (others unchanged). Temperatures in HA's unit."""
        new_days: dict[int, list[Period]] = {}
        try:
            for key, periods in days.items():
                if not periods:
                    raise ValueError(f"{key}: give at least one period")
                idxs = _DAY_GROUPS.get(key.strip().lower()) or [parse_day(key)]
                for idx in idxs:
                    new_days[idx] = [
                        Period(start=p["start"], end=p["end"], temperature=self._checked_c(p["temperature"]))
                        for p in periods
                    ]
            meta = self._schedule_meta(schedule)
            if (meta.get("defaultScheduleType") or "None") != "None":
                raise ValueError(
                    f"{meta.get('name')!r} is a built-in Nuheat template and can't be edited; copy it with "
                    "create_schedule (copy_from, activate) and edit the copy"
                )
            sched = await self.coordinator.client.get_schedule(meta)
            sched.replace_days(new_days)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        await self._run(self.coordinator.client.save_schedule(sched))

    async def async_create_schedule(self, name: str, copy_from: str | None = None, activate: bool = False) -> None:
        client = self.coordinator.client
        if activate and not copy_from:
            raise ServiceValidationError("a new schedule is empty; give copy_from to activate it straight away")
        # Resolve the source before creating anything, so a bad name leaves no stray schedule.
        src_meta = self._schedule_meta(copy_from) if copy_from else None

        async def _do() -> None:
            src = await client.get_schedule(src_meta) if src_meta else None
            new_id = await client.create_schedule(name, self.thermostat.thermostat_type)
            if src:
                metas = await client.list_schedules()
                meta = next((m for m in metas if m.get("id") == new_id), {"id": new_id, "name": name})
                copy = Schedule.from_api(meta, {})
                copy.base_temperature = src.base_temperature
                copy.days = {i: list(p) for i, p in src.days.items()}
                await client.save_schedule(copy)
            if activate and src:
                await client.assign_schedule(new_id, self._tid)

        await self._run(_do())
        await self.coordinator.async_request_refresh()

    async def async_delete_schedule(self, schedule: str) -> None:
        """Delete a schedule. Refuses built-in templates and any schedule a thermostat is running."""
        meta = self._schedule_meta(schedule)
        if (meta.get("defaultScheduleType") or "None") != "None":
            raise ServiceValidationError(f"{meta.get('name')!r} is a built-in Nuheat template and can't be deleted")
        # Check live, not the up-to-60 s old cache: a schedule activated moments ago must not be deleted.
        client = self.coordinator.client
        in_use = []
        try:
            for t in self.coordinator.data.thermostats.values():
                control = await client.get_control(t.id)
                if (control.get("scheduleData") or {}).get("scheduleId") == meta.get("id"):
                    in_use.append(t.name)
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        if in_use:
            raise ServiceValidationError(
                f"{meta.get('name')!r} is the active schedule on {', '.join(in_use)}; switch to another one first"
            )
        await self._run(self.coordinator.client.delete_schedule(meta["id"]))
        await self.coordinator.async_request_refresh()
