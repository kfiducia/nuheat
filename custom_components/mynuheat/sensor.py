"""Temperature and next-schedule-event sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NuheatConfigEntry, ThermostatData
from .entity import NuheatEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NuheatSensorDescription(SensorEntityDescription):
    value: Callable[[ThermostatData], Any]
    attrs: Callable[[ThermostatData], dict[str, Any]] | None = None


SENSORS = (
    NuheatSensorDescription(
        key="floor_temperature",
        translation_key="floor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value=lambda t: t.readouts.get("floorTemperature"),
    ),
    NuheatSensorDescription(
        key="room_temperature",
        translation_key="room_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value=lambda t: t.readouts.get("roomTemperature"),
    ),
    NuheatSensorDescription(
        key="next_scheduled_temperature",
        translation_key="next_scheduled_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value=lambda t: t.schedule_data.get("nextEventSetPoint"),
        attrs=lambda t: {
            "day": t.schedule_data.get("nextEventDayOfWeek"),
            "time": (t.schedule_data.get("nextEventStartTime") or "")[:5] or None,
            "schedule_name": t.schedule_data.get("scheduleName"),
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: NuheatConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(NuheatSensor(coordinator, tid, desc) for tid in coordinator.data.thermostats for desc in SENSORS)


class NuheatSensor(NuheatEntity, SensorEntity):
    entity_description: NuheatSensorDescription

    def __init__(self, coordinator, thermostat_id: str, description: NuheatSensorDescription) -> None:
        super().__init__(coordinator, thermostat_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.thermostat)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.entity_description.attrs(self.thermostat) if self.entity_description.attrs else None
