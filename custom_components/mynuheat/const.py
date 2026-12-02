"""Constants for the Nuheat (app API) integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "mynuheat"

IDENTITY_URL: Final = "https://identity.nam.mynuheat.com"
API_URL: Final = "https://user-api.nam.mynuheat.com"
# The Nuheat mobile app's public OAuth client (no secret) and the scopes it requests.
CLIENT_ID: Final = "mobile_app_client"
SCOPES: Final = "openid offline_access role ugw.users ugw.profile ugw.buildings ugw.zones ugw.thermostats ugw.schedules"

CONF_REFRESH_TOKEN: Final = "refresh_token"

# Sanity bounds for any setpoint we send (°C). The thermostat reports 5-70 °C as its
# possible range, but a heated floor above ~40 °C (104 °F) is never intended; this
# catches unit mix-ups (e.g. °F values sent from a metric Home Assistant).
SAFE_MIN_C: Final = 5.0
SAFE_MAX_C: Final = 40.0

UPDATE_INTERVAL: Final = timedelta(seconds=60)
# Reads lag writes by a few seconds; re-read this long after a command.
REFRESH_AFTER_WRITE: Final = 4.0

PRESET_RUN_SCHEDULE: Final = "run_schedule"
PRESET_TEMPORARY_HOLD: Final = "temporary_hold"
PRESET_PERMANENT_HOLD: Final = "permanent_hold"
PRESET_MODES: Final = [PRESET_RUN_SCHEDULE, PRESET_TEMPORARY_HOLD, PRESET_PERMANENT_HOLD]

ATTR_SCHEDULE: Final = "schedule"
ATTR_DAYS: Final = "days"
ATTR_NAME: Final = "name"
ATTR_COPY_FROM: Final = "copy_from"
ATTR_ACTIVATE: Final = "activate"
ATTR_DURATION: Final = "duration"
