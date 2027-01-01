"""Kiwik（优智云家）云 API 客户端。

协议基于 2026-09 用户自抓包（MuMu 模拟器 Reqable HAR）实证：
- 用户名密码登录：POST account.kiwik.cn/restapi/session/token
  body {identifier, credential, auth_type:"password"}，响应 session_token(JWT)，
  JWT payload 含 iss(=client_id) 与 sub(=user_id)，本地解码即得，无需抓包；
- 换取 OAuth access_token：authorize(带 session_token) -> 302 code ->
  POST oauth/token -> access_token（REST/WS 通用，有效期 86400s）；
- REST：Authorization: Bearer + X-Kiwik-Client-Id；
- WebSocket：wss://wsapi.kiwiot.com?access_token=<oauth token>；
- 设备列表：/restapi/groups -> /restapi/groups/{gid}/devices；
- 事件轮询：/api/devices/{did}/events。
仅用于自有账号与已授权设备的个人接入。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CMD_CMDCACHE,
    CMD_DOORPW,
    CMD_RMUNLK,
    DEFAULT_CLIENT_ID,
    HEARTBEAT_INTERVAL,
    HEARTBEAT_MESSAGE,
    KIWIK_H5,
    KIWIK_OAUTH_API,
    KIWIK_REST_API,
    KIWIK_REDIRECT_URI,
    KIWIK_WS,
    PATH_DEVICE_ABILITIES,
    PATH_DEVICE_EVENTS,
    PATH_GROUP_DEVICES,
    PATH_GROUPS,
    PATH_LOCK_USERS,
    PATH_LOCK_USER_ALIAS,
    PATH_MFA_TOKENS,
    PATH_OAUTH_AUTHORIZE,
    PATH_OAUTH_TOKEN,
    PATH_SESSION_TOKEN,
    PATH_USER,
)

_LOGGER = logging.getLogger(__name__)

_TIMEOUT = 15

# 与 HAR 实证请求完全一致的 UA（服务器按 UA 做风控，勿改动格式）
_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 12; BVL-AN16 Build/V417IR; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/110.0.5481.154 "
    "Mobile Safari/537.36 AgentWeb/5.0.8  UCBrowser/11.6.4.950  USmartGo/(1.16.4)"
)


def _mask_text(text: str, limit: int = 160) -> str:
    """打码敏感内容（手机号 / JWT / 长随机串），用于日志与报错信息。"""
    if not text:
        return ""
    masked = text[:limit]
    masked = re.sub(r"(\+?86)?1\d{9}\d?", r"138****0000", masked)
    masked = re.sub(
        r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+", "***JWT***", masked
    )
    masked = re.sub(r"[A-Za-z0-9]{28,}", "***LONG***", masked)
    return masked


class KiwikAuthError(Exception):
    """认证失败（密码错误 / token 失效 / 缺少凭据）。"""


class KiwikConnectionError(Exception):
    """网络/连接错误。"""


class KiwikCommandError(Exception):
    """设备指令被拒绝或执行失败。"""


def _first_list(data: Any, *keys: str) -> list[Any]:
    """兼容接口返回 list 或被包在 dict 里（data/items/list）的情况。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in (*keys, "data", "items", "list", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                for inner in keys:
                    nested = value.get(inner)
                    if isinstance(nested, list):
                        return nested
    return []


def build_unlock_data(
    pk: str, uid: str, unlock: bool = True, seconds: int | None = None
) -> str:
    """按官方 H5 协议本地生成远程开锁数据，无需抓包。

    pk 以 1002 开头走 Iot.Device 指令缓存（远程开锁），其余走门锁密码指令。
    官方 H5 远程开锁时 0x1606 缓存指令第 6 字节为开锁持续时间（普通门锁 60 秒，
    100000001601 为 10 秒），不是 1；写成 1 可能只保持 1 秒导致门实际打不开。
    """
    import base64 as _b64

    def encode_array(values: list[int]) -> str:
        return _b64.urlsafe_b64encode(bytes(values)).decode()

    if not pk or not uid or uid == "unknown":
        return ""
    flag = 1 if unlock else 0
    duration = 0 if not unlock else (
        seconds if seconds is not None else (10 if pk == "100000001601" else 60)
    )
    if pk.startswith("1002"):
        uid_bytes = uid.encode()
        m = len(uid_bytes)
        inner = [0, m + 11, 0, 0, 0, duration, 0, m + 5]
        inner += [CMD_RMUNLK >> 8, CMD_RMUNLK & 0xFF]
        inner += [m + 2, flag, m] + list(uid_bytes)
        return encode_array([CMD_CMDCACHE >> 8, CMD_CMDCACHE & 0xFF] + inner)
    return encode_array([CMD_DOORPW >> 8, CMD_DOORPW & 0xFF, flag])


def _decode_jwt(token: str) -> dict[str, Any]:
    """解码 JWT 的 payload（不校验签名，仅取声明字段）。"""
    try:
        payload = token.split(".")[1]
        pad = payload.replace("-", "+").replace("_", "/")
        pad += "=" * (-len(pad) % 4)
        raw = base64.b64decode(pad)
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


class KiwikClient:
    """优智云家云 API 客户端：登录、REST 设备/事件、WebSocket 推送。"""

    def __init__(
        self,
        hass: HomeAssistant,
        username: str,
        password: str,
        client_id: str = "",
        user_id: str = "",
        ws_url: str = KIWIK_WS,
    ) -> None:
        self._session = async_get_clientsession(hass)
        self._username = username.strip()
        self._password = password
        self._client_id = client_id.strip()
        self._user_id = user_id.strip()
        self._ws_url = ws_url
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._token_expires_at: float | None = None
        self._last_login: dict[str, Any] | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    # ------------------------------------------------------------------ 登录

    @staticmethod
    def _normalize_identifier(username: str) -> str:
        """把 11 位手机号规范化为 +86 前缀（HAR 实证 identifier 格式）。"""
        u = username.strip()
        if u.isdigit() and len(u) == 11 and u.startswith("1"):
            return f"+86{u}"
        return u

    async def async_login(self, force: bool = False) -> dict[str, Any]:
        """用户名 + 密码登录，自动取得 client_id / user_id / access_token。

        token 有效期约 86400s：未过期时直接复用，避免每次轮询重复全量登录；
        force=True 强制重新登录（401 刷新失败等场景）。

        步骤（全部抓包实证）：
        1. POST /restapi/session/token -> session_token(JWT)；
        2. 解码 JWT -> iss=client_id, sub=user_id（自动获取）；
        3. GET /auth/.../authorize（带 session_token）-> 302 code；
        4. POST /auth/.../oauth/token（authorization_code）-> access_token。
        """
        now = time.monotonic()
        if (
            not force
            and self._access_token
            and self._token_expires_at is not None
            and self._token_expires_at > now + 300
        ):
            # token 仍有效（预留 5 分钟余量），直接复用，不重复登录
            return self._last_login or {
                "access_token": self._access_token,
                "refresh_token": self._refresh_token,
                "user_id": self._user_id,
                "client_id": self._client_id,
            }

        # client_id：优先用已保存的配置值；首次登录用应用公共 API key
        # （DEFAULT_CLIENT_ID，见 const 说明）；成功后从 JWT iss 自动提取并保存
        client_id = self._client_id or DEFAULT_CLIENT_ID
        identifier = self._normalize_identifier(self._username)

        # 1) 用户名密码 -> session_token
        session_token = await self._async_session_token(client_id, identifier)
        claims = _decode_jwt(session_token)
        user_id = claims.get("sub") or self._user_id
        issuer = claims.get("iss") or client_id
        if not user_id:
            raise KiwikAuthError("登录响应缺少用户 ID")

        # 2) authorize -> 302 code
        code = await self._async_oauth_code(issuer, session_token)

        # 3) code -> access_token
        token = await self._async_oauth_token(issuer, code)

        self._client_id = issuer
        self._user_id = str(user_id)
        self._access_token = token["access_token"]
        self._refresh_token = token.get("refresh_token")
        expires_in = int(token.get("expires_in") or 86400)
        self._token_expires_at = time.monotonic() + expires_in - 120
        login_info = {
            "access_token": token["access_token"],
            "refresh_token": token.get("refresh_token"),
            "expires_in": expires_in,
            "user_id": str(user_id),
            "client_id": issuer,
        }
        self._last_login = login_info
        _LOGGER.info("优智云家登录成功 (client_id=%s***, user_id=%s***)",
                     issuer[:4], str(user_id)[:4])
        return login_info

    async def _async_session_token(self, client_id: str, identifier: str) -> str:
        url = KIWIK_REST_API + PATH_SESSION_TOKEN
        headers = {
            "Content-Type": "application/json",
            "X-Kiwik-Client-Id": client_id,
            "User-Agent": _USER_AGENT,
            "Accept": "*/*",
            "Origin": "https://go.kiwik.cn",
            "X-Requested-With": "com.kiwik.usmartgo",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": "https://go.kiwik.cn/app/na/login",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        body = {
            "identifier": identifier,
            "credential": self._password,
            "auth_type": "password",
        }
        try:
            async with self._session.post(
                url, headers=headers, json=body, timeout=_TIMEOUT
            ) as resp:
                text = await resp.text()
        except asyncio.TimeoutError as err:
            raise KiwikConnectionError("登录请求超时") from err
        except aiohttp.ClientError as err:
            raise KiwikConnectionError(f"登录请求失败: {err}") from err

        token = None
        try:
            data = json.loads(text)
            token = data.get("session_token") if isinstance(data, dict) else None
        except json.JSONDecodeError:
            data = None
        if resp.status >= 400 or not token:
            _LOGGER.warning(
                "优智云家登录失败: HTTP %s, body=%s",
                resp.status,
                _mask_text(text or ""),
            )
            if resp.status >= 500:
                raise KiwikConnectionError(f"服务器错误: HTTP {resp.status}")
            raise KiwikAuthError(
                "用户名或密码错误"
                + (f"（HTTP {resp.status}）" if resp.status >= 400 else "")
                + ("（客户端 ID 无效）" if data and "client" in _mask_text(text) else "")
            )
        return token

    async def _async_oauth_code(self, client_id: str, session_token: str) -> str:
        url = KIWIK_OAUTH_API + PATH_OAUTH_AUTHORIZE
        params = {
            "response_type": "code",
            "client_id": client_id,
            "session_token": session_token,
            "wechat_auto_login": "false",
            "redirect_uri": KIWIK_REDIRECT_URI,
            "state": uuid.uuid4().hex[:8],
        }
        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "X-Requested-With": "com.kiwik.usmartgo",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
            "Referer": "https://go.kiwik.cn/",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        try:
            async with self._session.get(
                url, params=params, headers=headers, allow_redirects=False, timeout=_TIMEOUT
            ) as resp:
                location = resp.headers.get("Location", "")
        except asyncio.TimeoutError as err:
            raise KiwikConnectionError("授权请求超时") from err
        except aiohttp.ClientError as err:
            raise KiwikConnectionError(f"授权请求失败: {err}") from err
        if not location or "code=" not in location:
            raise KiwikAuthError("授权失败：未取得授权码")
        query = location.split("?", 1)[1] if "?" in location else location
        code = None
        for part in query.split("&"):
            if part.startswith("code="):
                code = part[5:]
                break
        if not code:
            raise KiwikAuthError("授权失败：授权码为空")
        return code

    async def _async_oauth_token(self, client_id: str, code: str) -> dict[str, Any]:
        url = KIWIK_OAUTH_API + PATH_OAUTH_TOKEN
        data = {
            "client_id": client_id,
            "grant_type": "authorization_code",
            "redirect_uri": KIWIK_REDIRECT_URI,
            "code": code,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            "User-Agent": _USER_AGENT,
            "Accept": "*/*",
            "Origin": "https://go.kiwik.cn",
            "X-Requested-With": "com.kiwik.usmartgo",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": "https://go.kiwik.cn/",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        try:
            async with self._session.post(
                url, data=data, headers=headers, timeout=_TIMEOUT
            ) as resp:
                text = await resp.text()
        except asyncio.TimeoutError as err:
            raise KiwikConnectionError("换取 token 超时") from err
        except aiohttp.ClientError as err:
            raise KiwikConnectionError(f"换取 token 失败: {err}") from err
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict) or not body.get("access_token"):
            raise KiwikAuthError(
                f"换取 token 失败 (HTTP {resp.status})"
            )
        return body

    # ------------------------------------------------------------------ 认证与 REST

    async def _async_refresh(self) -> None:
        if not self._refresh_token:
            await self.async_login()
            return
        url = KIWIK_OAUTH_API + PATH_OAUTH_TOKEN
        data = {
            "client_id": self._client_id,
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "redirect_uri": KIWIK_REDIRECT_URI,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            "User-Agent": _USER_AGENT,
            "Accept": "*/*",
            "Origin": "https://go.kiwik.cn",
            "X-Requested-With": "com.kiwik.usmartgo",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": "https://go.kiwik.cn/",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        try:
            async with self._session.post(url, data=data, headers=headers, timeout=_TIMEOUT) as resp:
                text = await resp.text()
        except (asyncio.TimeoutError, aiohttp.ClientError):
            await self.async_login()
            return
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict) or not body.get("access_token"):
            await self.async_login()
            return
        self._access_token = body["access_token"]
        self._refresh_token = body.get("refresh_token") or self._refresh_token
        try:
            expires_in = int(body.get("expires_in") or 86400)
        except (TypeError, ValueError):
            expires_in = 86400
        self._token_expires_at = time.monotonic() + expires_in - 120

    async def _request(
        self, method: str, path: str, **kwargs: Any
    ) -> aiohttp.ClientResponse:
        """统一 REST 请求：自动带 Bearer 与 X-Kiwik-Client-Id；401 刷新重试一次。"""
        if not self._access_token:
            await self.async_login()
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("Authorization", f"Bearer {self._access_token}")
        if self._client_id:
            headers.setdefault("X-Kiwik-Client-Id", self._client_id)
        url = KIWIK_REST_API + path
        for attempt in (1, 2):
            try:
                resp = await self._session.request(
                    method, url, headers=headers, timeout=_TIMEOUT, **kwargs
                )
            except asyncio.TimeoutError as err:
                raise KiwikConnectionError(f"请求超时: {path}") from err
            except aiohttp.ClientError as err:
                raise KiwikConnectionError(f"请求失败: {path}: {err}") from err
            if resp.status == 401 and attempt == 1:
                await resp.release()
                await self._async_refresh()
                headers["Authorization"] = f"Bearer {self._access_token}"
                continue
            return resp
        raise KiwikConnectionError(f"请求失败: {path}")

    @staticmethod
    async def _json(resp: aiohttp.ClientResponse) -> Any:
        """防御式读取响应 JSON（非 JSON 返回 None，不抛解析异常）。"""
        try:
            return json.loads(await resp.text())
        except (json.JSONDecodeError, aiohttp.ClientError):
            return None

    async def async_get_user(self) -> dict[str, Any]:
        """当前用户信息（GET /restapi/user）。"""
        resp = await self._request("GET", PATH_USER)
        data = await self._json(resp)
        return data if isinstance(data, dict) else {}

    async def async_get_groups(self) -> list[dict[str, Any]]:
        """家庭组列表（GET /restapi/groups）。"""
        resp = await self._request("GET", PATH_GROUPS)
        data = await self._json(resp)
        return _first_list(data, "groups")

    async def async_get_group_devices(self, gid: str) -> list[dict[str, Any]]:
        """组内设备列表（GET /restapi/groups/{gid}/devices）。"""
        resp = await self._request("GET", PATH_GROUP_DEVICES.format(gid=gid))
        data = await self._json(resp)
        return _first_list(data, "devices")

    async def async_get_devices(self) -> list[dict[str, Any]]:
        """全部设备（遍历家庭组）。字段：did / type / name / product_id / pk / verify。"""
        devices: list[dict[str, Any]] = []
        for group in await self.async_get_groups():
            gid = group.get("gid")
            if not gid:
                continue
            group_name = str(group.get("name") or "")
            for device in await self.async_get_group_devices(gid):
                if isinstance(device, dict):
                    devices.append({**device, "group_name": group_name})
        return devices

    async def async_get_device_abilities(self, did: str) -> list[dict[str, Any]]:
        """设备能力列表（GET /restapi/devices/{did}/abilities）。

        返回 [{type, value, updated_at}]；部分未激活/模拟设备会返回空列表。
        """
        resp = await self._request(
            "GET", PATH_DEVICE_ABILITIES.format(did=did)
        )
        data = await self._json(resp)
        return _first_list(data, "abilities")

    async def async_update_lock_user_alias(
        self, did: str, user_type: str, number: Any, alias: str
    ) -> None:
        """修改门锁用户别名（PUT /api/locks/{did}/users/{type}/{number}/alias）。

        请求体是 JSON 字符串（不是对象），成功返回 204。
        """
        path = PATH_LOCK_USER_ALIAS.format(
            did=did, user_type=user_type, number=number
        )
        resp = await self._request("PUT", path, json=alias)
        text = await resp.text()
        if resp.status not in (200, 204):
            message = ""
            try:
                body = json.loads(text)
                if isinstance(body, dict):
                    message = str(body.get("message") or body.get("detail") or "")
            except (json.JSONDecodeError, ValueError):
                pass
            raise KiwikCommandError(
                f"修改用户别名失败（HTTP {resp.status}）"
                + (f"：{message}" if message else "")
            )

    async def async_download_image(self, url: str) -> bytes:
        """下载事件抓拍图片（CDN 地址通常无需鉴权，401/403 时带上 token 重试）。"""
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise KiwikConnectionError("无效的图片地址")
        headers = {"User-Agent": _USER_AGENT}
        for attempt in (1, 2):
            try:
                async with self._session.get(
                    url, headers=headers, timeout=_TIMEOUT
                ) as resp:
                    if resp.status in (401, 403) and attempt == 1 and self._access_token:
                        await resp.release()
                        headers.update({
                            "Authorization": f"Bearer {self._access_token}",
                            "X-Kiwik-Client-Id": self._client_id,
                        })
                        continue
                    if resp.status != 200:
                        raise KiwikConnectionError(
                            f"下载图片失败（HTTP {resp.status}）"
                        )
                    return await resp.read()
            except asyncio.TimeoutError as err:
                raise KiwikConnectionError("下载图片超时") from err
            except aiohttp.ClientError as err:
                raise KiwikConnectionError(f"下载图片失败: {err}") from err
        raise KiwikConnectionError("下载图片失败")

    async def async_get_events(
        self,
        did: str,
        start: int | None = None,
        end: int | None = None,
        per_page: int = 15,
    ) -> list[dict[str, Any]]:
        """设备事件历史（GET /api/devices/{did}/events）。"""
        params: dict[str, Any] = {"page": 1, "per_page": per_page}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        resp = await self._request("GET", PATH_DEVICE_EVENTS.format(did=did), params=params)
        data = await self._json(resp)
        return _first_list(data, "events")

    async def async_get_lock_users(self, did: str) -> list[dict[str, Any]]:
        """门锁用户列表（GET /api/locks/{did}/users）。"""
        resp = await self._request("GET", PATH_LOCK_USERS.format(did=did))
        data = await self._json(resp)
        return _first_list(data, "users")

    # ------------------------------------------------------------------ MFA / 远程开锁

    async def async_get_access_token(self, credential: str | None = None) -> str:
        """校验 6 位安全密码并获取 MFA secureToken（用于 WS Ctrl 开锁指令）。

        POST https://h5.kiwik.cn/restapi/users/{user_id}/mfa/tokens
        body {"auth_type":"secure_password","credential":"<安全密码>"}。
        """
        if not self._user_id or not self._client_id:
            raise KiwikAuthError("缺少 user_id / client_id，请重新加载集成")
        url = KIWIK_H5 + PATH_MFA_TOKENS.format(user_id=self._user_id)
        headers = {
            "Content-Type": "application/json",
            "X-Kiwik-Client-Id": self._client_id,
            "User-Agent": _USER_AGENT,
        }
        payload = {
            "auth_type": "secure_password",
            "credential": credential or self._password,
        }
        text = ""
        status = 0
        last_err: Exception | None = None
        # HA 主机网络偶发超时，MFA 取凭证最多重试一次（只取令牌，不会重复开锁）
        for attempt in range(2):
            try:
                async with self._session.post(
                    url, headers=headers, json=payload, timeout=_TIMEOUT
                ) as resp:
                    status = resp.status
                    text = await resp.text()
                break
            except asyncio.TimeoutError as err:
                last_err = err
                if attempt == 0:
                    _LOGGER.debug("获取开锁凭证超时，1.5 秒后重试")
                    await asyncio.sleep(1.5)
                    continue
                raise KiwikConnectionError("获取开锁凭证超时") from err
            except aiohttp.ClientError as err:
                last_err = err
                if attempt == 0:
                    _LOGGER.debug("获取开锁凭证网络错误，1.5 秒后重试: %s", err)
                    await asyncio.sleep(1.5)
                    continue
                raise KiwikConnectionError(f"获取开锁凭证失败: {err}") from err
        if last_err is not None and not text:
            raise KiwikConnectionError(f"获取开锁凭证失败: {last_err}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        token = data.get("access_token") if isinstance(data, dict) else None
        if status >= 400 or not token:
            message = data.get("message") if isinstance(data, dict) else None
            if status in (401, 403):
                raise KiwikAuthError(
                    f"远程开锁密码校验失败（HTTP {status}）"
                    + (f"：{message}" if message else "")
                )
            raise KiwikCommandError(
                f"获取开锁凭证失败（HTTP {status}）"
                + (f"：{message}" if message else "")
            )
        return token

    async def async_send_ctrl(
        self,
        did: str,
        data: str,
        secure_token: str | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """通过 WebSocket 发送 Iot.Device Ctrl 指令并等待设备响应。

        secure_token=None 时自动用安全密码获取；传空字符串表示该设备不需要校验令牌。
        """
        if secure_token is None:
            secure_token = await self.async_get_access_token()
        ws = self._ws
        if ws is None or ws.closed:
            raise KiwikConnectionError("WebSocket 未连接，无法发送开锁指令")
        message_id = str(uuid.uuid4())
        header: dict[str, Any] = {
            "namespace": "Iot.Device",
            "name": "Ctrl",
            "messageId": message_id,
            "payloadVersion": 1,
        }
        if secure_token:
            header["secureToken"] = secure_token
        message = {
            "header": header,
            "payload": {"did": did, "verify": bool(secure_token), "data": data},
        }
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[message_id] = future
        try:
            await ws.send_str(json.dumps(message))
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError as err:
            raise KiwikConnectionError("开锁指令已发送，但设备未在 10 秒内响应") from err
        finally:
            self._pending.pop(message_id, None)

    # ------------------------------------------------------------------ WebSocket

    async def async_ws_loop(
        self,
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
        on_connected: Callable[[], None] | None = None,
    ) -> None:
        """维护 WebSocket 长连接（wss://wsapi.kiwiot.com?access_token=...）。

        抓包实证：地址为 {KIWIK_WS}?access_token=<OAuth access_token>；
        连接后立即发送一次心跳，之后每 HEARTBEAT_INTERVAL 秒发送、刷新 messageId。
        """
        backoff = 1.0
        while True:
            try:
                if not self._access_token:
                    await self.async_login()
                ws_url = f"{self._ws_url}?access_token={self._access_token}"
                async with self._session.ws_connect(
                    ws_url, heartbeat=HEARTBEAT_INTERVAL
                ) as ws:
                    self._ws = ws
                    _LOGGER.info("优智云家 WebSocket 已连接: %s", self._ws_url)
                    backoff = 1.0
                    if on_connected:
                        on_connected()
                    await ws.send_str(json.dumps(self._heartbeat_payload()))
                    heartbeat_task = asyncio.create_task(self._heartbeat_loop(ws))
                    try:
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                await self._handle_text(msg.data, on_event)
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                _LOGGER.warning(
                                    "优智云家 WebSocket 错误: %s", ws.exception()
                                )
                                break
                    finally:
                        heartbeat_task.cancel()
                        self._ws = None
                        for pending in list(self._pending.values()):
                            if not pending.done():
                                pending.set_exception(
                                    KiwikConnectionError("WebSocket 连接已断开")
                                )
                        self._pending.clear()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                # 只打异常类型，不打印异常消息（其中可能含带 access_token 的 URL）
                _LOGGER.warning(
                    "优智云家 WebSocket 断开，%.0f 秒后重连: %s",
                    backoff, type(err).__name__,
                )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300.0)

    @staticmethod
    def _heartbeat_payload() -> dict[str, Any]:
        payload = json.loads(json.dumps(HEARTBEAT_MESSAGE))
        payload["header"]["messageId"] = str(uuid.uuid4())
        return payload

    async def _heartbeat_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            while True:
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                if not ws.closed:
                    await ws.send_str(json.dumps(self._heartbeat_payload()))
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("发送心跳失败: %s", err)

    async def _send_ws_message(self, message: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise KiwikConnectionError("WebSocket 未连接，无法发送指令")
        await ws.send_str(json.dumps(message))

    async def _handle_text(
        self, text: str, on_event: Callable[[dict[str, Any]], Awaitable[None]]
    ) -> None:
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return
        if not isinstance(raw, dict):
            return
        header = raw.get("header")
        if isinstance(header, dict):
            header_name = header.get("name")
            message_id = header.get("messageId")
            if header_name in ("CtrlResponse", "ErrorResponse"):
                future = self._pending.pop(str(message_id), None)
                if future is not None and not future.done():
                    if header_name == "CtrlResponse":
                        future.set_result(raw)
                    else:
                        payload = raw.get("payload") or {}
                        code = payload.get("errorCode") or payload.get("message") or "未知错误"
                        future.set_exception(KiwikCommandError(f"设备拒绝了控制指令：{code}"))
                return
            if header_name == "Pong":
                return
        msg = raw.get("payload", raw)
        if not isinstance(msg, dict):
            return
        name = msg.get("name") or msg.get("event")
        if not name:
            return
        event = {
            "device_id": (
                msg.get("device_id") or msg.get("did") or msg.get("deviceId")
            ),
            "name": name,
            "level": msg.get("level"),
            "data": msg.get("data") if isinstance(msg.get("data"), dict) else {},
            "created_at": msg.get("created_at"),
        }
        await on_event(event)
