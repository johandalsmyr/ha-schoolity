"""Hämtar data från Schoolity med jämna mellanrum."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, SchoolityClient, SchoolityError
from .const import DOMAIN, EVENT_NEW_ASSIGNMENT, EVENT_NEW_MESSAGE, SCAN_MINUTES
from .gwt import GwtError

_LOGGER = logging.getLogger(__name__)


class SchoolityCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SchoolityClient) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(minutes=SCAN_MINUTES))
        self.client = client
        self.entry = entry
        self._seen: set[str] | None = None
        self._seen_assignments: set[tuple] | None = None

    async def _async_update_data(self) -> dict:
        try:
            data = await self.client.fetch()
        except AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (SchoolityError, GwtError) as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # tolkningsfel m.m. -> syns i loggen
            _LOGGER.exception("Oväntat fel vid hämtning från Schoolity")
            raise UpdateFailed(f"Oväntat fel: {err}") from err

        ids = {m["id"] for m in data["messages"]}
        if self._seen is not None:
            for m in data["messages"]:
                if m["id"] not in self._seen:
                    self.hass.bus.async_fire(EVENT_NEW_MESSAGE, {
                        "student": data["student_name"], "title": m["title"],
                        "author": m["author"], "text": m["text"],
                    })
        self._seen = (self._seen or set()) | ids

        keys = {(a["title"], a["created"]) for a in data["assignments"]}
        if self._seen_assignments is not None:
            for a in data["assignments"]:
                if (a["title"], a["created"]) not in self._seen_assignments:
                    self.hass.bus.async_fire(EVENT_NEW_ASSIGNMENT, {
                        "student": data["student_name"], "subject": a["subject"],
                        "title": a["title"], "description": a["description"],
                        "due": a["due"].isoformat() if a["due"] else None,
                    })
        self._seen_assignments = (self._seen_assignments or set()) | keys
        return data
