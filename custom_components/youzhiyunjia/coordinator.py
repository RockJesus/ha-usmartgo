"""数据协调器：设备列表轮询 + WebSocket 事件驱动 + REST 事件兜底。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .client import KiwikClient
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# 事件去重窗口（社区已知同一事件可能被多个 WS 连接重复推送）
_DEDUP_LIMIT = 64


def _event_time(event: dict[str, Any]) -> datetime:
    """解析事件时间用于排序；无法解析时排在最前。"""
    raw = event.get("created_at")
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.fromtimestamp(0, tz=timezone.utc)


class KiwikCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: KiwikClient,
        update_interval: timedelta,
    ) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=update_interval)
        self.entry = entry
        self.client = client
        self._seen: set[tuple] = set()
        self._ws_task: asyncio.Task | None = None

    # ------------------------------------------------------------- 初始化

    async def async_start(self) -> None:
        """启动 WS 推送后台任务（由 __init__ 调用一次）。"""
        if self._ws_task is not None:
            return
        coro = self.client.async_ws_loop(
            on_event=self._async_on_event,
            on_connected=lambda: _LOGGER.info("优智云家 WS 已就绪"),
        )
        # 优先使用 HA 的后台任务 API，缺失时降级 asyncio.create_task
        try:
            self._ws_task = self.hass.async_create_background_task(
                coro, "youzhiyunjia-ws"
            )
        except (AttributeError, TypeError):
            self._ws_task = asyncio.create_task(coro)

    async def async_shutdown(self) -> None:
        if self._ws_task is not None:
            self._ws_task.cancel()
            self._ws_task = None

    # ------------------------------------------------------------- 数据

    async def _async_update_data(self) -> dict[str, Any]:
        """登录 + 拉设备列表 + 锁用户 + 最近事件（兜底）。"""
        try:
            await self.client.async_login()
            devices = await self.client.async_get_devices()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"获取设备失败: {err}") from err
        master_uid = ""
        try:
            user = await self.client.async_get_user()
            master_uid = str(user.get("uid") or "")
        except Exception:  # noqa: BLE001
            master_uid = str(self.client._user_id or "")

        devices_map = {d.get("did"): d for d in devices if d.get("did")}
        states: dict[str, dict[str, Any]] = {}
        users: dict[str, list[dict[str, Any]]] = {}
        for did, device in devices_map.items():
            if device.get("type") == "LOCK":
                try:
                    users[did] = await self.client.async_get_lock_users(did)
                except Exception:  # noqa: BLE001
                    users[did] = []
            states[did] = self._merge_state(did, device, users.get(did, []))

        # REST 事件兜底：WS 断线期间也能恢复状态（首次刷新同样生效）
        for did, state in states.items():
            try:
                events = await self.client.async_get_events(did, per_page=15)
            except Exception:  # noqa: BLE001
                continue
            # 按时间从旧到新合并，保证最后留下的是最新事件（接口顺序不保证）
            for event in sorted(events, key=_event_time):
                self._apply_event(state, event)

        return {
            "devices": devices_map,
            "states": states,
            "users": users,
            "uid": master_uid,
        }

    @staticmethod
    def _merge_state(
        did: str,
        device: dict[str, Any],
        users: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "did": did,
            "type": device.get("type"),
            "name": device.get("name") or "",
            "state": None,  # locked / unlocked / None(未知)
            "last_event": None,
            "users": users,
        }

    @staticmethod
    def _apply_event(state: dict[str, Any], event: dict[str, Any]) -> None:
        """把一条事件合并进单个设备状态（无去重，供初始轮询使用）。"""
        name = event.get("name")
        state["state"] = {
            "UNLOCKED": "unlocked",
            "LOCK_INDOOR_BUTTON_UNLOCK": "unlocked",
            "LOCKED": "locked",
        }.get(name, state["state"])
        if name:
            state["last_event"] = {
                "name": name,
                "data": event.get("data") or {},
                "created_at": event.get("created_at"),
            }

    # ------------------------------------------------------------- 事件

    async def _async_on_event(self, event: dict[str, Any]) -> None:
        """处理一条实时设备事件（WS 推送），带去重。"""
        did = event.get("device_id") or event.get("did")
        name = event.get("name")
        created = event.get("created_at")
        if not did or not name:
            return
        key = (str(did), str(name), str(created))
        if key in self._seen:
            return
        self._seen.add(key)
        while len(self._seen) > _DEDUP_LIMIT:
            self._seen.pop()

        if self.data and did in self.data.get("states", {}):
            self._apply_event(self.data["states"][did], event)
            self.async_set_updated_data(self.data)
        else:
            _LOGGER.debug("收到未知设备 %s 的事件 %s（稍后设备列表刷新后再处理）", did, name)
