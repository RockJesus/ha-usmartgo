"""诊断信息（敏感字段脱敏）。"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, SENSITIVE_CONF
from .coordinator import KiwikCoordinator


def _mask(value) -> str:
    s = str(value)
    if not s:
        return ""
    if len(s) <= 4:
        return "***"
    return f"{s[:2]}***{s[-2:]}"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    coordinator: KiwikCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    data = {
        key: (_mask(value) if key in SENSITIVE_CONF else value)
        for key, value in entry.data.items()
    }
    options = {
        key: (_mask(value) if key in SENSITIVE_CONF else value)
        for key, value in entry.options.items()
    }

    devices: dict = {}
    if coordinator and coordinator.data:
        for did, device in coordinator.data.get("devices", {}).items():
            state = (
                coordinator.data.get("states", {}).get(str(did), {})
                if isinstance(coordinator.data.get("states"), dict)
                else {}
            )
            abilities = (
                coordinator.data.get("abilities", {}).get(str(did), {})
                if isinstance(coordinator.data.get("abilities"), dict)
                else {}
            )
            users = (
                coordinator.data.get("users", {}).get(str(did), [])
                if isinstance(coordinator.data.get("users"), dict)
                else []
            )
            last = state.get("last_event") if isinstance(state, dict) else None
            devices[str(did)] = {
                "type": device.get("type"),
                "name": device.get("name"),
                "state": state.get("state") if isinstance(state, dict) else None,
                "optimistic": state.get("optimistic") if isinstance(state, dict) else None,
                "last_event": last.get("name") if isinstance(last, dict) else None,
                "last_event_at": last.get("created_at") if isinstance(last, dict) else None,
                "user_count": len(users) if isinstance(users, list) else None,
                "ability_count": len(abilities) if isinstance(abilities, dict) else None,
                "abilities": abilities,
            }

    return {
        "config": data,
        "options": options,
        "device_count": len(devices),
        "devices": devices,
        "ws_task_running": bool(
            coordinator and getattr(coordinator, "_ws_task", None)
            and not coordinator._ws_task.done()
        ),
    }
