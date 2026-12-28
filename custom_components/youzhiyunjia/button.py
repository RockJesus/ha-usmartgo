"""按钮实体：一键远程开锁、输入密码确认开锁、手动刷新。"""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import KiwikAuthError, KiwikCommandError, KiwikConnectionError
from .const import DOMAIN
from .coordinator import KiwikCoordinator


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
    entities: list = []
    for did in dids:
        entities.extend([
            KiwikRemoteUnlockButton(coordinator, did),
            KiwikConfirmUnlockButton(coordinator, did),
            KiwikRefreshButton(coordinator, did),
        ])
    async_add_entities(entities)


class _BaseButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )


class KiwikRemoteUnlockButton(_BaseButton):
    """使用集成选项中配置的 6 位安全密码一键开锁。"""

    _attr_translation_key = "remote_unlock"
    _attr_icon = "mdi:lock-open-variant"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_remote_unlock"

    async def async_press(self) -> None:
        try:
            await self.coordinator.async_remote_unlock(self._did)
        except (KiwikAuthError, KiwikCommandError, KiwikConnectionError) as err:
            raise HomeAssistantError(str(err)) from err


class KiwikConfirmUnlockButton(_BaseButton):
    """使用「远程开锁密码」文本实体里临时输入的密码开锁。"""

    _attr_translation_key = "confirm_unlock"
    _attr_icon = "mdi:lock-open"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_confirm_unlock"

    async def async_press(self) -> None:
        password_input = self.coordinator.password_inputs.get(self._did)
        password = password_input.native_value if password_input else None
        try:
            await self.coordinator.async_remote_unlock(
                self._did, password=password or None
            )
        except (KiwikAuthError, KiwikCommandError, KiwikConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        if password_input is not None and password:
            password_input.clear()


class KiwikRefreshButton(_BaseButton):
    """立即从云端刷新设备、用户、能力与事件。"""

    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator, did)
        self._attr_unique_id = f"{did}_refresh"

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()
