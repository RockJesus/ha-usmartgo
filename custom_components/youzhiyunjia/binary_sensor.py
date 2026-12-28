"""二元传感器平台：门锁在线状态（依据设备能力中的 WiFi/蓝牙活跃时间）。"""
from __future__ import annotations

import time

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .sensor import (
    ABILITY_BLETIME,
    ABILITY_LOWPWR,
    ABILITY_WIFITIME,
    _device_info,
)

_ONLINE_WINDOW_WIFI = 120
_ONLINE_WINDOW_BLE = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    dids = [
        d["did"]
        for d in coordinator.data.get("devices", {}).values()
        if d.get("type") == "LOCK"
    ]
    added: set[str] = set()

    def _add_dynamic() -> None:
        new_entities: list = []
        for did in dids:
            abilities = coordinator.data.get("abilities", {}).get(did, {})
            if not isinstance(abilities, dict):
                continue
            if any(k in abilities for k in (ABILITY_WIFITIME, ABILITY_BLETIME)) and did not in added:
                added.add(did)
                new_entities.append(KiwikOnlineSensor(coordinator, did))
        if new_entities:
            async_add_entities(new_entities)

    _add_dynamic()
    entry.async_on_unload(coordinator.async_add_listener(_add_dynamic))


class KiwikOnlineSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did
        self._attr_unique_id = f"{did}_online"

    @property
    def device_info(self) -> DeviceInfo:
        return _device_info(self.coordinator, self._did)

    @staticmethod
    def _recent(ts, window: int) -> bool:
        if not isinstance(ts, (int, float)) or ts <= 0:
            return False
        diff = time.time() - float(ts)
        return -60 <= diff <= window

    @property
    def is_on(self) -> bool | None:
        abilities = self.coordinator.data.get("abilities", {}).get(self._did, {})
        if not isinstance(abilities, dict):
            return None
        wifi = abilities.get(ABILITY_WIFITIME)
        ble = abilities.get(ABILITY_BLETIME)
        lowpwr = abilities.get(ABILITY_LOWPWR)
        keep_live = True
        if isinstance(lowpwr, (int, float)):
            keep_live = bool((int(lowpwr) >> 24) & 1) and not ((int(lowpwr) >> 8) & 0xFFFF)
        wifi_online = keep_live and self._recent(wifi, _ONLINE_WINDOW_WIFI)
        ble_online = self._recent(ble, _ONLINE_WINDOW_BLE)
        if wifi is None and ble is None:
            return None
        return bool(wifi_online or ble_online)
