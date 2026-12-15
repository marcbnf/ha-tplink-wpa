"""TddpClient against the fake device."""

from __future__ import annotations

import asyncio
import logging
import socket
import time

import pytest

from tddp import (
    CannotConnect,
    ForbiddenOperation,
    InvalidAuth,
    LoginBlocked,
    SessionInUse,
    TddpClient,
    UnexpectedResponse,
)
from tddp.crypto import js_encode, login_id

from .fake_device import KEY, PASSWORD, PSK, TABLE, TOKEN, FakeDevice

B24, B5 = "32|2,0,0", "33|2,1,0"


async def test_login_and_read(client: TddpClient, device: FakeDevice) -> None:
    data = await client.async_read_blocks([B24, B5])
    assert data[B5]["bEnable"] == "1"
    assert data[B24]["cSsid"] == "Home"
    # secrets never leave the client
    for fields in data.values():
        assert "cPskSecret" not in fields
        assert "cUsrPIN" not in fields
    assert device.logins == 1


async def test_session_bound_to_one_connection(client: TddpClient, device: FakeDevice) -> None:
    for _ in range(5):
        await client.async_read_blocks([B5])
    assert device.connections == 1
    assert device.logins == 1
    assert {conn for conn, _, _ in device.requests} == {1}


async def test_wrong_password(device: FakeDevice) -> None:
    async with TddpClient("127.0.0.1", "wrong", port=device.port, timeout=1) as cli:
        with pytest.raises(InvalidAuth):
            await cli.async_login()
        with pytest.raises(InvalidAuth):
            await cli.async_read_blocks([B5])


async def test_wrong_password_reports_attempts_left(device: FakeDevice) -> None:
    async with TddpClient("127.0.0.1", "wrong", port=device.port, timeout=1) as cli:
        with pytest.raises(InvalidAuth, match="9 attempt"):
            await cli.async_login()
    assert device.failed_logins == 1


async def test_refuses_last_attempt(device: FakeDevice) -> None:
    device.failed_logins = 9  # one attempt left: a mistake would lock the device for 2 hours
    async with TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=1) as cli:
        with pytest.raises(LoginBlocked, match="1 login attempt"):
            await cli.async_login()
    assert device.failed_logins == 9
    assert [code for _, code, _ in device.requests] == [7]  # only the challenge was sent


async def test_locked_device(device: FakeDevice) -> None:
    device.failed_logins = 10
    async with TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=1) as cli:
        with pytest.raises(LoginBlocked, match="locked"):
            await cli.async_login()


async def test_successful_login_resets_counter(client: TddpClient, device: FakeDevice) -> None:
    device.failed_logins = 7
    await client.async_login()
    assert device.failed_logins == 0


async def test_login_debug_log_shows_shape_only(
    client: TddpClient, device: FakeDevice, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await client.async_login()
    assert (
        "Login challenge: HTTP 401, lines ['00007', '00003', '00000', '<32 chars>', '<255 chars>'"
        in caplog.text
    )


async def test_unreachable() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # bound but not listening: connection refused
        async with TddpClient("127.0.0.1", PASSWORD, port=port, timeout=0.5) as cli:
            with pytest.raises(CannotConnect):
                await cli.async_read_blocks([B5])


async def test_reconnects_once_after_drop(client: TddpClient, device: FakeDevice) -> None:
    await client.async_read_blocks([B5])
    device.drop_next = 1
    data = await client.async_read_blocks([B5])
    assert data[B5]["bEnable"] == "1"
    assert device.connections == 2
    assert device.logins == 2


async def test_gives_up_after_second_drop(client: TddpClient, device: FakeDevice) -> None:
    await client.async_read_blocks([B5])
    device.drop_next = 2
    with pytest.raises(CannotConnect):
        await client.async_read_blocks([B5])
    # and recovers on the next call
    assert (await client.async_read_blocks([B5]))[B5]["bEnable"] == "1"


def _long_ago(client: TddpClient) -> None:
    """Pretend the last accepted request is old: a rejection then means expiry."""
    client._last_ok = time.monotonic() - 3600


async def test_relogin_when_session_expires(client: TddpClient, device: FakeDevice) -> None:
    await client.async_read_blocks([B5])
    _long_ago(client)
    device.expire_next = True
    assert (await client.async_read_blocks([B5]))[B5]["bEnable"] == "1"
    assert device.logins == 2
    assert device.connections == 2  # new session on a new connection


async def test_steps_aside_when_session_taken(client: TddpClient, device: FakeDevice) -> None:
    """The web interface logged in (single session): polls stop, user actions take over."""
    await client.async_read_blocks([B5])
    device.expire_next = True  # our session ended just after a successful request
    with pytest.raises(SessionInUse) as err:
        await client.async_read_blocks([B5])
    assert err.value.retry_after > 500
    with pytest.raises(SessionInUse):
        await client.async_read_blocks([B5])
    assert device.logins == 1  # the other user was not logged out
    assert await client.async_update_fields(B5, {"bEnable": "0"})
    assert device.logins == 2
    assert (await client.async_read_blocks([B5]))[B5]["bEnable"] == "0"


async def test_logs_in_again_after_yield_time(device: FakeDevice) -> None:
    async with TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=1, yield_time=0) as cli:
        await cli.async_read_blocks([B5])
        device.expire_next = True
        with pytest.raises(SessionInUse):
            await cli.async_read_blocks([B5])
        assert (await cli.async_read_blocks([B5]))[B5]["bEnable"] == "1"
        assert device.logins == 2


async def test_login_retries_with_new_key(client: TddpClient, device: FakeDevice) -> None:
    """Another client asked for a challenge between ours and our answer."""
    device.rotate_key = True
    await client.async_login()
    assert device.logins == 1
    assert device.failed_logins == 0  # reset by the successful retry


async def test_wrong_password_not_retried_without_new_key(device: FakeDevice) -> None:
    async with TddpClient("127.0.0.1", "wrong", port=device.port, timeout=1) as bad:
        with pytest.raises(InvalidAuth):
            await bad.async_login()
    assert device.failed_logins == 1


async def test_timeout(device: FakeDevice) -> None:
    device.hang = True
    async with TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=0.2) as cli:
        with pytest.raises(CannotConnect):
            await cli.async_read_blocks([B5])


@pytest.mark.parametrize(("chunked", "close"), [(True, False), (False, True)])
async def test_http_variants(device: FakeDevice, chunked: bool, close: bool) -> None:
    device.chunked, device.close_after_response = chunked, close
    async with TddpClient("127.0.0.1", PASSWORD, port=device.port, timeout=1) as cli:
        if close:
            # A device closing after each answer cannot keep a session: reported clearly.
            with pytest.raises(UnexpectedResponse):
                await cli.async_read_blocks([B5])
        else:
            assert (await cli.async_read_blocks([B5]))[B5]["bEnable"] == "1"


async def test_requests_are_serialized(client: TddpClient, device: FakeDevice) -> None:
    results = await asyncio.gather(*(client.async_read_blocks([B5]) for _ in range(10)))
    assert all(r[B5]["bEnable"] == "1" for r in results)
    assert device.connections == 1


async def test_update_fields_read_modify_write(client: TddpClient, device: FakeDevice) -> None:
    before = list(device.blocks[B5])
    written = await client.async_update_fields(
        B5, {"bEnable": "0"}, set_if_present={"bSecCheck": "1", "bMissing": "1"}
    )
    assert written
    after = device.blocks[B5]
    assert device.block_fields(B5)["bEnable"] == "0"
    assert device.block_fields(B5)["bSecCheck"] == "1"
    # every other line untouched, key kept, no field added
    changed = {i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b}
    assert changed == {0, 3}
    assert device.block_fields(B5)["cPskSecret"] == PSK
    assert device.writes[0].startswith(f"id {B5}\r\n") and device.writes[0].endswith("\r\n")
    # other block untouched
    assert device.block_fields(B24)["bEnable"] == "1"


async def test_update_fields_noop(client: TddpClient, device: FakeDevice) -> None:
    assert not await client.async_update_fields(B5, {"bEnable": "1"})
    assert device.writes == []


async def test_update_fields_refusals(client: TddpClient, device: FakeDevice) -> None:
    with pytest.raises(ForbiddenOperation):
        await client.async_update_fields(B5, {"cPskSecret": "x"})
    with pytest.raises(ForbiddenOperation):
        await client.async_update_fields(B5, {"bEnable": "0"}, set_if_present={"cUsrPIN": "1"})
    with pytest.raises(UnexpectedResponse):
        await client.async_update_fields(B5, {"bNotThere": "1"})
    with pytest.raises(ValueError):
        await client.async_update_fields(B5, {"bEnable": "0\r\nbEvil 1"})
    with pytest.raises(ValueError):
        await client.async_update_fields("33; rm", {"bEnable": "0"})
    assert device.writes == []


@pytest.mark.parametrize("code", [0, 1, 3, 4, 5, 6, 7, 9, 10, 11, 13, 121])
async def test_forbidden_codes(client: TddpClient, device: FakeDevice, code: int) -> None:
    with pytest.raises(ForbiddenOperation):
        await client.async_read_code(code)
    assert all(c not in (0, 5) for _, c, _ in device.requests)


async def test_read_records(client: TddpClient) -> None:
    records = await client.async_read_records("13|1,0,0")
    assert records is not None
    assert [r["mac"] for r in records][:3] == ["AA-BB-CC-00-00-01", "AA-BB-CC-00-00-02", "AA-BB-CC-00-00-03"]
    assert records[2]["online"] == "0"
    assert await client.async_read_records("99|1,0,0") is None


async def test_reboot(client: TddpClient, device: FakeDevice) -> None:
    await client.async_reboot()
    assert device.rebooted


async def test_close_logs_out(client: TddpClient, device: FakeDevice) -> None:
    await client.async_read_blocks([B5])
    await client.async_close()
    assert device.requests[-1][1] == 11


async def test_disconnect_does_not_log_out(client: TddpClient, device: FakeDevice) -> None:
    """The web interface shares the session id: a logout could end its session."""
    await client.async_read_blocks([B5])
    await client.async_disconnect()
    assert all(code != 11 for _, code, _ in device.requests)
    assert (await client.async_read_blocks([B5]))[B5]["bEnable"] == "1"


async def test_clear_pause_logs_in_again(client: TddpClient, device: FakeDevice) -> None:
    await client.async_read_blocks([B5])
    device.expire_next = True
    with pytest.raises(SessionInUse):
        await client.async_read_blocks([B5])
    client.clear_pause()
    assert (await client.async_read_blocks([B5]))[B5]["bEnable"] == "1"
    assert device.logins == 2


async def test_no_secret_in_logs(
    client: TddpClient, device: FakeDevice, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await client.async_read_blocks([B24, B5])
    await client.async_update_fields(B5, {"bEnable": "0"})
    _long_ago(client)
    device.expire_next = True
    await client.async_read_blocks([B5])
    device.rotate_key = True
    await client.async_login()
    async with TddpClient("127.0.0.1", "wrong-password", port=device.port, timeout=1) as bad:
        with pytest.raises(InvalidAuth):
            await bad.async_login()
    text = caplog.text
    assert "bEnable" in text  # debug logs are there...
    for secret in (
        PASSWORD,
        "wrong-password",
        PSK,
        "12345670",
        TOKEN,
        js_encode(TOKEN),
        KEY,
        TABLE,
        js_encode(login_id(PASSWORD, KEY, TABLE)),
    ):
        assert secret not in text  # ...but no secret


async def test_login_status_sends_no_password(client: TddpClient, device: FakeDevice) -> None:
    device.failed_logins = 7
    assert await client.async_login_status() == (3, 7, 3)
    assert [code for _, code, _ in device.requests] == [7]
    assert device.failed_logins == 7
