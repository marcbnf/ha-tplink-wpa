"""The client package is imported as the top-level ``tddp`` package, as the CLI does."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
import sys

import pytest

INTEGRATION_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "tplink_plc"
if str(INTEGRATION_DIR) not in sys.path:
    sys.path.insert(0, str(INTEGRATION_DIR))

from tddp import TddpClient  # noqa: E402

from .fake_device import PASSWORD, FakeDevice  # noqa: E402


@pytest.fixture
async def device() -> AsyncIterator[FakeDevice]:
    dev = FakeDevice()
    await dev.start()
    yield dev
    await dev.stop()


@pytest.fixture
async def client(device: FakeDevice) -> AsyncIterator[TddpClient]:
    cli = TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=1.0)
    yield cli
    await cli.async_close()


@pytest.fixture(autouse=True)
def _allow_local_sockets(socket_enabled: None) -> None:
    """The client tests talk to a real TCP server on 127.0.0.1."""
