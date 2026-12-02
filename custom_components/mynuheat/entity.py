"""Base entity for Nuheat (app API) thermostats."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NuheatCoordinator, ThermostatData


class NuheatEntity(CoordinatorEntity[NuheatCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: NuheatCoordinator, thermostat_id: str, key: str | None) -> None:
        super().__init__(coordinator)
        self._tid = thermostat_id
        t = self.thermostat
        self._attr_unique_id = f"{t.serial}_{key}" if key else t.serial
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, t.serial)},
            name=t.name,
            manufacturer="nVent Nuheat",
            model=t.thermostat_type,
            serial_number=t.serial,
            sw_version=t.readouts.get("softwareVersionNumber"),
        )

    @property
    def thermostat(self) -> ThermostatData:
        return self.coordinator.data.thermostats[self._tid]

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._tid in self.coordinator.data.thermostats
            and self.thermostat.control.get("isOnline", True) is not False
        )
