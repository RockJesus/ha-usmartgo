"""优智云家配置流程。

用户名密码登录：只填 手机号/账号 + 登录密码，其余
（client_id / user_id / access_token）由登录流程自动取得：
client_id 使用应用公共 API key 登录，成功后从 session_token(JWT)
自动提取并保存到本地配置，后续登录自动复用。

集成代码不含任何用户个人凭据（手机号/密码/用户 ID 等）。
"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError

from .client import KiwikAuthError, KiwikClient, KiwikConnectionError
from .const import (
    CONF_AUTO_UNLOCK,
    CONF_CLIENT_ID,
    CONF_PASSWORD,
    CONF_POLL_INTERVAL,
    CONF_UNLOCK_PASSWORD,
    CONF_USER_ID,
    CONF_USERNAME,
    CONF_WS_URL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_WS_URL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class CannotConnect(HomeAssistantError):
    """无法连接服务器。"""


class InvalidAuth(HomeAssistantError):
    """认证失败。"""


async def _async_login(hass: HomeAssistant, user_input: dict) -> dict:
    """方式一：用户名密码登录（可被测试 mock）。"""
    client = KiwikClient(
        hass,
        username=user_input[CONF_USERNAME],
        password=user_input[CONF_PASSWORD],
    )
    try:
        return await client.async_login()
    except KiwikAuthError as err:
        raise InvalidAuth from err
    except (KiwikConnectionError, TimeoutError) as err:
        raise CannotConnect from err


async def _async_validate(hass: HomeAssistant, user_input: dict) -> None:
    """方式二校验：用给定凭据登录一次（可被测试 mock）。"""
    client = KiwikClient(
        hass,
        username=user_input[CONF_USERNAME],
        password=user_input[CONF_PASSWORD],
        client_id=user_input.get(CONF_CLIENT_ID, ""),
        user_id=user_input.get(CONF_USER_ID, ""),
        ws_url=user_input.get(CONF_WS_URL) or DEFAULT_WS_URL,
    )
    try:
        await client.async_login()
    except KiwikAuthError as err:
        raise InvalidAuth from err
    except (KiwikConnectionError, TimeoutError) as err:
        raise CannotConnect from err


class KiwikConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """方式一：用户名 + 密码登录（自动取得 client_id / user_id）。"""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await _async_login(self.hass, user_input)
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("优智云家登录失败")
                errors["base"] = "unknown"
            else:
                data = {
                    **user_input,
                    CONF_USER_ID: info["user_id"],
                    CONF_CLIENT_ID: info["client_id"],
                }
                await self.async_set_unique_id(info["client_id"])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="优智云家 UZEEK", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, user_input: dict | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = {**entry.data, **user_input}
            try:
                await _async_validate(self.hass, data)
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): str,
                    vol.Optional(CONF_UNLOCK_PASSWORD, default=""): str,
                }
            ),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return KiwikOptionsFlowHandler(config_entry)


class KiwikOptionsFlowHandler(config_entries.OptionsFlow):
    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            unlock_password = str(
                user_input.get(CONF_UNLOCK_PASSWORD) or ""
            ).strip()
            if unlock_password and not (
                len(unlock_password) == 6 and unlock_password.isdigit()
            ):
                errors[CONF_UNLOCK_PASSWORD] = "invalid_unlock_password"
            else:
                normalized = {
                    **user_input,
                    CONF_UNLOCK_PASSWORD: unlock_password,
                }
                return self.async_create_entry(title="", data=normalized)
        return self.async_show_form(
            step_id="init",
            data_schema=self._schema(user_input if errors else None),
            errors=errors,
        )

    def _schema(self, values: dict | None = None) -> vol.Schema:
        options = self._config_entry.options
        data = self._config_entry.data
        values = values or {}
        return vol.Schema(
            {
                vol.Optional(
                    CONF_WS_URL,
                    default=values.get(CONF_WS_URL)
                    or options.get(CONF_WS_URL)
                    or data.get(CONF_WS_URL)
                    or DEFAULT_WS_URL,
                ): str,
                vol.Optional(
                    CONF_UNLOCK_PASSWORD,
                    default=values.get(CONF_UNLOCK_PASSWORD)
                    if CONF_UNLOCK_PASSWORD in values
                    else (
                        options.get(CONF_UNLOCK_PASSWORD)
                        or data.get(CONF_UNLOCK_PASSWORD)
                        or ""
                    ),
                ): str,
                vol.Optional(
                    CONF_POLL_INTERVAL,
                    default=int(
                        values.get(CONF_POLL_INTERVAL)
                        if CONF_POLL_INTERVAL in values
                        else options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
                    ),
                ): vol.All(int, vol.Range(min=10)),
                vol.Optional(
                    CONF_AUTO_UNLOCK,
                    default=bool(
                        values.get(CONF_AUTO_UNLOCK)
                        if CONF_AUTO_UNLOCK in values
                        else options.get(CONF_AUTO_UNLOCK, False)
                    ),
                ): bool,
            }
        )
