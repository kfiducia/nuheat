"""Heating-settings switches: adaptive heating (pre-heat to hit the schedule) and open-window detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NuheatError
from .coordinator import NuheatConfigEntry
from .entity import NuheatEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class NuheatSwitchDescription(SwitchEntityDescription):
    setting: str  # key in thermostatHeatingSettings
    change: str  # keyword for heating_settings_payload


SWITCHES = (
    NuheatSwitchDescription(
        key="adaptive_heating",
        translation_key="adaptive_heating",
        entity_category=EntityCategory.CONFIG,
        setting="isAdaptiveHeatingEnabled",
        change="adaptive_heating",
    ),
    NuheatSwitchDescription(
        key="open_window_detection",
        translation_key="open_window_detection",
        entity_category=EntityCategory.CONFIG,
        setting="isOpenWindowDetectionEnabled",
        change="open_window_detection",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        NuheatSettingSwitch(coordinator, tid, desc) for tid in coordinator.data.thermostats for desc in SWITCHES
    )


class NuheatSettingSwitch(NuheatEntity, SwitchEntity):
    entity_description: NuheatSwitchDescription

    def __init__(self, coordinator, thermostat_id: str, description: NuheatSwitchDescription) -> None:
        super().__init__(coordinator, thermostat_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        value = self.thermostat.heating_settings.get(self.entity_description.setting)
        return None if value is None else bool(value)

    async def _set(self, on: bool) -> None:
        try:
            await self.coordinator.client.set_heating_settings(
                self._tid, self.thermostat.heating_settings, **{self.entity_description.change: on}
            )
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        self.coordinator.async_refresh_after_write()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
