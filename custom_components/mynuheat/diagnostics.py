"""Diagnostics (credentials, tokens and personal details redacted)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_REFRESH_TOKEN
from .coordinator import NuheatConfigEntry

TO_REDACT = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_REFRESH_TOKEN,
    "userId",
    "email",
    "serialNumber",
    "serial",
    "building_id",
    "buildingId",
    "ssid",
    "macWifi",
    "macBle",
    "ipv4",
    "ipv6",
    "defaultGateway",
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: NuheatConfigEntry) -> dict[str, Any]:
    data = entry.runtime_data.data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "thermostats": async_redact_data({k: asdict(v) for k, v in data.thermostats.items()}, TO_REDACT),
        "schedules": data.schedules,
    }
