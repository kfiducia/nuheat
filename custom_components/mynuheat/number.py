"""Floor load (the heating mat's wattage), used by the thermostat for energy reporting."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NuheatError
from .coordinator import NuheatConfigEntry
from .entity import NuheatEntity
from .model import FLOOR_LOAD_MAX_W

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(NuheatFloorLoad(coordinator, tid) for tid in coordinator.data.thermostats)


class NuheatFloorLoad(NuheatEntity, NumberEntity):
    _attr_translation_key = "floor_load"
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = FLOOR_LOAD_MAX_W
    _attr_native_step = 1

    def __init__(self, coordinator, thermostat_id: str) -> None:
        super().__init__(coordinator, thermostat_id, "floor_load")

    @property
    def native_value(self) -> float | None:
        return self.thermostat.heating_settings.get("floorLoad")

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.client.set_heating_settings(
                self._tid, self.thermostat.heating_settings, floor_load=int(value)
            )
        except NuheatError as err:
            raise HomeAssistantError(f"Nuheat: {err}") from err
        self.coordinator.async_refresh_after_write()
