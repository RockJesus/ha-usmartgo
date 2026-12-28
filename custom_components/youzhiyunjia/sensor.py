"""传感器平台：门锁用户数等纯本地派生指标（数据来自已实证接口）。"""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiwikCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = coordinator.data.get("devices", {})
    locks = [d for d in devices.values() if d.get("type") == "LOCK"]
    async_add_entities(KiwikUserCountSensor(coordinator, d["did"]) for d in locks)


class KiwikUserCountSensor(CoordinatorEntity, SensorEntity):
    """门锁已登记用户数量（来自 /api/locks/{did}/users，抓包实证）。"""

    _attr_has_entity_name = True
    _attr_translation_key = "user_count"
    _attr_icon = "mdi:account-key"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did
        self._attr_unique_id = f"{did}_user_count"

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )

    @property
    def native_value(self) -> int | None:
        users = self.coordinator.data.get("users", {}).get(self._did)
        if users is None:
            return None
        return len(users)
