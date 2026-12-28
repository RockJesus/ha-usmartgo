"""门锁平台：状态由事件驱动，支持远程开锁。"""
from __future__ import annotations

import logging

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import KiwikAuthError, KiwikCommandError, KiwikConnectionError, build_unlock_data
from .const import (
    CONF_UNLOCK_PASSWORD,
    DOMAIN,
    UNLOCK_METHODS,
    UNLOCK_METHODS_LEGACY,
)
from .coordinator import KiwikCoordinator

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


def _method_label(value) -> str | None:
    """把开锁方式值映射为中文（支持字符串枚举与旧数值）。"""
    if value is None:
        return None
    if isinstance(value, str):
        if value.isdigit():
            return UNLOCK_METHODS_LEGACY.get(int(value), value)
        return UNLOCK_METHODS.get(value, value)
    if isinstance(value, int):
        return UNLOCK_METHODS_LEGACY.get(value, str(value))
    return str(value)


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

    @property
    def _state(self) -> str | None:
        return (
            self.coordinator.data.get("states", {}).get(self._did, {}).get("state")
        )

    @property
    def is_locked(self) -> bool | None:
        state = self._state
        if state is None:
            return None
        return state == "locked"

    @property
    def extra_state_attributes(self) -> dict:
        attrs: dict = {}
        last = (
            self.coordinator.data.get("states", {})
            .get(self._did, {})
            .get("last_event")
        )
        if last:
            data = last.get("data") or {}
            lock_user = data.get("lock_user") or {}
            attrs["last_event"] = last.get("name")
            attrs["last_event_at"] = last.get("created_at")
            if lock_user:
                attrs["last_user_id"] = lock_user.get("id")
                attrs["last_method"] = _method_label(
                    lock_user.get("type")
                )
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        if users:
            attrs["users"] = [
                {
                    "type": _method_label(u.get("type")),
                    "number": u.get("number"),
                    "alias": u.get("alias") or "",
                }
                for u in users
            ]
        return attrs

    async def async_unlock(self, **kwargs) -> None:
        """lock.unlock：本地生成开锁数据 + 安全密码换 secureToken + WS 发送开锁指令。"""
        await self.async_remote_unlock()

    async def async_lock(self, **kwargs) -> None:
        """暂不支持远程上锁。"""
        raise HomeAssistantError("该门锁暂不支持远程上锁")

    async def async_remote_unlock(self) -> None:
        password = str(
            self._entry.options.get(CONF_UNLOCK_PASSWORD)
            or self._entry.data.get(CONF_UNLOCK_PASSWORD)
            or ""
        ).strip()
        if not password:
            raise HomeAssistantError(
                "未配置远程开锁密码：请到 设置 → 设备与服务 → 优智云家 UZEEK → 配置 "
                "填写 App 里的 6 位安全密码"
            )
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        pk = str(device.get("pk") or "")
        uid = str(
            self.coordinator.data.get("uid")
            or self._entry.data.get("user_id")
            or ""
        )
        unlock_data = build_unlock_data(pk, uid, True)
        if not unlock_data:
            raise HomeAssistantError("设备信息缺少 pk 或用户 ID，无法生成开锁指令")
        try:
            secure_token = await self.coordinator.client.async_get_access_token(password)
            await self.coordinator.client.async_send_ctrl(
                self._did, unlock_data, secure_token
            )
        except (KiwikAuthError, KiwikCommandError, KiwikConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        _LOGGER.info("已向门锁 %s 发送远程开锁指令", self._did)
