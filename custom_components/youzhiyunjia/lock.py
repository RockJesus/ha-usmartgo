"""门锁平台：状态由事件驱动，支持远程开锁。"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import KiwikAuthError, KiwikCommandError, KiwikConnectionError
from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .util import event_label, event_summary, normalize_method

_LOGGER = logging.getLogger(__name__)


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
    async_add_entities(KiwikLock(coordinator, entry, d["did"]) for d in locks)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "remote_unlock",
        {},
        "async_remote_unlock",
    )


class KiwikLock(CoordinatorEntity, LockEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "lock"
    _attr_supported_features = LockEntityFeature.OPEN

    def __init__(
        self,
        coordinator: KiwikCoordinator,
        entry: ConfigEntry,
        did: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._did = did
        self._attr_unique_id = f"{did}_lock"

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )

    def _state_data(self) -> dict:
        return (
            self.coordinator.data.get("states", {}).get(self._did, {})
        )

    @property
    def _state(self) -> str | None:
        return self._state_data().get("state")

    @property
    def is_locked(self) -> bool | None:
        state = self._state
        if state is None:
            return None
        return state == "locked"

    @property
    def extra_state_attributes(self) -> dict:
        attrs: dict = {}
        state_data = self._state_data()
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        last = state_data.get("last_event")
        if last:
            summary = event_summary(last, users)
            attrs["last_event"] = last.get("name")
            attrs["last_event_label"] = event_label(last.get("name"), last.get("level"))
            attrs["last_event_at"] = last.get("created_at")
            if summary.get("user_id") is not None:
                attrs["last_user_id"] = summary.get("user_id")
            if summary.get("user_alias"):
                attrs["last_user_alias"] = summary.get("user_alias")
            if summary.get("method"):
                attrs["last_method"] = summary.get("method")
            if summary.get("image_url"):
                attrs["last_image_url"] = summary.get("image_url")
        if state_data.get("optimistic"):
            attrs["optimistic"] = True
            attrs["last_command"] = state_data.get("last_command")
            attrs["last_command_at"] = state_data.get("last_command_at")
        expires = state_data.get("remote_request_expires_at")
        if expires:
            attrs["remote_request_pending"] = (
                datetime.now(timezone.utc).timestamp() <= float(expires)
            )
            attrs["remote_request_expires_at"] = datetime.fromtimestamp(
                float(expires), timezone.utc
            ).isoformat()
        abilities = self.coordinator.data.get("abilities", {}).get(self._did, {})
        if abilities:
            attrs["abilities"] = abilities
        if users:
            attrs["users"] = [
                {
                    "type": normalize_method(u.get("type")),
                    "number": u.get("number"),
                    "alias": u.get("alias") or "",
                }
                for u in users
            ]
        return attrs

    async def async_unlock(self, **kwargs) -> None:
        """lock.unlock：安全密码换 secureToken + WS 发送开锁指令。"""
        await self.async_remote_unlock()

    async def async_open(self, **kwargs) -> None:
        """lock.open：门锁只支持远程开锁，复用开锁流程。"""
        await self.async_remote_unlock()

    async def async_lock(self, **kwargs) -> None:
        """暂不支持远程上锁。"""
        raise HomeAssistantError("该门锁暂不支持远程上锁")

    async def async_remote_unlock(self) -> None:
        try:
            await self.coordinator.async_remote_unlock(self._did)
        except (KiwikAuthError, KiwikCommandError, KiwikConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        _LOGGER.info("已向门锁 %s 发送远程开锁指令", self._did)
