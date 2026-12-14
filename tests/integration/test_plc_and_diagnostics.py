"""Powerline sensors (with a complete test profile) and redacted diagnostics."""

from __future__ import annotations

from collections.abc import Iterator
import json
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tplink_plc.const import PROFILES_DIR
from custom_components.tplink_plc.diagnostics import async_get_config_entry_diagnostics
from custom_components.tplink_plc.tddp.profile import parse_profile
from custom_components.tplink_plc.tddp.protocol import parse_response

from .conftest import HOST, MAC, PASSWORD

PLC_ANSWER = (
    "00000\r\nid 121|1,0,0\r\n"
    "cMac AA:BB:CC:00:00:01\r\ncName Living\r\nuTx 512\r\nuRx 480\r\n"
    "cMac AA:BB:CC:00:00:02\r\ncName Office\r\nuTx 300\r\nuRx 250\r\n"
)


@pytest.fixture(autouse=True)
def plc_profile() -> Iterator[None]:
    data = json.loads((PROFILES_DIR / "tl-wpa7617.json").read_text())
    data["plc"].update(
        status="captured", id_field="cMac", name_field="cName", tx_rate_field="uTx", rx_rate_field="uRx"
    )
    profile = parse_profile(data)
    with patch(
        "custom_components.tplink_plc.async_get_profiles", AsyncMock(return_value={profile.id: profile})
    ):
        yield


async def test_plc_sensors(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    mock_client.async_read_code.return_value = parse_response(PLC_ANSWER)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.tl_wpa7617_powerline_network").state == "on"
    assert hass.states.get("sensor.tl_wpa7617_powerline_devices").state == "2"
    tx = hass.states.get("sensor.tl_wpa7617_powerline_tx_rate_to_living")
    assert float(tx.state) == 512
    assert tx.attributes["unit_of_measurement"] == "Mbit/s"
    assert float(hass.states.get("sensor.tl_wpa7617_powerline_rx_rate_from_office").state) == 250


async def test_diagnostics_redacted(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    mock_client.async_read_code.return_value = parse_response(PLC_ANSWER)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diag)
    for secret in (PASSWORD, HOST, MAC, "Home-5G", "AA:BB:CC:00:00:01", "Living"):
        assert secret not in text
    assert diag["profile"] == "tl-wpa7617"
    assert diag["blocks"]["33|2,1,0"]["bEnable"] == "1"
