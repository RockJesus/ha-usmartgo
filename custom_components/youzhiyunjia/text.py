"""文本实体：远程开锁密码临时输入 + 门锁用户别名编辑。"""
from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import KiwikAuthError, KiwikCommandError, KiwikConnectionError
from .const import DOMAIN
from .coordinator import KiwikCoordinator
from .util import normalize_method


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
    entities: list = [
        KiwikUnlockPasswordText(coordinator, did) for did in dids
    ]
    async_add_entities(entities)
    added: set[tuple] = set()

    def _add_user_entities() -> None:
        new_entities: list = []
        for did in dids:
            users = coordinator.data.get("users", {}).get(did, [])
            for user in users:
                if not isinstance(user, dict):
                    continue
                user_type = str(user.get("type") or "")
                number = user.get("number")
                if not user_type or number is None:
                    continue
                key = (did, user_type, str(number))
                if key in added:
                    continue
                added.add(key)
                new_entities.append(
                    KiwikUserAliasText(coordinator, did, user_type, number)
                )
        if new_entities:
            async_add_entities(new_entities)

    _add_user_entities()
    entry.async_on_unload(coordinator.async_add_listener(_add_user_entities))


class KiwikUnlockPasswordText(CoordinatorEntity, TextEntity):
    """临时输入 6 位安全密码（不持久化，开锁后自动清空）。"""

    _attr_has_entity_name = True
    _attr_translation_key = "unlock_password_input"
    _attr_mode = TextMode.PASSWORD
    _attr_native_min = 0
    _attr_native_max = 6
    _attr_icon = "mdi:form-textbox-password"

    def __init__(self, coordinator: KiwikCoordinator, did: str) -> None:
        super().__init__(coordinator)
        self._did = did
        self._attr_unique_id = f"{did}_unlock_password_input"
        self._value = ""
        coordinator.password_inputs[did] = self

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
    def native_value(self) -> str:
        return self._value

    async def async_set_value(self, value: str) -> None:
        value = (value or "").strip()
        if value and not (value.isdigit() and len(value) == 6):
            raise ServiceValidationError("远程开锁密码应为 6 位数字")
        self._value = value
        self.async_write_ha_state()

    def clear(self) -> None:
        self._value = ""
        self.async_write_ha_state()


class KiwikUserAliasText(CoordinatorEntity, TextEntity):
    """门锁用户别名（PUT /api/locks/{did}/users/{type}/{number}/alias）。"""

    _attr_has_entity_name = True
    _attr_translation_key = "user_alias"
    _attr_mode = TextMode.TEXT
    _attr_native_min = 1
    _attr_native_max = 16
    _attr_icon = "mdi:account-edit"

    def __init__(
        self,
        coordinator: KiwikCoordinator,
        did: str,
        user_type: str,
        number: int | str,
    ) -> None:
        super().__init__(coordinator)
        self._did = did
        self._user_type = user_type
        self._number = number
        self._attr_unique_id = f"{did}_{user_type}_{number}_alias"
        self._attr_translation_placeholders = {
            "type": normalize_method(user_type) or user_type,
            "number": str(number),
        }

    @property
    def device_info(self) -> DeviceInfo:
        device = self.coordinator.data.get("devices", {}).get(self._did, {})
        return DeviceInfo(
            identifiers={(DOMAIN, self._did)},
            name=device.get("name") or f"门锁 {self._did}",
            manufacturer="优智云家 UZEEK",
            model=device.get("type") or "LOCK",
        )

    def _user(self) -> dict | None:
        users = self.coordinator.data.get("users", {}).get(self._did, [])
        for user in users:
            if (
                isinstance(user, dict)
                and str(user.get("type")) == self._user_type
                and str(user.get("number")) == str(self._number)
            ):
                return user
        return None

    @property
    def native_value(self) -> str | None:
        user = self._user()
        if user is None:
            return None
        return str(user.get("alias") or "")

    @property
    def available(self) -> bool:
        return super().available and self._user() is not None

    async def async_set_value(self, value: str) -> None:
        alias = (value or "").strip()
        if not alias:
            raise ServiceValidationError("用户别名不能为空")
        if len(alias) > 16:
            raise ServiceValidationError("用户别名不能超过 16 个字符")
        try:
            await self.coordinator.client.async_update_lock_user_alias(
                self._did, self._user_type, self._number, alias
            )
        except (KiwikAuthError, KiwikCommandError, KiwikConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        # 立即更新本地缓存，避免等待下一次轮询
        user = self._user()
        if user is not None:
            user["alias"] = alias
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
