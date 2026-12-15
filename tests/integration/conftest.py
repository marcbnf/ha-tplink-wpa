"""Fixtures for the integration tests: the TDDP client is mocked."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import CONF_HOST, CONF_PASSWORD
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tplink_plc.const import CONF_PROFILE, DOMAIN

HOST = "192.168.0.100"
PASSWORD = "secret-password"
MAC = "50:c7:bf:12:34:56"
B24, B5, LED = "33|1,1,0", "33|2,1,0", "112|1,0,0"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
def blocks() -> dict[str, dict[str, str]]:
    return {
        B24: {"bEnable": "1", "cSsid": "Home"},
        B5: {"bEnable": "1", "cSsid": "Home-5G"},
        LED: {"enable": "1", "ledScheduleEnable": "0", "flag": "0"},
    }


@pytest.fixture
def mock_client(blocks: dict[str, dict[str, str]]) -> Iterator[MagicMock]:
    """A TddpClient mock, returned for every client created by the integration."""
    client = MagicMock()
    client.host = HOST

    async def read_blocks(ids: list[str]) -> dict[str, dict[str, str]]:
        return {b: dict(blocks[b]) for b in ids if b in blocks}

    client.async_read_blocks = AsyncMock(side_effect=read_blocks)
    client.async_update_fields = AsyncMock(return_value=True)
    client.async_read_records = AsyncMock(return_value=None)
    client.async_connect = AsyncMock()
    client.async_reboot = AsyncMock()
    client.async_close = AsyncMock()
    client.async_disconnect = AsyncMock()
    client.clear_pause = MagicMock()
    with patch("custom_components.tplink_plc.TddpClient", return_value=client):
        yield client


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"TL-WPA7617 ({HOST})",
        unique_id=MAC,
        data={CONF_HOST: HOST, CONF_PASSWORD: PASSWORD, CONF_PROFILE: "tl-wpa7617"},
    )


def options(**kwargs: Any) -> dict[str, Any]:
    return {"scan_interval": 60, "experimental": False, **kwargs}
