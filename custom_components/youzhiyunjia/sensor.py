"""传感器平台：用户数、最近事件、事件时间、电量、信号等。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .util import event_summary, parse_timestamp

# 设备能力类型（来自 App 前端 dD 常量表）
ABILITY_ELEQNT1 = 4102  # 电池 1（低 7 位电量，最高位充电中）
ABILITY_ELEQNT2 = 4106  # 电池 2
ABILITY_RSSI = 4103  # 信号强度
ABILITY_WIFITIME = 4631  # 最近 WiFi 在线时间
ABILITY_BLETIME = 4632  # 最近蓝牙在线时间
ABILITY_LOWPWR = 4615  # 低功耗/保活配置


def _device_info(coordinator: KiwikCoordinator, did: str) -> DeviceInfo:
    device = coordinator.data.get("devices", {}).get(did, {})
    return DeviceInfo(
        identifiers={(DOMAIN, did)},
        name=device.get("name") or f"门锁 {did}",
        manufacturer="优智云家 UZEEK",
        model=device.get("type") or "LOCK",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = coordinator.data.get("devices", {})
    locks = [d for d in devices.values() if d.get("type") == "LOCK"]
    dids = [d["did"] for d in locks]

    entities: list = []
    for did in dids:
        entities.extend([
            KiwikUserCountSensor(coordinator, did),
            KiwikLastEventSensor(coordinator, did),
            KiwikLastEventTimeSensor(coordinator, did),
        ])
    async_add_entities(entities)

    # 电量/信号等按设备能力动态出现（设备上报 abilities 后才创建）
    added: set[tuple] = set()

    def _add_dynamic() -> None:
        new_entities: list = []
        for did in dids:
            abilities = coordinator.data.get("abilities", {}).get(did, {})
            if not isinstance(abilities, dict):
                continue
            for slot, code in ((1, ABILITY_ELEQNT1), (2, ABILITY_ELEQNT2)):
                key = (did, "battery", slot)
                if code in abilities and key not in added:
                    added.add(key)
                    new_entities.append(KiwikBatterySensor(coordinator, did, slot, code))
            key = (did, "rssi", 0)
            if ABILITY_RSSI in abilities and key not in added:
                added.add(key)
                new_entities.append(KiwikRssiSensor(coordinator, did, ABILITY_RSSI))
        if new_entities:
            async_add_entities(new_entities)

    _add_dynamic()
    entry.async_on_unload(coordinator.async_add_listener(_add_dynamic))


class _BaseSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did

    @property
    def device_info(self) -> DeviceInfo:
        return _device_info(self.coordinator, self._did)


class KiwikUserCountSensor(_BaseSensor):
    """门锁已登记用户数量（来自 /api/locks/{did}/users）。"""

    _attr_translation_key = "user_count"
    _attr_icon = "mdi:account-key"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_user_count"

    @property
    def native_value(self) -> int | None:
        users = self.coordinator.data.get("users", {}).get(self._did)
        if users is None:
            return None
        return len(users)

    @property
    def extra_state_attributes(self) -> dict:
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        return {
            "users": [
                {
                    "type": u.get("type"),
                    "number": u.get("number"),
                    "alias": u.get("alias") or "",
                }
                for u in users
                if isinstance(u, dict)
            ]
        }


class KiwikLastEventSensor(_BaseSensor):
    """最近一条门锁事件的文字摘要（中文）。"""

    _attr_translation_key = "last_event"
    _attr_icon = "mdi:doorbell-video"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_last_event"

    def _last_event(self) -> dict | None:
        return (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("last_event")
        )

    @property
    def native_value(self) -> str | None:
        last = self._last_event()
        if not last:
            return None
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        summary = event_summary(last, users)
        label = summary.get("event_label")
        method = summary.get("method")
        if method and label in ("开锁", "门已开锁", "远程开锁"):
            return f"{method}开锁"
        return label

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = self._last_event()
        if not last:
            return {}
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        attrs = event_summary(last, users)
        attrs.pop("event_label", None)
        history = (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("history", [])
        )
        attrs["history"] = [
            event_summary(item, users) for item in history[:10] if isinstance(item, dict)
        ]
        return attrs


class KiwikLastEventTimeSensor(_BaseSensor):
    """最近一条门锁事件的时间。"""

    _attr_translation_key = "last_event_time"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_last_event_time"

    @property
    def native_value(self):
        last = (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("last_event")
        )
        if not last:
            return None
        return parse_timestamp(last.get("created_at"))


class KiwikBatterySensor(_BaseSensor):
    """门锁电池电量（能力 ELEQNT1/ELEQNT2：低 7 位百分比，最高位充电中）。"""

    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"

    def __init__(
        self, coordinator: KiwikCoordinator, did: str, slot: int, ability: int
    ) -> None:
        super().__init__(coordinator, did)
        self._slot = slot
        self._ability = ability
        suffix = str(slot)
        self._attr_unique_id = f"{did}_battery_{suffix}"
        if slot == 2:
            self._attr_translation_key = "battery_2"

    def _raw(self) -> Any:
        abilities = self.coordinator.data.get("abilities", {}).get(self._did, {})
        if not isinstance(abilities, dict):
            return None
        return abilities.get(self._ability)

    @property
    def native_value(self) -> int | None:
        raw = self._raw()
        if not isinstance(raw, (int, float)):
            return None
        percent = int(raw) & 0x7F
        if 0 <= percent <= 100:
            return percent
        return None

    @property
    def extra_state_attributes(self) -> dict:
        raw = self._raw()
        attrs = {"slot": self._slot}
        if isinstance(raw, (int, float)):
            attrs["charging"] = bool(int(raw) & 0x80)
            attrs["raw"] = raw
        return attrs


class KiwikRssiSensor(_BaseSensor):
    """门锁信号强度（云端能力 RSSI，原样展示数值）。"""

    _attr_translation_key = "signal_strength"
    _attr_icon = "mdi:signal"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: KiwikCoordinator, did: str, ability: int) -> None:
        super().__init__(coordinator, did)
        self._ability = ability
        self._attr_unique_id = f"{did}_rssi"

    @property
    def native_value(self):
        abilities = self.coordinator.data.get("abilities", {}).get(self._did, {})
        if not isinstance(abilities, dict):
            return None
        value = abilities.get(self._ability)
        if isinstance(value, (int, float)):
            return value
        return None
