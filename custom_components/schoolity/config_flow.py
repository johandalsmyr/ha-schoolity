"""Config flow för Schoolity."""
from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AuthError, SchoolityClient
from .const import CONF_STUDENT_ID, DOMAIN

_LOGGER = logging.getLogger(__name__)

SCHEMA = vol.Schema({
    vol.Required(CONF_EMAIL): str,
    vol.Required(CONF_PASSWORD): str,
    vol.Optional(CONF_STUDENT_ID, default=""): str,
})


class SchoolityConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_EMAIL].lower())
            if self.source != config_entries.SOURCE_REAUTH:
                self._abort_if_unique_id_configured()
            session = async_create_clientsession(self.hass, cookie_jar=aiohttp.CookieJar())
            client = SchoolityClient(session, user_input[CONF_EMAIL], user_input[CONF_PASSWORD],
                                     user_input.get(CONF_STUDENT_ID))
            try:
                await client.login()
            except AuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Kunde inte logga in i Schoolity")
                errors["base"] = "cannot_connect"
            else:
                data = dict(user_input)
                data[CONF_STUDENT_ID] = client.student_id or ""
                if self.source == config_entries.SOURCE_REAUTH:
                    return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
                title = f"Schoolity {client.student_name or client.student_id or ''}".strip()
                return self.async_create_entry(title=title, data=data)
        return self.async_show_form(step_id="user", data_schema=SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_user()
