"""Heating and connectivity binary sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NuheatConfigEntry
from .entity import NuheatEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = []
    for tid in coordinator.data.thermostats:
        entities += [NuheatHeating(coordinator, tid), NuheatOnline(coordinator, tid)]
    async_add_entities(entities)


class NuheatHeating(NuheatEntity, BinarySensorEntity):
    """On while the heating relay is energised (the floor is actively heating)."""

    _attr_device_class = BinarySensorDeviceClass.HEAT
    _attr_translation_key = "heating"

    def __init__(self, coordinator, thermostat_id: str) -> None:
        super().__init__(coordinator, thermostat_id, "heating")

    @property
    def is_on(self) -> bool | None:
        return self.thermostat.control.get("isHeatRelayActive")


class NuheatOnline(NuheatEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, thermostat_id: str) -> None:
        super().__init__(coordinator, thermostat_id, "online")

    @property
    def available(self) -> bool:
        # Stay available so "offline" can be shown.
        return self.coordinator.last_update_success and self._tid in self.coordinator.data.thermostats

    @property
    def is_on(self) -> bool | None:
        return self.thermostat.control.get("isOnline")
