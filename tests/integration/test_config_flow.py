"""Config flow: user, manual profile, errors, reauth, reconfigure, options."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tplink_plc.const import CONF_PROFILE, DOMAIN, PROFILES_DIR
from custom_components.tplink_plc.device import DeviceIdentity, ProbeResult
from custom_components.tplink_plc.tddp import CannotConnect, InvalidAuth, UnexpectedResponse
from custom_components.tplink_plc.tddp.profile import load_profiles

from .conftest import HOST, MAC, PASSWORD

PROFILE = load_profiles(PROFILES_DIR)["tl-wpa7617"]
USER_INPUT = {CONF_HOST: HOST, CONF_PASSWORD: PASSWORD}


@pytest.fixture
def probe() -> Iterator[AsyncMock]:
    with patch(
        "custom_components.tplink_plc.config_flow.async_probe",
        AsyncMock(return_value=ProbeResult(PROFILE, DeviceIdentity(mac=MAC))),
    ) as mock:
        yield mock


@pytest.fixture(autouse=True)
def no_setup() -> Iterator[None]:
    with patch("custom_components.tplink_plc.async_setup_entry", AsyncMock(return_value=True)):
        yield


async def test_user_flow_detected(hass: HomeAssistant, probe: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"TL-WPA7617 ({HOST})"
    assert result["data"] == {**USER_INPUT, CONF_PROFILE: "tl-wpa7617"}
    assert result["result"].unique_id == MAC


async def test_user_flow_serial_as_unique_id(hass: HomeAssistant, probe: AsyncMock) -> None:
    """Without a MAC address, the device id (deviceId on the TL-WPA7617) is the unique id."""
    probe.return_value = ProbeResult(PROFILE, DeviceIdentity(serial="0123456789AB"))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "0123456789ab"


async def test_user_flow_manual_profile(hass: HomeAssistant, probe: AsyncMock) -> None:
    probe.side_effect = [ProbeResult(None, DeviceIdentity()), ProbeResult(PROFILE, DeviceIdentity())]
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "profile"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PROFILE: "tl-wpa7617"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id is None
    assert probe.await_args_list[1].args[3] == "tl-wpa7617"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CannotConnect, "cannot_connect"),
        (InvalidAuth, "invalid_auth"),
        (UnexpectedResponse, "unexpected_response"),
        (RuntimeError, "unknown"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, probe: AsyncMock, error: type[Exception], key: str
) -> None:
    probe.side_effect = error
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": key}
    probe.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(
    hass: HomeAssistant, probe: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_already_configured_new_host(
    hass: HomeAssistant, probe: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_HOST: "10.0.0.9"}
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    assert config_entry.data[CONF_HOST] == "10.0.0.9"  # same MAC: address updated


async def test_reauth(hass: HomeAssistant, probe: AsyncMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    probe.side_effect = InvalidAuth
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PASSWORD: "bad"})
    assert result["errors"] == {"base": "invalid_auth"}
    probe.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PASSWORD: "new"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_PASSWORD] == "new"


async def test_reconfigure(hass: HomeAssistant, probe: AsyncMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "10.0.0.9"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_HOST] == "10.0.0.9"
    assert config_entry.data[CONF_PASSWORD] == PASSWORD  # kept when left empty


async def test_reconfigure_wrong_device(
    hass: HomeAssistant, probe: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    probe.return_value = ProbeResult(PROFILE, DeviceIdentity(mac="00:11:22:33:44:55"))
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "10.0.0.9"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "wrong_device"
    assert config_entry.data[CONF_HOST] == HOST


async def test_options(hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 120.0, "experimental": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {"scan_interval": 120, "experimental": True}


async def test_user_flow_login_blocked(hass: HomeAssistant, probe: AsyncMock) -> None:
    from custom_components.tplink_plc.tddp import LoginBlocked

    probe.side_effect = LoginBlocked("only 1 login attempt(s) left")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "login_blocked"}
