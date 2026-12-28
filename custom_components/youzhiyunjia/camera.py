"""相机平台：显示最近一条带抓拍图片的门锁事件快照。"""
from __future__ import annotations

import logging

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .util import event_image_uri

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = coordinator.data.get("devices", {})
    locks = [d for d in devices.values() if d.get("type") == "LOCK"]
    async_add_entities(KiwikLastSnapshotCamera(coordinator, d["did"]) for d in locks)


class KiwikLastSnapshotCamera(CoordinatorEntity, Camera):
    _attr_has_entity_name = True
    _attr_translation_key = "last_snapshot"
    _attr_supported_features = CameraEntityFeature(0)

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._did = did
        self._attr_unique_id = f"{did}_last_snapshot"
        self._cached_url: str | None = None
        self._cached_bytes: bytes | None = None

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )

    def _latest_image_url(self) -> str | None:
        states = self.coordinator.data.get("states", {})
        state = states.get(self._did, {}) if isinstance(states, dict) else {}
        candidates = []
        if isinstance(state, dict):
            if state.get("last_event"):
                candidates.append(state["last_event"])
            candidates.extend(h for h in state.get("history", []) if isinstance(h, dict))
        for event in candidates:
            url = event_image_uri(event)
            if url:
                return url
        return None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        url = self._latest_image_url()
        if not url:
            return None
        if url == self._cached_url and self._cached_bytes is not None:
            return self._cached_bytes
        try:
            data = await self.coordinator.client.async_download_image(url)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("下载门锁抓拍图片失败: %s", err)
            return None
        self._cached_url = url
        self._cached_bytes = data
        return data
