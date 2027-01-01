"""数据协调器：设备列表/用户/能力轮询 + WebSocket 事件驱动 + REST 事件兜底。"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .client import KiwikClient, KiwikCommandError, KiwikConnectionError, build_unlock_data
from .const import (
    CONF_AUTO_UNLOCK,
    CONF_UNLOCK_PASSWORD,
    CONF_USER_ID,
    DOMAIN,
)
from .util import (
    event_is_lock,
    event_is_unlock,
    event_label,
    event_summary,
    event_type_for,
    parse_timestamp,
)

_LOGGER = logging.getLogger(__name__)

# 事件去重窗口（社区已知同一事件可能被多个 WS 连接重复推送）
_DEDUP_LIMIT = 64


def _event_time(event: dict[str, Any]) -> datetime:
    """解析事件时间用于排序；无法解析时排在最前。"""
    parsed = parse_timestamp(event.get("created_at"))
    return parsed or datetime.fromtimestamp(0, tz=timezone.utc)


def _event_key(event: dict[str, Any] | None) -> tuple:
    if not isinstance(event, dict):
        return ()
    return (
        event.get("name"),
        event.get("level"),
        event.get("created_at"),
        json.dumps(
            event.get("data") or {}, sort_keys=True, ensure_ascii=False, default=str
        ),
    )


def _parse_ability_list(raw: Any) -> dict[Any, Any]:
    """把 [{type,value,updated_at}] 转为 {type: value}。"""
    if not isinstance(raw, list):
        return {}
    result: dict[Any, Any] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = item.get("type")
        if isinstance(key, str) and key.isdigit():
            key = int(key)
        if key is not None:
            result[key] = item.get("value")
    return result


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
        self._seen_order: deque[tuple] = deque()
        self._seen_set: set[tuple] = set()
        self._ws_task: asyncio.Task | None = None
        # 远程开锁密码输入实体（由 text 平台注册，按钮/服务共用）
        self.password_inputs: dict[str, Any] = {}
        self._unlock_lock = asyncio.Lock()
        self._last_stale_log = 0.0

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

    def _log_stale(self, err: Exception) -> None:
        """云端请求失败但有缓存可用时，限频记录警告，避免每分钟刷 ERROR。"""
        now = time.monotonic()
        if now - self._last_stale_log >= 300:
            self._last_stale_log = now
            _LOGGER.warning("云端请求失败，暂用上次缓存数据继续运行: %s", err)
        else:
            _LOGGER.debug("云端请求仍失败，继续使用缓存数据: %s", err)

    async def _async_update_data(self) -> dict[str, Any]:
        """登录 + 拉设备列表 + 用户 + 设备能力 + 最近事件（兜底）。"""
        old_data = self.data or {}
        old_states = old_data.get("states", {}) if isinstance(old_data, dict) else {}
        old_users = old_data.get("users", {}) if isinstance(old_data, dict) else {}
        old_abilities = (
            old_data.get("abilities", {}) if isinstance(old_data, dict) else {}
        )

        devices = None
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                await self.client.async_login()
                devices = await self.client.async_get_devices()
                break
            except (KiwikConnectionError, asyncio.TimeoutError) as err:
                last_err = err
                if attempt == 0:
                    _LOGGER.debug("拉取设备超时，1.5 秒后重试: %s", err)
                    await asyncio.sleep(1.5)
                    continue
            except Exception as err:  # noqa: BLE001
                last_err = err
                break
        if devices is None:
            # 已有缓存数据时降级返回旧数据（不把实体置为不可用，也不写 ERROR）
            if isinstance(old_data, dict) and old_data.get("devices"):
                self._log_stale(last_err or KiwikConnectionError("未知错误"))
                stale = dict(old_data)
                stale["stale"] = True
                stale["last_error"] = str(last_err)
                return stale
            raise UpdateFailed(f"获取设备失败: {last_err}") from last_err

        master_uid = ""
        try:
            user = await self.client.async_get_user()
            master_uid = str(user.get("uid") or "")
        except Exception:  # noqa: BLE001
            master_uid = str((old_data or {}).get("uid") or self.client._user_id or "")

        devices_map = {
            d.get("did"): d for d in devices if isinstance(d, dict) and d.get("did")
        }

        states: dict[str, dict[str, Any]] = {}
        users: dict[str, list[dict[str, Any]]] = {}
        abilities: dict[str, dict[Any, Any]] = {}

        for did, device in devices_map.items():
            is_lock = device.get("type") == "LOCK"
            old_state = old_states.get(did) if isinstance(old_states, dict) else None
            lock_users: list[dict[str, Any]] = []
            ability_map: dict[Any, Any] = {}
            events_raw: list[dict[str, Any]] = []
            events_ok = True

            if is_lock:
                results = await asyncio.gather(
                    self.client.async_get_lock_users(did),
                    self.client.async_get_device_abilities(did),
                    self.client.async_get_events(did, per_page=20),
                    return_exceptions=True,
                )
                if isinstance(results[0], list):
                    lock_users = [u for u in results[0] if isinstance(u, dict)]
                else:
                    prev_users = old_users.get(did, []) if isinstance(old_users, dict) else []
                    lock_users = prev_users if isinstance(prev_users, list) else []
                if isinstance(results[1], list):
                    ability_map = _parse_ability_list(results[1])
                else:
                    prev_abilities = (
                        old_abilities.get(did, {}) if isinstance(old_abilities, dict) else {}
                    )
                    ability_map = prev_abilities if isinstance(prev_abilities, dict) else {}
                if isinstance(results[2], list):
                    events_raw = [e for e in results[2] if isinstance(e, dict)]
                else:
                    events_ok = False
            else:
                try:
                    events_raw = await self.client.async_get_events(did, per_page=20)
                except Exception:  # noqa: BLE001
                    events_ok = False

            users[did] = lock_users
            abilities[did] = ability_map

            state = self._merge_state(did, device, lock_users)

            # 单设备请求失败时沿用该设备上次状态/历史，避免被清空或误判为未知
            if not events_ok and isinstance(old_state, dict):
                for key in (
                    "state",
                    "optimistic",
                    "last_command_at",
                    "last_command",
                    "last_event",
                    "history",
                ):
                    state[key] = old_state.get(key)
                states[did] = state
                continue

            normalized: list[dict[str, Any]] = []
            seen_local: set[tuple] = set()
            for raw_event in sorted(events_raw, key=_event_time):
                event = self._normalize_event(raw_event)
                if not event.get("name"):
                    continue
                key = _event_key(event)
                if key in seen_local:
                    continue
                seen_local.add(key)
                normalized.append(event)
                self._apply_event(state, event)
                if event.get("name") == "REMOTE_UNLOCK":
                    self._maybe_auto_unlock(did)
            # 最新在前，保留最近 10 条供传感器属性展示
            state["history"] = list(reversed(normalized[-10:]))

            # 云端尚无新事件时，保留上次本地开锁确认的乐观状态
            if not normalized and isinstance(old_state, dict) and old_state.get("optimistic"):
                state["state"] = old_state.get("state")
                state["optimistic"] = True
                state["last_command_at"] = old_state.get("last_command_at")
                state["last_command"] = old_state.get("last_command")

            states[did] = state

        # REST 兜底轮询发现新事件时，也触发总线事件（首次刷新不触发，避免刷历史）
        if old_states:
            for did, state in states.items():
                new_last = state.get("last_event")
                old_last = (
                    old_states.get(did, {}).get("last_event")
                    if isinstance(old_states.get(did), dict)
                    else None
                )
                if new_last and _event_key(new_last) != _event_key(old_last):
                    self._fire_bus_event(did, devices_map.get(did, {}), new_last)

        return {
            "devices": devices_map,
            "states": states,
            "users": users,
            "abilities": abilities,
            "uid": master_uid,
            "stale": False,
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
            "optimistic": False,
            "last_command_at": None,
            "last_command": None,
            "last_event": None,
            "history": [],
            "users": users,
        }

    @staticmethod
    def _normalize_event(event: dict[str, Any]) -> dict[str, Any]:
        data = event.get("data")
        return {
            "id": event.get("id") or event.get("event_id"),
            "name": event.get("name") or event.get("event"),
            "level": event.get("level"),
            "created_at": event.get("created_at"),
            "data": data if isinstance(data, dict) else {},
        }

    @staticmethod
    def _apply_event(state: dict[str, Any], event: dict[str, Any]) -> None:
        """把一条事件合并进单个设备状态。"""
        name = event.get("name")
        level = event.get("level")
        if event_is_unlock(name, level):
            state["state"] = "unlocked"
            state["optimistic"] = False
        elif event_is_lock(name):
            state["state"] = "locked"
            state["optimistic"] = False
        if name:
            state["last_event"] = {
                "name": name,
                "level": level,
                "data": event.get("data") or {},
                "created_at": event.get("created_at"),
            }
            if name == "REMOTE_UNLOCK":
                now_ts = datetime.now(timezone.utc).timestamp()
                state["remote_request_at"] = now_ts
                state["remote_request_expires_at"] = now_ts + 60

    def _fire_bus_event(
        self, did: str, device: dict[str, Any], event: dict[str, Any]
    ) -> None:
        """在 HA 总线上触发统一事件，方便自动化/通知使用。"""
        users = (self.data or {}).get("users", {}).get(did, [])
        summary = event_summary(event, users)
        payload = {
            "device_id": did,
            "device_name": device.get("name") or f"门锁 {did}",
            **summary,
            "data": event.get("data") or {},
        }
        self.hass.bus.async_fire(f"{DOMAIN}_event", payload)
        if summary.get("event_type") == "doorbell":
            self.hass.bus.async_fire(f"{DOMAIN}_doorbell", payload)

    # ------------------------------------------------------------- 远程开锁

    def _maybe_auto_unlock(self, did: str) -> None:
        """收到门锁 REMOTE_UNLOCK 请求后，如开启自动同意则自动开锁。"""
        if not self.entry.options.get(CONF_AUTO_UNLOCK):
            return
        pwd = str(
            self.entry.options.get(CONF_UNLOCK_PASSWORD)
            or self.entry.data.get(CONF_UNLOCK_PASSWORD)
            or ""
        ).strip()
        if not pwd and not self.password_inputs.get(did):
            _LOGGER.warning(
                "收到门锁 %s 远程开锁请求，但未配置 6 位安全密码，无法自动开锁",
                did,
            )
            return
        tasks = getattr(self, "_auto_unlock_tasks", None)
        if tasks is None:
            tasks = self._auto_unlock_tasks = {}
        task = tasks.get(did)
        if task is not None and not task.done():
            return

        async def _run() -> None:
            await asyncio.sleep(0.8)
            # 请求可能已被其它途径处理/过期
            state = (self.data or {}).get("states", {}).get(did, {})
            expires = state.get("remote_request_expires_at") if isinstance(state, dict) else None
            if not expires or datetime.now(timezone.utc).timestamp() > expires:
                return
            try:
                await self.async_remote_unlock(did)
                _LOGGER.info("已自动同意门锁 %s 的远程开锁请求", did)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("自动同意门锁 %s 远程开锁请求失败: %s", did, err)

        tasks[did] = self.hass.async_create_task(_run())

    @staticmethod
    def _parse_ctrl_response(response: dict[str, Any]) -> dict[str, Any]:
        """解析 CtrlResponse.payload.data：前 2 字节命令码，后 2 字节状态码。"""
        payload = response.get("payload") if isinstance(response, dict) else {}
        raw = payload.get("data") if isinstance(payload, dict) else None
        result: dict[str, Any] = {"command": None, "status": None, "raw": raw}
        if isinstance(raw, str) and raw:
            try:
                padded = raw + "=" * (-len(raw) % 4)
                decoded = base64.urlsafe_b64decode(padded)
            except Exception:  # noqa: BLE001
                return result
            if len(decoded) >= 2:
                result["command"] = int.from_bytes(decoded[:2], "big")
            if len(decoded) >= 4:
                result["status"] = int.from_bytes(decoded[2:4], "big")
        return result

    async def async_remote_unlock(
        self, did: str, password: str | None = None
    ) -> dict[str, Any]:
        """按官方 H5 协议执行远程开锁，成功后乐观更新门锁状态。"""
        async with self._unlock_lock:
            return await self._async_remote_unlock(did, password)

    async def _async_remote_unlock(
        self, did: str, password: str | None = None
    ) -> dict[str, Any]:
        entry = self.entry
        pwd = str(
            password
            or entry.options.get(CONF_UNLOCK_PASSWORD)
            or entry.data.get(CONF_UNLOCK_PASSWORD)
            or ""
        ).strip()
        if not pwd:
            raise KiwikCommandError(
                "未配置远程开锁密码：请到 设置 → 设备与服务 → 优智云家 UZEEK → 配置 "
                "填写 App 里的 6 位安全密码，或在「远程开锁密码」实体中临时输入"
            )
        device = (self.data or {}).get("devices", {}).get(did, {})
        pk = str(device.get("pk") or "")
        uid = str(
            (self.data or {}).get("uid")
            or entry.data.get(CONF_USER_ID)
            or ""
        )
        unlock_data = build_unlock_data(pk, uid, True)
        if not unlock_data:
            raise KiwikCommandError("设备信息缺少 pk 或用户 ID，无法生成开锁指令")
        # 官方 H5：设备 verify=false 时不取 secureToken、payload.verify=false
        require_verify = bool(device.get("verify", True))
        if require_verify:
            secure_token = await self.client.async_get_access_token(pwd)
        else:
            secure_token = ""
        response = await self.client.async_send_ctrl(
            did, unlock_data, secure_token
        )
        info = self._parse_ctrl_response(response)
        if info.get("status") not in (0, None):
            raise KiwikCommandError(
                f"门锁拒绝了开锁指令（错误码 {info.get('status')}）"
            )
        # 门锁已回执成功，乐观更新状态；后续真实事件会覆盖
        state = (self.data or {}).get("states", {}).get(did)
        if isinstance(state, dict):
            state["state"] = "unlocked"
            state["optimistic"] = True
            state["last_command"] = "unlock"
            state["last_command_ack"] = info.get("status")
            state["last_command_at"] = datetime.now(timezone.utc).isoformat()
            state["remote_request_at"] = None
            state["remote_request_expires_at"] = None
            self.async_set_updated_data(self.data)
        # 任意方式开锁成功后清空临时输入框，避免明文密码长期留在实体状态里
        password_input = self.password_inputs.get(did)
        if password_input is not None:
            password_input.clear()
        return info

    # ------------------------------------------------------------- 事件

    def _add_seen(self, key: tuple) -> bool:
        """记录已处理事件，返回 True 表示首次出现。"""
        if key in self._seen_set:
            return False
        self._seen_set.add(key)
        self._seen_order.append(key)
        while len(self._seen_order) > _DEDUP_LIMIT:
            old = self._seen_order.popleft()
            self._seen_set.discard(old)
        return True

    async def _async_on_event(self, event: dict[str, Any]) -> None:
        """处理一条实时设备事件（WS 推送），带去重。"""
        did = event.get("device_id") or event.get("did")
        name = event.get("name") or event.get("event")
        created = event.get("created_at")
        if not did or not name:
            return
        did = str(did)
        key = (did, str(name), str(created))
        if not self._add_seen(key):
            return

        normalized = self._normalize_event({**event, "did": did})
        if self.data and did in self.data.get("states", {}):
            state = self.data["states"][did]
            self._apply_event(state, normalized)
            history = state.setdefault("history", [])
            history.insert(0, normalized)
            del history[10:]
            self.async_set_updated_data(self.data)
            if normalized.get("name") == "REMOTE_UNLOCK":
                self._maybe_auto_unlock(did)
            self._fire_bus_event(did, self.data.get("devices", {}).get(did, {}), normalized)
        else:
            _LOGGER.debug(
                "收到未知设备 %s 的事件 %s（稍后设备列表刷新后再处理）", did, name
            )
