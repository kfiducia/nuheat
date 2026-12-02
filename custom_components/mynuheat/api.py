"""Async client for the Nuheat mobile-app cloud API (no Home Assistant imports).

Authentication mirrors the app: an OAuth2 *password* grant against the Nuheat identity
server with the app's public client id, then refresh-token grants. Access tokens last an
hour; the client refreshes them itself and falls back to the password grant if the
refresh token is rejected.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import API_URL, CLIENT_ID, IDENTITY_URL, SCOPES
from .model import SCHEDULE_TYPE_USER, THERMOSTAT_TYPE_IDS, Schedule, heating_settings_payload

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=30)
# ModeAction values the app sends to PUT /thermostats/{id}/mode
_MODE_HOLD = 3
_MODE_RESUME = 4
_NO_TIMESTAMP = "0001-01-01T00:00:00"


class NuheatError(Exception):
    """Base error."""


class NuheatAuthError(NuheatError):
    """Credentials rejected; the user has to sign in again."""


class NuheatApiError(NuheatError):
    """The API returned an error or an unexpected response."""


class NuheatAppClient:
    """Minimal client for the endpoints the integration uses."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str | None,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
        *,
        api_url: str = API_URL,
        identity_url: str = IDENTITY_URL,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._api_url = api_url.rstrip("/")
        self._identity_url = identity_url.rstrip("/")
        self._access_token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- auth
    async def login(self) -> None:
        """Password grant. Raises NuheatAuthError if the credentials are wrong."""
        if not self._password:
            raise NuheatAuthError("no password stored; sign in again")
        await self._token_request({"grant_type": "password", "username": self._username, "password": self._password})

    async def _token_request(self, form: dict[str, str]) -> None:
        data = {**form, "client_id": CLIENT_ID, "scope": SCOPES}
        try:
            async with self._session.post(f"{self._identity_url}/connect/token", data=data, timeout=_TIMEOUT) as resp:
                text = await resp.text()
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NuheatApiError(f"token request failed: {err}") from err
        try:
            body = json.loads(text) if text else {}
        except ValueError:
            body = {}
        error = body.get("error") if isinstance(body, dict) else None
        # Only a rejected grant/client means "sign in again"; other 4xx (e.g. invalid_scope) is our bug,
        # and must not send the user into a reauth loop.
        if status in (400, 401) and error in ("invalid_grant", "invalid_client", "unauthorized_client"):
            raise NuheatAuthError(error)
        if status != 200 or not isinstance(body, dict) or "access_token" not in body:
            raise NuheatApiError(f"token endpoint returned {status} {error or ''}".strip())
        self._access_token = body["access_token"]
        self._expires_at = time.monotonic() + float(body.get("expires_in", 3600)) - 60
        new_refresh = body.get("refresh_token")
        if new_refresh and new_refresh != self._refresh_token:
            self._refresh_token = new_refresh
            if self._on_refresh_token:
                self._on_refresh_token(new_refresh)

    async def _ensure_token(self, force: bool = False) -> str:
        async with self._lock:
            if not force and self._access_token and time.monotonic() < self._expires_at:
                return self._access_token
            if self._refresh_token:
                try:
                    await self._token_request({"grant_type": "refresh_token", "refresh_token": self._refresh_token})
                    return self._access_token  # type: ignore[return-value]
                except NuheatAuthError:
                    _LOGGER.debug("refresh token rejected, falling back to password grant")
                    self._refresh_token = None
            await self.login()
            return self._access_token  # type: ignore[return-value]

    # ---------------------------------------------------------------- transport
    async def _request(self, method: str, path: str, payload: Any = None, _retry: bool = True) -> Any:
        token = await self._ensure_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            async with self._session.request(
                method, f"{self._api_url}{path}", json=payload, headers=headers, timeout=_TIMEOUT
            ) as resp:
                if resp.status == 401 and _retry:
                    await self._ensure_token(force=True)
                    return await self._request(method, path, payload, _retry=False)
                if resp.status == 401:
                    raise NuheatAuthError("API rejected the access token")
                text = await resp.text()
                if resp.status >= 400:
                    raise NuheatApiError(f"{method} {path} returned {resp.status}")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NuheatApiError(f"{method} {path} failed: {err}") from err
        if not text:
            return None
        try:
            body = json.loads(text)
        except ValueError as err:
            raise NuheatApiError(f"{method} {path}: invalid JSON") from err
        status = (body or {}).get("status", {}) if isinstance(body, dict) else {}
        if status and status.get("code") not in (None, "OK"):
            raise NuheatApiError(f"{method} {path}: {status.get('code')}")
        return body

    async def _data(self, method: str, path: str, payload: Any = None) -> Any:
        body = await self._request(method, path, payload)
        return body.get("data") if isinstance(body, dict) else None

    # ---------------------------------------------------------------- reads
    async def get_user(self) -> dict[str, Any]:
        return await self._data("GET", "/user") or {}

    async def get_thermostats(self) -> list[dict[str, Any]]:
        """``[{id, buildingId, serialNumber, thermostatType, ...}]``."""
        data = await self._data("GET", "/thermostats/infos") or {}
        return list(data.get("items") or [])

    async def get_thermostat(self, thermostat_id: str) -> dict[str, Any]:
        """Full detail: name, settings, readouts (floor/room temperature), mode, schedule."""
        return await self._data("GET", f"/thermostats/{thermostat_id}") or {}

    async def get_control(self, thermostat_id: str) -> dict[str, Any]:
        """Live state: temperatures, setpoint, mode, scheduleData, isHeatRelayActive."""
        return await self._data("GET", f"/thermostats/{thermostat_id}/control") or {}

    async def get_overview(self, building_id: str) -> list[dict[str, Any]]:
        """Per-thermostat ``status`` (OnSchedule / Timer / Infinity / Standby)."""
        body = await self._request("GET", f"/buildings/{building_id}/overview/items?pageNumber=0&pageSize=100")
        return list((body or {}).get("data") or [])

    async def list_schedules(self) -> list[dict[str, Any]]:
        return list(await self._data("GET", "/schedules") or [])

    async def get_schedule(self, meta: dict[str, Any]) -> Schedule:
        detail = await self._data("GET", f"/schedules/{meta['id']}") or {}
        try:
            return Schedule.from_api(meta, detail)
        except (KeyError, TypeError, ValueError) as err:
            raise NuheatApiError(f"unexpected schedule data: {err}") from err

    # ---------------------------------------------------------------- writes
    async def save_schedule(self, schedule: Schedule) -> None:
        await self._request("PUT", "/schedules", schedule.to_api())

    async def create_schedule(self, name: str, thermostat_type: str = "Signature") -> str:
        data = await self._data(
            "POST",
            "/schedules",
            {
                "Name": name,
                "ScheduleType": SCHEDULE_TYPE_USER,
                "TargetThermostatType": THERMOSTAT_TYPE_IDS.get(thermostat_type, 2),
                "UsePreset": False,
                "BaseTemperature": None,
            },
        )
        if not data or "scheduleId" not in data:
            raise NuheatApiError("create schedule: no scheduleId in response")
        return data["scheduleId"]

    async def assign_schedule(self, schedule_id: str, thermostat_id: str) -> None:
        """Make ``schedule_id`` the schedule the thermostat runs."""
        await self._request("PUT", f"/schedules/{schedule_id}/thermostat/{thermostat_id}")

    async def set_hold(
        self,
        thermostat_id: str,
        setpoint_c: float,
        *,
        until: datetime | None = None,
        permanent: bool = False,
    ) -> None:
        """Hold ``setpoint_c``: permanently, until ``until``, or (neither) until the next scheduled event."""
        end = None
        if until is not None and not permanent:
            end = until.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        await self._request(
            "PUT",
            f"/thermostats/{thermostat_id}/mode",
            {
                "ModeAction": _MODE_HOLD,
                "Setpoint": round(float(setpoint_c), 2),
                "HoldUntilEndTime": end,
                "HoldIsPermanent": bool(permanent),
                "ChangeTimestamp": _NO_TIMESTAMP,
            },
        )

    async def resume_schedule(self, thermostat_id: str) -> None:
        await self._request(
            "PUT",
            f"/thermostats/{thermostat_id}/mode",
            {
                "ModeAction": _MODE_RESUME,
                "Setpoint": None,
                "HoldUntilEndTime": None,
                "HoldIsPermanent": None,
                "ChangeTimestamp": _NO_TIMESTAMP,
            },
        )

    async def set_standby(self, thermostat_id: str, standby: bool) -> None:
        await self._request("PUT", f"/thermostats/{thermostat_id}/standby/{'True' if standby else 'False'}")

    async def set_heating_settings(self, thermostat_id: str, current: dict[str, Any], **changes: Any) -> None:
        """Change floor load / adaptive heating / open-window detection (see ``heating_settings_payload``)."""
        try:
            payload = heating_settings_payload(current, **changes)
        except ValueError as err:
            raise NuheatApiError(str(err)) from err
        await self._request("PUT", f"/thermostats/{thermostat_id}/settings/heating", payload)

    async def delete_schedule(self, schedule_id: str) -> None:
        await self._request("DELETE", f"/schedules/{schedule_id}")
