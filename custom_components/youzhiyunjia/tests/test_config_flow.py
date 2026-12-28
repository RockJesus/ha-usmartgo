"""config_flow 测试（mock 网络登录）。"""
import pytest
from homeassistant.core import HomeAssistant

from custom_components.youzhiyunjia import config_flow
from custom_components.youzhiyunjia.const import DOMAIN

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

LOGIN_INPUT = {
    "username": "13800000000",
    "password": "secret",
}


async def test_login_success_creates_entry(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def mock_login(hass, user_input):
        return {
            "access_token": "tok",
            "user_id": "user123456",
            "client_id": "testclientid1234567890123456789012",
        }

    monkeypatch.setattr(config_flow, "_async_login", mock_login)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == "form"
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], LOGIN_INPUT
    )
    assert result["type"] == "create_entry"
    assert result["title"] == "优智云家 UZEEK"
    assert result["data"]["user_id"] == "user123456"
    assert result["data"]["client_id"] == "testclientid1234567890123456789012"


async def test_login_invalid_auth(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def mock_login(hass, user_input):
        raise config_flow.InvalidAuth

    monkeypatch.setattr(config_flow, "_async_login", mock_login)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], LOGIN_INPUT
    )
    assert result["type"] == "form"
    assert result["errors"]["base"] == "invalid_auth"


async def test_login_cannot_connect(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def mock_login(hass, user_input):
        raise config_flow.CannotConnect

    monkeypatch.setattr(config_flow, "_async_login", mock_login)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], LOGIN_INPUT
    )
    assert result["type"] == "form"
    assert result["errors"]["base"] == "cannot_connect"
