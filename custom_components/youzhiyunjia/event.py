"""门锁事件平台：开锁/上锁/门铃/徘徊/告警等事件。

使用 HA EventEntity 原生触发机制（_trigger_event），每次新的门锁事件都会产生
一次事件触发，供自动化以 event 实体触发器使用。
"""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .util import EVENT_TYPES, event_summary

try:  # EventDeviceClass 在不同 HA 版本枚举不同，缺失时降级，不阻断导入
    from homeassistant.components.event import EventDeviceClass

    _DEVICE_CLASS_DOOR = EventDeviceClass.DOOR
except (ImportError, AttributeError):
    _DEVICE_CLASS_DOOR = None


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
    async_add_entities(KiwikLockEvent(coordinator, d["did"]) for d in locks)


class KiwikLockEvent(CoordinatorEntity, EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "lock_event"
    _attr_device_class = _DEVICE_CLASS_DOOR
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did
        self._attr_unique_id = f"{did}_event"
        self._last_event_key: tuple | None = None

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
    def _event_key(event: dict) -> tuple:
        return (
            event.get("name"),
            event.get("level"),
            event.get("created_at"),
        )

    def _event_attributes(self, event: dict) -> dict:
        users = (
            (self.coordinator.data or {})
            .get("users", {})
            .get(self._did, [])
        )
        summary = event_summary(event, users)
        attrs = {
            "event_name": summary.get("event_name"),
            "event_label": summary.get("event_label"),
            "level": summary.get("level"),
            "created_at": summary.get("created_at"),
        }
        for key in ("user_id", "user_alias", "method", "image_url"):
            if summary.get(key) is not None:
                attrs[key] = summary[key]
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
                summary = event_summary(last)
                event_type = summary.get("event_type") or "other"
                self._trigger_event(event_type, self._event_attributes(last))
        super()._handle_coordinator_update()
