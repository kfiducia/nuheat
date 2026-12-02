"""Config flow: sign in with the Nuheat app account (email + password)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NuheatApiError, NuheatAppClient, NuheatAuthError
from .const import CONF_REFRESH_TOKEN, DOMAIN

USER_SCHEMA = vol.Schema({vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): str})
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


class NuheatAppConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _try_login(self, username: str, password: str) -> tuple[dict[str, str], dict[str, Any]]:
        """Return (errors, data-to-store)."""
        tokens: dict[str, str] = {}
        client = NuheatAppClient(
            async_get_clientsession(self.hass), username, password, on_refresh_token=lambda t: tokens.update(rt=t)
        )
        try:
            await client.login()
            user = await client.get_user()
        except NuheatAuthError:
            return {"base": "invalid_auth"}, {}
        except NuheatApiError:
            return {"base": "cannot_connect"}, {}
        return {}, {
            "user_id": user.get("userId") or username.lower(),
            CONF_USERNAME: username,
            CONF_PASSWORD: password,
            CONF_REFRESH_TOKEN: tokens.get("rt"),
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, data = await self._try_login(user_input[CONF_USERNAME].strip(), user_input[CONF_PASSWORD])
            if not errors:
                await self.async_set_unique_id(data.pop("user_id"))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=data[CONF_USERNAME], data=data)
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, data = await self._try_login(entry.data[CONF_USERNAME], user_input[CONF_PASSWORD])
            if not errors:
                data.pop("user_id")
                return self.async_update_reload_and_abort(entry, data={**entry.data, **data})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
        )
