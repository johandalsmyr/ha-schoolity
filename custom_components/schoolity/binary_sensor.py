"""Binär sensor: risk att inte nå målen."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .const import DOMAIN
from .entity import SchoolityEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([GoalRisk(hass.data[DOMAIN][entry.entry_id])])


class GoalRisk(SchoolityEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, c):
        super().__init__(c, "goal_risk", "Risk att inte nå målen")

    @property
    def is_on(self):
        return bool(self.coordinator.data["goal_risk"])
