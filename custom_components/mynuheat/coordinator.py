"""Polling coordinator for the Nuheat (app API) integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import NuheatApiError, NuheatAppClient, NuheatAuthError
from .const import DOMAIN, REFRESH_AFTER_WRITE, UPDATE_INTERVAL
from .model import ThermostatState, state_from

_LOGGER = logging.getLogger(__name__)

type NuheatConfigEntry = ConfigEntry[NuheatCoordinator]

# heating_settings_payload keyword -> key in thermostatHeatingSettings
_HEATING_KEYS = {
    "floor_load": "floorLoad",
    "adaptive_heating": "isAdaptiveHeatingEnabled",
    "open_window_detection": "isOpenWindowDetectionEnabled",
}


@dataclass
class ThermostatData:
    """Everything the entities need for one thermostat."""

    id: str
    serial: str
    thermostat_type: str
    building_id: str
    detail: dict[str, Any] = field(default_factory=dict)
    control: dict[str, Any] = field(default_factory=dict)
    status: str | None = None

    @property
    def name(self) -> str:
        return self.detail.get("name") or self.control.get("name") or f"Nuheat {self.serial}"

    @property
    def state(self) -> ThermostatState:
        return state_from(self.status, self.control.get("mode"))

    @property
    def schedule_data(self) -> dict[str, Any]:
        return self.control.get("scheduleData") or {}

    @property
    def readouts(self) -> dict[str, Any]:
        return self.detail.get("thermostatReadouts") or {}

    @property
    def heating_settings(self) -> dict[str, Any]:
        return self.detail.get("thermostatHeatingSettings") or {}


@dataclass
class NuheatData:
    thermostats: dict[str, ThermostatData]
    schedules: list[dict[str, Any]]


class NuheatCoordinator(DataUpdateCoordinator[NuheatData]):
    """Polls thermostats, their live state, and the account's schedules."""

    config_entry: NuheatConfigEntry

    def __init__(self, hass: HomeAssistant, entry: NuheatConfigEntry, client: NuheatAppClient) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=UPDATE_INTERVAL, config_entry=entry)
        self.client = client
        self._cancel_delayed: Any = None
        self._settings_lock = asyncio.Lock()

    async def _async_update_data(self) -> NuheatData:
        try:
            infos = await self.client.get_thermostats()
            thermostats: dict[str, ThermostatData] = {}
            statuses: dict[str, str] = {}
            for building_id in {i.get("buildingId") for i in infos if i.get("buildingId")}:
                for item in await self.client.get_overview(building_id):
                    for info in item.get("thermostatInfo") or []:
                        statuses[info.get("id")] = item.get("status")
            for info in infos:
                tid = info["id"]
                thermostats[tid] = ThermostatData(
                    id=tid,
                    serial=str(info.get("serialNumber", tid)),
                    thermostat_type=info.get("thermostatType") or "Signature",
                    building_id=info.get("buildingId", ""),
                    detail=await self.client.get_thermostat(tid),
                    control=await self.client.get_control(tid),
                    status=statuses.get(tid),
                )
            schedules = await self.client.list_schedules()
        except NuheatAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except NuheatApiError as err:
            raise UpdateFailed(str(err)) from err
        return NuheatData(thermostats=thermostats, schedules=schedules)

    async def async_shutdown(self) -> None:
        if self._cancel_delayed:
            self._cancel_delayed()
            self._cancel_delayed = None
        await super().async_shutdown()

    async def async_set_heating(self, thermostat_id: str, **changes: Any) -> None:
        """Write heating settings, then update the cached copy straight away.

        The endpoint takes the whole settings group, built from the cache. Without the
        lock and the cache update, a second change within the read lag would re-send
        the first one's old value and undo it.
        """
        async with self._settings_lock:
            thermostat = self.data.thermostats[thermostat_id]
            current = thermostat.heating_settings
            await self.client.set_heating_settings(thermostat_id, current, **changes)
            merged = dict(current)
            for change, key in _HEATING_KEYS.items():
                if changes.get(change) is not None:
                    merged[key] = changes[change]
            thermostat.detail["thermostatHeatingSettings"] = merged
            self.async_set_updated_data(self.data)
        self.async_refresh_after_write()

    @callback
    def async_refresh_after_write(self) -> None:
        """Reads lag writes by a few seconds: refresh shortly after a command."""
        if self._cancel_delayed:
            self._cancel_delayed()

        async def _refresh(_now: Any) -> None:
            self._cancel_delayed = None
            await self.async_request_refresh()

        self._cancel_delayed = async_call_later(self.hass, REFRESH_AFTER_WRITE, _refresh)
