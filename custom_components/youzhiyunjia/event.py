"""门锁事件平台：开锁/上锁/远程开锁请求/开锁失败。

使用 HA EventEntity 原生触发机制（_trigger_event），每次新的开锁/上锁事件
都会产生一次事件触发，供自动化以 event 实体触发器使用。
"""
from __future__ import annotations

import json

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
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
    "LOCK_INDOOR_BUTTON_UNLOCK": "unlocked",
    "REMOTE_UNLOCK": "remote_unlock_request",
    "LOCK_FINGERPRINT_FRONZEN": "unlock_failed",
}

EVENT_TYPES = ["unlocked", "locked", "remote_unlock_request", "unlock_failed"]


def _method_label(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        if value.isdigit():
            return UNLOCK_METHODS_LEGACY.get(int(value), value)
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
        self._last_event_key: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # 启动时记录当前最新事件，避免把历史事件当成新事件重复触发
        last = self._last_event()
        if last:
            self._last_event_key = self._event_key(last)

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )

    def _last_event(self) -> dict | None:
        return (
            (self.coordinator.data or {})
            .get("states", {})
            .get(self._did, {})
            .get("last_event")
        )

    @staticmethod
    def _event_key(event: dict) -> str:
        return json.dumps(
            [
                event.get("name"),
                event.get("created_at"),
                event.get("data") or {},
            ],
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )

    @staticmethod
    def _event_attributes(event: dict) -> dict:
        attrs: dict = {
            "event_name": event.get("name"),
            "created_at": event.get("created_at"),
        }
        data = event.get("data") or {}
        lock_user = data.get("lock_user") or {}
        if lock_user:
            attrs["user_id"] = lock_user.get("id")
            attrs["method"] = _method_label(lock_user.get("type"))
        image = data.get("image_uri") or data.get("image_url")
        if image:
            attrs["image_url"] = image
        return attrs

    @callback
    def _handle_coordinator_update(self) -> None:
        last = self._last_event()
        if last:
            key = self._event_key(last)
            if self._last_event_key is None:
                self._last_event_key = key
            elif key != self._last_event_key:
                self._last_event_key = key
                event_type = EVENT_TYPE_MAP.get(last.get("name") or "")
                if event_type:
                    self._trigger_event(event_type, self._event_attributes(last))
        super()._handle_coordinator_update()
