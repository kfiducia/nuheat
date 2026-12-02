"""Select the schedule a thermostat runs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NuheatError
from .coordinator import NuheatConfigEntry
from .entity import NuheatEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(NuheatScheduleSelect(coordinator, tid) for tid in coordinator.data.thermostats)


class NuheatScheduleSelect(NuheatEntity, SelectEntity):
    _attr_translation_key = "active_schedule"

    def __init__(self, coordinator, thermostat_id: str) -> None:
        super().__init__(coordinator, thermostat_id, "active_schedule")

    def _labelled(self) -> dict[str, dict[str, Any]]:
        """Label -> schedule meta, for schedules that fit this thermostat type.

        Duplicate names (e.g. several "Default Schedule") get a short id suffix.
        """
        fits = [
            s
            for s in self.coordinator.data.schedules
            if s.get("targetThermostatType") == self.thermostat.thermostat_type
        ]
        counts: dict[str, int] = {}
        for s in fits:
            counts[s.get("name") or ""] = counts.get(s.get("name") or "", 0) + 1
        return {
            (s.get("name") or s["id"]) if counts[s.get("name") or ""] == 1 else f"{s.get('name')} ({s['id'][:8]})": s
            for s in fits
        }

    @property
    def options(self) -> list[str]:
        return sorted(self._labelled())

    @property
    def current_option(self) -> str | None:
        active = self.thermostat.schedule_data.get("scheduleId")
        return next((label for label, s in self._labelled().items() if s["id"] == active), None)

    async def async_select_option(self, option: str) -> None:
        meta = self._labelled().get(option)
        if meta is None:
            raise ServiceValidationError(f"unknown schedule {option!r}")
        try:
            await self.coordinator.client.assign_schedule(meta["id"], self._tid)
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        self.coordinator.async_refresh_after_write()
