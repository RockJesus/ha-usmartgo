"""优智云家（UZEEK / Kiwik）集成常量。

协议常量基于 2026-09 用户自抓包（Reqable HAR，MuMu 模拟器）实证，
仅用于自有账号与已授权设备的个人接入。
"""
from __future__ import annotations

DOMAIN = "youzhiyunjia"

# ------------------------------------------------------------------ 协议端点（抓包实证）
# REST/API 网关（HAR 实证 :authority=go.kiwik.cn）
KIWIK_REST_API = "https://go.kiwik.cn"
# OAuth 授权（HAR 实证 :authority=account.kiwik.cn）
KIWIK_OAUTH_API = "https://account.kiwik.cn"
KIWIK_WS = "wss://wsapi.kiwiot.com"          # WebSocket，连接时追加 ?access_token=
KIWIK_REDIRECT_URI = "https://go.kiwik.cn/app/na/oauth/callback"

PATH_SESSION_TOKEN = "/restapi/session/token"           # POST 用户名密码 -> session_token(JWT)
PATH_OAUTH_AUTHORIZE = "/auth/realms/kiwik/oauth/authorize"  # GET -> 302 code
PATH_OAUTH_TOKEN = "/auth/realms/kiwik/oauth/token"     # POST code -> access_token
PATH_USER = "/restapi/user"                             # GET 当前用户
PATH_GROUPS = "/restapi/groups"                         # GET 家庭组列表
PATH_GROUP_DEVICES = "/restapi/groups/{gid}/devices"    # GET 组内设备
PATH_DEVICE_EVENTS = "/api/devices/{did}/events"        # GET 设备事件(轮询)
PATH_DEVICE_ABILITIES = "/restapi/devices/{did}/abilities"  # GET 设备能力(电量/在线/RSSI等)
PATH_LOCK_USERS = "/api/locks/{did}/users"              # GET 门锁用户列表
PATH_LOCK_USER_ALIAS = "/api/locks/{did}/users/{user_type}/{number}/alias"  # PUT 修改用户别名

# 远程开锁 MFA token（同账号安全密码校验，用于 WebSocket Ctrl 指令 secureToken）
# POST https://h5.kiwik.cn/restapi/users/{user_id}/mfa/tokens
# header X-Kiwik-Client-Id, body {"auth_type":"secure_password","credential":"<6位安全密码>"}
KIWIK_H5 = "https://h5.kiwik.cn"
PATH_MFA_TOKENS = "/restapi/users/{user_id}/mfa/tokens"

# ------------------------------------------------------------------ 配置键
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_CLIENT_ID = "client_id"
CONF_USER_ID = "user_id"
CONF_WS_URL = "ws_url"
CONF_UNLOCK_PASSWORD = "unlock_password"
CONF_POLL_INTERVAL = "poll_interval"
CONF_CTRL_DATA = "ctrl_data"
CONF_AUTO_UNLOCK = "auto_unlock_on_request"

# ------------------------------------------------------------------ 默认值
DEFAULT_WS_URL = KIWIK_WS
DEFAULT_POLL_INTERVAL = 60
# USmartGo 应用的公共 API key（OAuth 客户端标识）。
# 实测：登录接口把 X-Kiwik-Client-Id 作为 API key 校验——缺失/随机/占位值均被拒（401），
# 仅已注册的应用 key 放行。该值是应用级公共标识（任何 USmartGo 客户端登录都携带它、
# 抓包即见），不是用户个人数据。登录成功后集成会从 session_token(JWT iss) 自动提取
# client_id 并保存到配置，后续登录优先使用保存值。
DEFAULT_CLIENT_ID = "vvwVSAXKa4NoTw1eejTNd3gXUtv3LorF"

# ------------------------------------------------------------------ 开锁方式映射
# 抓包实证：事件 data.lock_user.type 与 /api/locks/{did}/users 的 type 为字符串枚举。
UNLOCK_METHODS: dict[str, str] = {
    "FACE": "人脸",
    "FINGERPRINT": "指纹",
    "PASSWORD": "密码",
    "CARD": "刷卡",
    "KEY": "钥匙",
    "APP": "App 远程",
    "REMOTE": "远程开锁",
    "VOICE": "语音",
}
# 兼容社区旧协议的数字映射
UNLOCK_METHODS_LEGACY: dict[int, str] = {
    0: "门内",
    1: "指纹",
    2: "密码",
    3: "刷卡",
    4: "钥匙",
    5: "远程开锁",
    6: "人脸",
    7: "掌纹",
    8: "指静脉",
    9: "临时密码",
}
# 数字开锁方式 -> 云端用户类型枚举（用于反查用户别名）
LEGACY_TO_USER_TYPE: dict[int, str] = {
    1: "FINGERPRINT",
    2: "PASSWORD",
    3: "CARD",
    6: "FACE",
    7: "PALMPRINT",
    8: "FINGER_VEIN",
    9: "PASSWORD",
}

# WS 事件名（抓包实证：事件接口 name 字段）
WS_EVENT_UNLOCKED = "UNLOCKED"
WS_EVENT_LOCKED = "LOCKED"
WS_EVENT_REMOTE_UNLOCK = "REMOTE_UNLOCK"
WS_EVENT_LOCK_FROZEN = "LOCK_FINGERPRINT_FRONZEN"

# 心跳：连接建立后立即发送一次，之后每 HEARTBEAT_INTERVAL 秒一次，
# 每次刷新 header.messageId。实测服务端回 Pong。
HEARTBEAT_INTERVAL = 30
HEARTBEAT_MESSAGE = {
    "header": {"namespace": "Iot.Application", "name": "Ping", "payloadVersion": 1}
}

# 远程开锁指令（参考 XG520/kiwiot_ws 已验证的官方 H5 协议，本地生成无需抓包）
CMD_RMUNLK = 5132
CMD_CMDCACHE = 5638
CMD_DOORPW = 2063

# 需脱敏的敏感配置（diagnostics 用）
SENSITIVE_CONF = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_USER_ID,
    CONF_CLIENT_ID,
    CONF_UNLOCK_PASSWORD,
    CONF_CTRL_DATA,
}
