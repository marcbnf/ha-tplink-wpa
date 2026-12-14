"""Asynchronous TDDP client: one persistent TCP connection, serialized requests.

The device ties the web session to the TCP connection that logged in, so the
client keeps a single HTTP/1.1 keep-alive connection open and sends every
request on it, one at a time (``asyncio.Lock``): these devices are slow and
easily upset by parallel requests.

Recovery policy, per request:

* connection dropped (EOF, reset, timeout): reconnect, log in again and retry
  the request once;
* session rejected (HTTP 401/403 on a non-login request; to be confirmed on
  hardware): open a new connection, log in again and retry once.

Safety rules enforced here, whatever the profile says:

* code 0 (shell command) and code 5 (factory reset) are never sent;
* writes (code 1) only go through :meth:`TddpClient.async_update_fields`, a
  read-modify-write that changes existing, non-secret fields only;
* generic reads are limited to :data:`READ_CODES`;
* passwords, tokens and secret fields are never logged, and secret fields are
  stripped from everything the client returns.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
import contextlib
from dataclasses import dataclass
import logging
from types import TracebackType
from typing import Final, Self

from .crypto import js_encode, su_encrypt
from .errors import (
    CannotConnect,
    ForbiddenOperation,
    InvalidAuth,
    TddpError,
    UnexpectedResponse,
)
from .protocol import TddpResponse, parse_response, read_body, validate_block_id
from .redact import is_secret_field, redact_text

_LOGGER = logging.getLogger(__name__)

CODE_WRITE: Final = 1
CODE_READ: Final = 2
CODE_FACTORY_RESET: Final = 5
CODE_REBOOT: Final = 6
CODE_LOGIN: Final = 7
CODE_LOGOUT: Final = 11
CODE_SHELL: Final = 0

#: Codes the client refuses to send, ever.
FORBIDDEN_CODES: Final = frozenset({CODE_SHELL, CODE_FACTORY_RESET})
#: Codes allowed for generic reads (block read, connected devices, powerline info).
#: Adding a code here needs a review: other TDDP codes can upload firmware,
#: restore a configuration or change the password.
READ_CODES: Final = frozenset({CODE_READ, 13, 121})

DEFAULT_PORT: Final = 80
DEFAULT_TIMEOUT: Final = 10.0
MAX_BODY: Final = 1024 * 1024
USER_AGENT: Final = "Mozilla/5.0 (compatible; ha-tplink-plc)"


class _ConnectionLost(Exception):
    """Internal: the TCP connection is unusable."""


@dataclass(slots=True)
class _HttpResponse:
    status: int
    body: str
    keep_alive: bool


def _non_empty_lines(body: str) -> list[str]:
    return [line for line in body.replace("\r", "").split("\n") if line]


def _shape(resp: _HttpResponse, lines: list[str]) -> str:
    """Describe an answer without its contents (login answers hold secrets).

    Only line lengths are given, plus the first line when it is a numeric
    status code (e.g. 00000), which is not secret.
    """
    code = f", code {lines[0]}" if lines and lines[0].isdigit() and len(lines[0]) <= 6 else ""
    return (
        f"HTTP {resp.status}, {len(lines)} line(s) of length {[len(line) for line in lines][:5]}"
        f"{code}, keep-alive {resp.keep_alive}"
    )


class TddpClient:
    """Client for one device. Create one per device and reuse it."""

    def __init__(
        self,
        host: str,
        password: str,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._host = host
        self._port = port
        self._password = password
        self._timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._token: str | None = None
        self._lock = asyncio.Lock()

    @property
    def host(self) -> str:
        """Host name or address of the device."""
        return self._host

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.async_close()

    # ------------------------------------------------------------------ public

    async def async_login(self) -> None:
        """Connect and log in now (used to test credentials)."""
        async with self._lock:
            await self._close_transport()
            await self._ensure_session()

    async def async_connect(self) -> None:
        """Make sure a session is open (reuses the current one if any)."""
        async with self._lock:
            await self._ensure_session()

    async def async_read_blocks(self, block_ids: Sequence[str]) -> dict[str, dict[str, str]]:
        """Read several blocks in one request. Secret fields are dropped.

        Blocks missing from the answer are missing from the result.
        """
        if not block_ids:
            return {}
        body = read_body(tuple(block_ids))
        async with self._lock:
            resp = await self._call(CODE_READ, body)
        parsed = self._parse_ok(resp, CODE_READ)
        out: dict[str, dict[str, str]] = {}
        for block_id in block_ids:
            if (block := parsed.block(block_id)) is not None:
                out[block_id] = block.fields()
        return out

    async def async_read_code(self, code: int, body: str = "") -> TddpResponse:
        """Send a read-only request (code in :data:`READ_CODES`) and parse the answer.

        Secrets are still present in the returned raw sections: use
        ``fields()`` / ``records()`` which drop them.
        """
        if code not in READ_CODES:
            raise ForbiddenOperation(f"code {code} is not an allowed read code")
        async with self._lock:
            resp = await self._call(code, body)
        return self._parse_ok(resp, code)

    async def async_update_fields(
        self,
        block_id: str,
        changes: Mapping[str, str],
        *,
        set_if_present: Mapping[str, str] | None = None,
    ) -> bool:
        """Read a block, change some fields, write it back. Return True if written.

        ``changes`` must name fields present exactly once in the block.
        ``set_if_present`` fields are changed only if the block has them.
        Secret fields cannot be changed. The block (which may contain the
        Wi-Fi key) only lives in local variables during the call.
        """
        validate_block_id(block_id)
        wanted = dict(changes)
        for name in (*wanted, *(set_if_present or {})):
            if is_secret_field(name):
                raise ForbiddenOperation(f"refusing to write secret field {name!r}")
        if not wanted:
            return False
        async with self._lock:
            resp = await self._call(CODE_READ, block_id)
            parsed = self._parse_ok(resp, CODE_READ)
            block = parsed.block(block_id)
            if block is None:
                raise UnexpectedResponse(f"block {block_id} missing from answer")
            current = block.fields(include_secrets=True)
            for name in wanted:
                if name not in current:
                    raise UnexpectedResponse(f"field {name!r} not found in block {block_id}")
            for name, value in (set_if_present or {}).items():
                if name in current:
                    wanted[name] = value
            if all(current.get(name) == value for name, value in wanted.items()):
                _LOGGER.debug("Block %s already up to date", block_id)
                return False
            new_block = block.with_changes(wanted)
            _LOGGER.debug("Writing block %s, fields %s", block_id, sorted(wanted))
            resp = await self._call(CODE_WRITE, new_block.serialize(), log_body=False)
            self._parse_ok(resp, CODE_WRITE)
        return True

    async def async_reboot(self) -> None:
        """Ask the device to reboot (code 6). The connection is closed afterwards."""
        async with self._lock:
            try:
                await self._ensure_session()
                await self._http_post(self._path(CODE_REBOOT), "")
            except _ConnectionLost:
                # The device may drop the connection as soon as it reboots.
                _LOGGER.debug("Connection closed after reboot request")
            finally:
                await self._close_transport()

    async def async_close(self) -> None:
        """Log out (best effort) and close the connection."""
        async with self._lock:
            if self._token is not None and self._writer is not None:
                with contextlib.suppress(_ConnectionLost, TddpError, OSError):
                    await self._http_post(self._path(CODE_LOGOUT), "")
            await self._close_transport()

    # --------------------------------------------------------------- internals

    def _path(self, code: int) -> str:
        return f"/?code={code}&asyn=0&id={self._token}"

    def _parse_ok(self, resp: _HttpResponse, code: int) -> TddpResponse:
        if resp.status != 200:
            raise UnexpectedResponse(f"code {code}: HTTP {resp.status}")
        parsed = parse_response(resp.body)
        if not parsed.ok:
            raise UnexpectedResponse(f"code {code}: device status {parsed.status}")
        return parsed

    async def _call(self, code: int, body: str, *, log_body: bool = True) -> _HttpResponse:
        """Send one request with the session token; recover once. Lock must be held."""
        if code in FORBIDDEN_CODES:
            raise ForbiddenOperation(f"code {code} is never sent")
        if code == CODE_LOGIN:
            raise ForbiddenOperation("use async_login")
        for attempt in (1, 2):
            try:
                await self._ensure_session()
                resp = await self._http_post(self._path(code), body)
            except _ConnectionLost as err:
                await self._close_transport()
                if attempt == 1:
                    _LOGGER.debug("Connection lost (%s), reconnecting once", err)
                    continue
                raise CannotConnect(f"connection to {self._host} lost: {err}") from err
            if resp.status in (401, 403):
                await self._close_transport()
                if attempt == 1:
                    _LOGGER.debug("Session rejected (HTTP %s), logging in again", resp.status)
                    continue
                raise UnexpectedResponse(f"code {code}: session rejected after a new login")
            if log_body and _LOGGER.isEnabledFor(logging.DEBUG):
                _LOGGER.debug(
                    "code %s -> HTTP %s, body:\n%s", code, resp.status, redact_text(resp.body)[:2000]
                )
            else:
                _LOGGER.debug("code %s -> HTTP %s", code, resp.status)
            return resp
        raise AssertionError("unreachable")  # pragma: no cover

    async def _ensure_session(self) -> None:
        """Connect and log in if needed. Lock must be held."""
        if self._writer is None or self._writer.is_closing():
            await self._connect()
        if self._token is None:
            await self._login()

    async def _connect(self) -> None:
        await self._close_transport()
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), self._timeout
            )
        except (OSError, TimeoutError) as err:
            raise CannotConnect(f"cannot connect to {self._host}:{self._port}: {err}") from err
        _LOGGER.debug("Connected to %s:%s", self._host, self._port)

    async def _login(self) -> None:
        """Two-step login on the current connection (code 7). Never logs contents."""
        resp = await self._http_post(f"/?code={CODE_LOGIN}&asyn=0&id=!", "")
        lines = _non_empty_lines(resp.body)
        _LOGGER.debug("Login challenge: %s", _shape(resp, lines))
        if resp.status != 401 or len(lines) < 2 or not lines[1]:
            raise UnexpectedResponse(f"unexpected login challenge: {_shape(resp, lines)}")
        if not resp.keep_alive:
            raise UnexpectedResponse("device closed the connection during login")
        encoded = js_encode(su_encrypt(lines[0], self._password, lines[1]))
        resp = await self._http_post(f"/?code={CODE_LOGIN}&asyn=0&id={encoded}", "")
        lines = _non_empty_lines(resp.body)
        _LOGGER.debug("Login answer: %s", _shape(resp, lines))
        if resp.status in (401, 403):
            raise InvalidAuth("the device rejected the password")
        if resp.status != 200 or len(lines) < 2:
            # Not a clear refusal: report the shape instead of blaming the password.
            raise UnexpectedResponse(f"unexpected login answer: {_shape(resp, lines)}")
        self._token = js_encode(lines[1])
        _LOGGER.debug("Logged in to %s", self._host)
        if not resp.keep_alive:
            # The session is bound to this connection: it cannot survive.
            raise UnexpectedResponse("device closed the connection after login")

    async def _http_post(self, path: str, body: str) -> _HttpResponse:
        """One HTTP/1.1 POST on the persistent connection."""
        if self._reader is None or self._writer is None:
            raise _ConnectionLost("not connected")
        data = body.encode()
        head = (
            f"POST {path} HTTP/1.1\r\n"
            f"Host: {self._host}\r\n"
            f"User-Agent: {USER_AGENT}\r\n"
            "Accept: text/plain, */*; q=0.01\r\n"
            "Content-Type: text/plain;charset=UTF-8\r\n"
            f"Content-Length: {len(data)}\r\n"
            f"Origin: http://{self._host}\r\n"
            f"Referer: http://{self._host}/\r\n"
            "X-Requested-With: XMLHttpRequest\r\n"
            "Connection: keep-alive\r\n\r\n"
        ).encode()
        try:
            self._writer.write(head + data)
            await asyncio.wait_for(self._writer.drain(), self._timeout)
            resp = await asyncio.wait_for(self._read_response(self._reader), self._timeout)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as err:
            raise _ConnectionLost(type(err).__name__) from err
        if not resp.keep_alive:
            # The server will close: the session dies with the connection.
            await self._close_transport()
        return resp

    @staticmethod
    async def _read_response(reader: asyncio.StreamReader) -> _HttpResponse:
        raw_head = await reader.readuntil(b"\r\n\r\n")
        head_lines = raw_head.decode("latin-1").split("\r\n")
        parts = head_lines[0].split(" ", 2)
        if len(parts) < 2 or not parts[0].startswith("HTTP/") or not parts[1].isdigit():
            raise _ConnectionLost("malformed HTTP status line")
        version, status = parts[0], int(parts[1])
        headers: dict[str, str] = {}
        for line in head_lines[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
        connection = headers.get("connection", "").lower()
        keep_alive = connection != "close" if version == "HTTP/1.1" else connection == "keep-alive"

        if "chunked" in headers.get("transfer-encoding", "").lower():
            chunks = bytearray()
            while True:
                size_line = await reader.readuntil(b"\r\n")
                try:
                    size = int(size_line.split(b";")[0].strip(), 16)
                except ValueError as err:
                    raise _ConnectionLost("malformed chunk size") from err
                if size == 0:
                    await reader.readuntil(b"\r\n")  # end of (empty) trailers
                    break
                if len(chunks) + size > MAX_BODY:
                    raise _ConnectionLost("body too large")
                chunks += await reader.readexactly(size)
                await reader.readexactly(2)
            raw_body = bytes(chunks)
        elif "content-length" in headers:
            try:
                length = int(headers["content-length"])
            except ValueError as err:
                raise _ConnectionLost("malformed Content-Length") from err
            if length < 0 or length > MAX_BODY:
                raise _ConnectionLost("body too large")
            raw_body = await reader.readexactly(length)
        else:
            raw_body = await reader.read(MAX_BODY)
            keep_alive = False
        return _HttpResponse(status, raw_body.decode("utf-8", "replace"), keep_alive)

    async def _close_transport(self) -> None:
        self._token = None
        writer, self._writer, self._reader = self._writer, None, None
        if writer is None:
            return
        writer.close()
        with contextlib.suppress(OSError, TimeoutError):
            await asyncio.wait_for(writer.wait_closed(), 2)
