"""门锁事件平台：开锁/上锁/门铃请求/开锁失败。

导入期安全：设备类枚举在不同 HA 版本存在差异，采用防御式导入
（枚举缺失时降级为 None，绝不阻断平台加载）。
"""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, UNLOCK_METHODS, UNLOCK_METHODS_LEGACY
from .coordinator import KiwikCoordinator

try:  # EventDeviceClass 在不同 HA 版本枚举不同，缺失时降级，不阻断导入
    from homeassistant.components.event import EventDeviceClass

    _DEVICE_CLASS_DOOR = EventDeviceClass.DOOR
except (ImportError, AttributeError):
    _DEVICE_CLASS_DOOR = None

EVENT_TYPE_MAP = {
    "UNLOCKED": "unlocked",
    "LOCKED": "locked",
    "REMOTE_UNLOCK": "remote_unlock_request",
    "LOCK_FINGERPRINT_FRONZEN": "unlock_failed",
}

EVENT_TYPES = ["unlocked", "locked", "remote_unlock_request", "unlock_failed"]


def _method_label(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return UNLOCK_METHODS.get(value, value)
    if isinstance(value, int):
        return UNLOCK_METHODS_LEGACY.get(value, str(value))
    return str(value)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = coordinator.data.get("devices", {})
    locks = [
        device
        for device in devices.values()
        if device.get("type") == "LOCK"
    ]
    async_add_entities(
        KiwikLockEvent(coordinator, d["did"]) for d in locks
    )


class KiwikLockEvent(CoordinatorEntity, EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "lock_event"
    _attr_device_class = _DEVICE_CLASS_DOOR
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did
        self._attr_unique_id = f"{did}_event"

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
    def native_value(self) -> str | None:
        last = (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("last_event")
        )
        if not last:
            return None
        return EVENT_TYPE_MAP.get(last.get("name"))

    @property
    def extra_state_attributes(self) -> dict:
        attrs: dict = {}
        last = (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("last_event")
        )
        if last:
            attrs["event_name"] = last.get("name")
            attrs["created_at"] = last.get("created_at")
            data = last.get("data") or {}
            lock_user = data.get("lock_user") or {}
            if lock_user:
                attrs["user_id"] = lock_user.get("id")
                attrs["method"] = _method_label(lock_user.get("type"))
            if data.get("image_url"):
                # 抓拍图仅本地引用，不落库
                attrs["image_url"] = data.get("image_url")
        return attrs
