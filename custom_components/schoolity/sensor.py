"""Sensorer för Schoolity."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity

from .const import DOMAIN, GOAL_OK
from .entity import SchoolityEntity


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([MessagesSensor(c), GoalsSensor(c)])


class MessagesSensor(SchoolityEntity, SensorEntity):
    _attr_icon = "mdi:email-outline"
    _attr_native_unit_of_measurement = "st"

    def __init__(self, c):
        super().__init__(c, "messages", "Meddelanden")

    @property
    def native_value(self):
        return len(self.coordinator.data["messages"])

    @property
    def extra_state_attributes(self):
        msgs = self.coordinator.data["messages"]
        return {
            "senaste_rubrik": msgs[0]["title"] if msgs else None,
            "senaste_avsandare": msgs[0]["author"] if msgs else None,
            "meddelanden": [
                {"rubrik": m["title"], "avsandare": m["author"], "text": m["text"][:600]}
                for m in msgs[:10]
            ],
        }


class GoalsSensor(SchoolityEntity, SensorEntity):
    _attr_icon = "mdi:school"

    def __init__(self, c):
        super().__init__(c, "goals", "Prognos")

    @property
    def native_value(self):
        d = self.coordinator.data
        if not d["evaluated"]:
            return "Ingen prognos"
        if not d["goal_risk"]:
            return GOAL_OK
        return f"Risk i {len(d['goal_risk'])} ämnen"

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        return {
            "nar_malen": d["goal_ok"],
            "bedomda_amnen": d["evaluated"],
            "ej_bedomda": len(d["evaluations"]) - d["evaluated"],
            "risk": [{"kurs": e["course"], "prognos": e["evaluation"]} for e in d["goal_risk"]],
            "per_kurs": {e["course"]: e["evaluation"] or "–" for e in d["evaluations"]},
        }
