from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SchoolityCoordinator


class SchoolityEntity(CoordinatorEntity[SchoolityCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: SchoolityCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        sid = coordinator.data.get("student_id") or coordinator.entry.entry_id
        self._attr_unique_id = f"{sid}_{key}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sid)},
            name=f"Schoolity {coordinator.data.get('student_name') or sid}",
            manufacturer="Schoolity",
            model=coordinator.data.get("school") or "Elev",
        )
