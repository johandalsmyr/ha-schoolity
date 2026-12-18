"""Sensorer för Schoolity."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, GOAL_OK

MSG_MAX = 30
MSG_TEXT_MAX = 3000
from .entity import SchoolityEntity
from .gwt import WEEKDAYS


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([MessagesSensor(c), GoalsSensor(c), AssignmentsSensor(c),
                        MenuTodaySensor(c)])


class MessagesSensor(SchoolityEntity, SensorEntity):
    _attr_icon = "mdi:email-outline"
    _attr_native_unit_of_measurement = "st"
    # listan blir stor (upp till 30 x 3000 tecken) – spara den inte i historiken
    _unrecorded_attributes = frozenset({"meddelanden"})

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
                {"rubrik": m["title"], "avsandare": m["author"], "text": m["text"][:MSG_TEXT_MAX]}
                for m in msgs[:MSG_MAX]
            ],
        }


def _course_line(e) -> str:
    """t.ex. 'Når målen · åk 6 HT: C'."""
    text = e["evaluation"] or "–"
    if e.get("grade"):
        text += f" · {e['grade_term']}: {e['grade']}"
    return text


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
            # per_kurs innehåller bara prognosen, så att automationer som jämför
            # med "Når målen" fortsätter fungera; betyget ligger i egna attribut.
            "per_kurs": {e["course"]: e["evaluation"] or "–" for e in d["evaluations"]},
            "per_kurs_med_betyg": {e["course"]: _course_line(e) for e in d["evaluations"]},
            "betyg": {e["course"]: e["grade"] for e in d["evaluations"] if e.get("grade")},
            "betyg_termin": next((e["grade_term"] for e in d["evaluations"] if e.get("grade_term")), None),
            "betyg_alla_terminer": {e["course"]: e["grades"] for e in d["evaluations"] if e.get("grades")},
        }


def _local(dt):
    return dt_util.as_local(dt) if dt else None


class AssignmentsSensor(SchoolityEntity, SensorEntity):
    """Antal kommande uppgifter (prov, läxor) med förfallodatum från idag."""

    _attr_icon = "mdi:clipboard-text-clock-outline"
    _attr_native_unit_of_measurement = "st"

    def __init__(self, c):
        super().__init__(c, "assignments", "Kommande uppgifter")

    def _upcoming(self):
        today = dt_util.start_of_local_day()
        return [a for a in self.coordinator.data.get("assignments", [])
                if a["due"] and _local(a["due"]) >= today]

    @property
    def native_value(self):
        return len(self._upcoming())

    @property
    def extra_state_attributes(self):
        def fmt(a):
            return {"amne": a["subject"], "titel": a["title"],
                    "datum": _local(a["due"]).isoformat() if a["due"] else None,
                    "beskrivning": a["description"][:400]}
        up = self._upcoming()
        past = [a for a in self.coordinator.data.get("assignments", []) if a not in up]
        nxt = up[0] if up else None
        return {
            "nasta_titel": nxt["title"] if nxt else None,
            "nasta_amne": nxt["subject"] if nxt else None,
            "nasta_datum": _local(nxt["due"]).isoformat() if nxt else None,
            "kommande": [fmt(a) for a in up[:15]],
            "senaste": [fmt(a) for a in past[-5:][::-1]],
        }


class MenuTodaySensor(SchoolityEntity, SensorEntity):
    """Dagens lunch enligt skolans matsedel i Schoolity."""

    _attr_icon = "mdi:silverware-fork-knife"

    def __init__(self, c):
        super().__init__(c, "menu_today", "Lunch idag")

    def _today(self):
        menu = self.coordinator.data.get("menu") or {}
        if menu.get("week") and menu["week"] != dt_util.now().isocalendar().week:
            return None  # matsedeln gäller en annan vecka
        day = WEEKDAYS[dt_util.now().weekday()]
        return next((d for d in menu.get("days", []) if d["day"] == day), None)

    @property
    def native_value(self):
        d = self._today()
        if not d or not d["dishes"]:
            return None
        return " / ".join(d["dishes"])[:255]

    @property
    def extra_state_attributes(self):
        menu = self.coordinator.data.get("menu") or {}
        return {
            "vecka": menu.get("week"),
            "veckans_matsedel": {d["day"]: d["dishes"] for d in menu.get("days", [])},
        }
