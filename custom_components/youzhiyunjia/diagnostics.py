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
            devices[str(did)] = {
                "type": device.get("type"),
                "name": device.get("name"),
                "state": (
                    coordinator.data.get("states", {})
                    .get(str(did), {})
                    .get("state")
                ),
            }

    return {
        "config": data,
        "options": options,
        "device_count": len(devices),
        "devices": devices,
    }
