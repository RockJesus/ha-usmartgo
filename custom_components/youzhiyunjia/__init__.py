"""入口：组装客户端与协调器、动态转发平台、启动 WS 推送。"""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed

from .client import KiwikClient
from .const import (
    CONF_CLIENT_ID,
    CONF_PASSWORD,
    CONF_POLL_INTERVAL,
    CONF_USER_ID,
    CONF_USERNAME,
    CONF_WS_URL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_WS_URL,
    DOMAIN,
)
from .coordinator import KiwikCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.LOCK,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CAMERA,
    Platform.TEXT,
    Platform.BUTTON,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # 幂等防护：同一 entry 重复进入（HA 重试/重载残留）时直接返回，
    # 避免平台重复 forward 触发 “has already been setup”。
    if entry.entry_id in hass.data.get(DOMAIN, {}):
        _LOGGER.debug("entry %s 已在运行，跳过重复 setup", entry.entry_id)
        return True

    ws_url = (
        entry.options.get(CONF_WS_URL)
        or entry.data.get(CONF_WS_URL)
        or DEFAULT_WS_URL
    )
    client = KiwikClient(
        hass,
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        client_id=entry.data.get(CONF_CLIENT_ID, ""),
        user_id=entry.data.get(CONF_USER_ID, ""),
        ws_url=ws_url,
    )
    poll = int(
        entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
    )
    coordinator = KiwikCoordinator(
        hass, entry, client, timedelta(seconds=poll)
    )
    try:
        await coordinator.async_config_entry_first_refresh()
    except UpdateFailed as err:
        # 首次拉取失败转 ConfigEntryNotReady，HA 自动重试（不会留下半初始化状态）
        raise ConfigEntryNotReady(f"初始数据获取失败: {err}") from err

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.async_start()
    entry.async_on_unload(coordinator.async_shutdown)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """选项变更后自动重载集成，使轮询间隔/密码立即生效。"""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator: KiwikCoordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_shutdown()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
