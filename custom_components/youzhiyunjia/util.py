"""纯函数工具：事件类型/文案/图片地址/用户别名解析。

集中放置便于事件、门锁、传感器、相机等平台复用，也便于单元测试。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .const import LEGACY_TO_USER_TYPE, UNLOCK_METHODS, UNLOCK_METHODS_LEGACY

# 状态类事件（会改变门锁锁定状态）
UNLOCK_EVENT_NAMES = frozenset({
    "UNLOCKED",
    "DOOR_UNLOCKED",
    "EMERGENCY_UNLOCK",
    "LOCK_INDOOR_BUTTON_UNLOCK",
    "LOCK_INDOOR_LEVER_UNLOCK",
    "LOCK_UNLOCKED_BY_LEVER",
    "DOOR_LOCK_UNLOCKED_KNOB",
})
LOCK_EVENT_NAMES = frozenset({
    "LOCKED",
    "DOOR_LOCKED",
    "LOCK_INDOOR_BUTTON_LOCK",
    "LOCK_INDOOR_LEVER_LOCK",
    "LOCK_TIMED_LOCK",
    "LOCK_AUTO_LOCKED",
    "LOCK_LOCKED_BY_LEVER",
})

# 事件中文文案（来自 App 前端事件表，覆盖常用门锁事件）
EVENT_LABELS: dict[str, str] = {
    "UNLOCKED": "开锁",
    "LOCKED": "上锁",
    "DOOR_UNLOCKED": "门已开锁",
    "DOOR_LOCKED": "门已上锁",
    "EMERGENCY_UNLOCK": "紧急开锁",
    "REMOTE_UNLOCK": "远程开锁",
    "LOCK_INDOOR_BUTTON_UNLOCK": "门内按键开锁",
    "LOCK_INDOOR_BUTTON_LOCK": "门内按键上锁",
    "LOCK_INDOOR_LEVER_UNLOCK": "门内把手开锁",
    "LOCK_INDOOR_LEVER_LOCK": "门内把手上锁",
    "LOCK_UNLOCKED_BY_LEVER": "把手开锁",
    "LOCK_LOCKED_BY_LEVER": "把手上锁",
    "LOCK_TIMED_LOCK": "定时上锁",
    "LOCK_AUTO_LOCKED": "自动上锁",
    "DOOR_LOCK_UNLOCKED_KNOB": "旋钮开锁",
    "DOOR_BELL_RING": "门铃呼叫",
    "HUMAN_WANDERING": "有人徘徊",
    "HUMAN_LINGERING": "有人逗留",
    "HUMAN_TRAILING": "有人尾随",
    "STRANGER_DETECTED": "陌生人徘徊",
    "DOORWAY_MOTION_DETECTED": "门口有人移动",
    "FAKE_FACE_DETECTED": "疑似假脸",
    "LOCK_ADD_USER": "添加用户",
    "LOCK_INIT_USER": "初始化用户",
    "LOCK_DEL_USER": "删除用户",
    "LOCK_CLEAR_USER": "清空用户",
    "LOW_BATTERY": "低电量",
    "LOCK_VERIFIED_BUT_NOT_UNLOCKED": "验证通过但未开锁",
    "LOCK_FINGERPRINT_FRONZEN": "指纹尝试过多已冻结",
    "LOCK_FACE_FRONZEN": "人脸尝试过多已冻结",
    "LOCK_PASSWORD_FRONZEN": "密码错误过多已冻结",
    "LOCK_CARD_FRONZEN": "刷卡错误过多已冻结",
    "LOCK_KEY_FRONZEN": "钥匙错误过多已冻结",
    "LOCK_REMOTE_FRONZEN": "远程开锁失败过多已冻结",
    "LOCK_FRONZEN": "门锁已冻结",
    "LOCK_TESLA_ALERT": "门锁告警",
    "LOCK_FINGERPRINT_ALERT": "指纹告警",
    "LOCK_PASSWORD_ALERT": "密码告警",
    "LOCK_CARD_ALERT": "刷卡告警",
    "LOCK_FACE_ALERT": "人脸告警",
    "LOCK_PALMPRINT_ALERT": "掌纹告警",
    "LOCK_IRIS_ALERT": "虹膜告警",
    "LOCK_FINGER_VEIN_ALERT": "指静脉告警",
    "LOCK_PALM_VEIN_ALERT": "掌静脉告警",
    "SYSTEM_LOCKED": "系统锁定",
    "DEVICE_ABNORMAL": "设备异常",
    "DOOR_UNCLOSED": "门未关",
    "DOOR_REMAIN_OPEN": "门长时间未关",
    "DOOR_STUCK": "门卡住",
    "DOOR_KNOCK": "敲门",
    "FIRE_ALARM": "火警",
    "SMOKE_DETECTED": "烟雾告警",
    "OVER_TEMPERATURE": "温度过高",
    "SOS": "SOS 紧急呼叫",
    "KIDNAP": "挟持告警",
    "KIDNAPPING_ALERT": "挟持告警",
    "LOCK_KEY_FORGOTTEN": "钥匙未拔",
    "LOCK_KEYHOLE_UNCOVERED": "钥匙孔盖打开",
    "LOCK_KEYHOLE_COVERED": "钥匙孔盖关闭",
    "LOCK_KEY_INSERTED": "插入钥匙",
    "CHILD_LOCK_ENABLED": "童锁开启",
    "CHILD_LOCK_DISABLED": "童锁关闭",
    "LOCK_DOOR_REMIND": "门锁提醒",
    "LOCK_NORMAL_OPEN_ON": "常开模式开启",
    "LOCK_NORMAL_OPEN_OFF": "常开模式关闭",
    "DEVICE_VIDEO_CALL": "视频呼叫",
    "DEVICE_VIDEO_CALL_HUNG_UP": "视频通话结束",
    "DEVICE_TRIGGERED": "设备联动触发",
    "UVC_LIGHT_ON": "紫外灯开启",
    "UVC_LIGHT_OFF": "紫外灯关闭",
    "ARMED_DOOR_LOCK_UNLOCKED": "布防状态下门锁被打开",
    "DOOR_LOCK_ARMED": "门锁布防",
    "DOOR_LOCK_DISARMED": "门锁撤防",
    "OTHER_EVENTS": "其他事件",
}

# 事件类型（HA EventEntity 的 event_type 取值）
EVENT_TYPE_BY_NAME: dict[str, str] = {
    "UNLOCKED": "unlocked",
    "DOOR_UNLOCKED": "unlocked",
    "EMERGENCY_UNLOCK": "unlocked",
    "LOCK_INDOOR_BUTTON_UNLOCK": "unlocked",
    "LOCK_INDOOR_LEVER_UNLOCK": "unlocked",
    "LOCK_UNLOCKED_BY_LEVER": "unlocked",
    "DOOR_LOCK_UNLOCKED_KNOB": "unlocked",
    "LOCKED": "locked",
    "DOOR_LOCKED": "locked",
    "LOCK_INDOOR_BUTTON_LOCK": "locked",
    "LOCK_INDOOR_LEVER_LOCK": "locked",
    "LOCK_TIMED_LOCK": "locked",
    "LOCK_AUTO_LOCKED": "locked",
    "LOCK_LOCKED_BY_LEVER": "locked",
    "REMOTE_UNLOCK": "remote_unlock",
    "DOOR_BELL_RING": "doorbell",
    "HUMAN_WANDERING": "human_detected",
    "HUMAN_LINGERING": "human_detected",
    "HUMAN_TRAILING": "human_detected",
    "STRANGER_DETECTED": "human_detected",
    "DOORWAY_MOTION_DETECTED": "human_detected",
    "FAKE_FACE_DETECTED": "human_detected",
    "LOCK_ADD_USER": "user_added",
    "LOCK_INIT_USER": "user_added",
    "LOCK_DEL_USER": "user_removed",
    "LOCK_CLEAR_USER": "user_removed",
    "LOW_BATTERY": "low_battery",
    "LOCK_VERIFIED_BUT_NOT_UNLOCKED": "unlock_failed",
    "DOOR_UNCLOSED": "door_ajar",
    "DOOR_REMAIN_OPEN": "door_ajar",
    "DOOR_STUCK": "door_ajar",
    "FIRE_ALARM": "fire_alarm",
    "SMOKE_DETECTED": "fire_alarm",
    "OVER_TEMPERATURE": "fire_alarm",
    "SOS": "emergency",
    "KIDNAP": "emergency",
    "KIDNAPPING_ALERT": "emergency",
    "CHILD_LOCK_ENABLED": "child_lock",
    "CHILD_LOCK_DISABLED": "child_lock",
}

EVENT_TYPES: list[str] = [
    "unlocked",
    "locked",
    "remote_unlock",
    "doorbell",
    "human_detected",
    "user_added",
    "user_removed",
    "low_battery",
    "unlock_failed",
    "locked_out",
    "alert",
    "door_ajar",
    "fire_alarm",
    "emergency",
    "child_lock",
    "key_event",
    "other",
]

_KEY_EVENT_NAMES = {
    "LOCK_KEY_FORGOTTEN",
    "LOCK_KEYHOLE_UNCOVERED",
    "LOCK_KEYHOLE_COVERED",
    "LOCK_KEY_INSERTED",
}


def normalize_method(value: Any) -> str | None:
    """把开锁方式（字符串枚举/数字/数字字符串）规范为中文文案。"""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        if value.isdigit():
            return UNLOCK_METHODS_LEGACY.get(int(value), value)
        return UNLOCK_METHODS.get(value, value)
    if isinstance(value, int):
        return UNLOCK_METHODS_LEGACY.get(value, str(value))
    return str(value)


def method_to_user_type(value: Any) -> str | None:
    """把事件里的开锁方式转换为用户类型枚举，用于反查别名。"""
    if value is None:
        return None
    if isinstance(value, int):
        return LEGACY_TO_USER_TYPE.get(value)
    if isinstance(value, str):
        if value.isdigit():
            return LEGACY_TO_USER_TYPE.get(int(value))
        return value
    return None


def event_type_for(name: str | None, level: str | None = None) -> str:
    """根据原始事件名与级别返回标准化事件类型。"""
    if not name:
        return "other"
    if name == "REMOTE_UNLOCK" and level == "CRITICAL":
        return "doorbell"
    if name in EVENT_TYPE_BY_NAME:
        return EVENT_TYPE_BY_NAME[name]
    upper = name.upper()
    if "FRONZEN" in upper or "FROZEN" in upper:
        return "locked_out"
    if upper.endswith("_ALERT") or upper in {"SYSTEM_LOCKED", "DEVICE_ABNORMAL"}:
        return "alert"
    if upper in _KEY_EVENT_NAMES:
        return "key_event"
    return "other"


def event_label(name: str | None, level: str | None = None) -> str:
    """事件中文显示文案。"""
    if not name:
        return "未知事件"
    if name == "REMOTE_UNLOCK" and level == "CRITICAL":
        return "门铃呼叫"
    if name in EVENT_LABELS:
        return EVENT_LABELS[name]
    upper = name.upper()
    if "FRONZEN" in upper or "FROZEN" in upper:
        return "门锁已冻结"
    if upper.endswith("_ALERT"):
        return "门锁告警"
    return name


def event_is_unlock(name: str | None, level: str | None = None) -> bool:
    if not name:
        return False
    if name == "REMOTE_UNLOCK":
        return level != "CRITICAL"
    return name in UNLOCK_EVENT_NAMES


def event_is_lock(name: str | None) -> bool:
    return bool(name) and name in LOCK_EVENT_NAMES


def event_image_uri(event: dict[str, Any] | None) -> str | None:
    """从事件中提取抓拍图片地址（兼容 image_uri / image_url / image.uri）。"""
    if not isinstance(event, dict):
        return None
    data = event.get("data") or {}
    if not isinstance(data, dict):
        return None
    for candidate in (
        data.get("image_uri"),
        data.get("image_url"),
        (data.get("image") or {}).get("uri") if isinstance(data.get("image"), dict) else None,
    ):
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            return candidate
    return None


def find_user(
    users: list[dict[str, Any]] | None,
    method_value: Any,
    user_id: Any,
) -> dict[str, Any] | None:
    """按开锁方式与用户编号在门锁用户列表里查找对应用户。"""
    if not users:
        return None
    user_type = method_to_user_type(method_value)
    target = str(user_id) if user_id is not None else None
    for user in users:
        if not isinstance(user, dict):
            continue
        if user_type and user.get("type") != user_type:
            continue
        if target is not None and str(user.get("number")) != target:
            continue
        return user
    return None


def event_summary(
    event: dict[str, Any] | None,
    users: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把事件整理为便于展示的摘要（用于事件属性/传感器/总线事件）。"""
    if not isinstance(event, dict):
        return {}
    name = event.get("name")
    level = event.get("level")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    lock_user = data.get("lock_user") if isinstance(data.get("lock_user"), dict) else {}
    user_id = lock_user.get("id")
    method_raw = lock_user.get("type")
    user = find_user(users, method_raw, user_id)
    alias = user.get("alias") if isinstance(user, dict) else None
    return {
        "event_name": name,
        "event_type": event_type_for(name, level),
        "event_label": event_label(name, level),
        "level": level,
        "created_at": event.get("created_at"),
        "user_id": user_id,
        "user_alias": alias,
        "method": normalize_method(method_raw),
        "image_url": event_image_uri(event),
    }


def parse_timestamp(raw: Any) -> datetime | None:
    """解析 ISO 时间字符串，统一返回带时区的 datetime。"""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
