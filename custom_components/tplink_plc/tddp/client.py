"""Asynchronous TDDP client: one persistent TCP connection, serialized requests.

The client keeps a single HTTP/1.1 keep-alive connection open, logs in once
and sends every request on it with the session id, one at a time
(``asyncio.Lock``): these devices are slow and easily upset by parallel
requests. A new connection always starts with a new login.

The device locks logins for 2 hours after 10 failed attempts: the client reads
the attempt counter of the login challenge and refuses to send a password when
only one attempt is left (:class:`LoginBlocked`).

Recovery policy, per request:

* connection dropped (EOF, reset, timeout): reconnect, log in again and retry
  the request once;
* session rejected (HTTP 401/403 on a non-login request): the device has a
  single session, and a login from elsewhere (the web interface) ends ours.
  If our session worked less than :data:`TAKEOVER_WINDOW` ago, someone took it:
  the client steps aside for ``yield_time`` seconds (:class:`SessionInUse`)
  so as not to log that user out. Otherwise the session simply expired: log in
  again and retry once. Writes and reboots asked by the user always take the
  session back;
* a login answer that is a 401 carrying a new key and table is retried once
  with them, as the web interface does (the key changes when another client
  asks for a login challenge).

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
import time
from types import TracebackType
from typing import Final, Self

from .crypto import js_encode, login_id
from .errors import (
    CannotConnect,
    ForbiddenOperation,
    InvalidAuth,
    LoginBlocked,
    SessionInUse,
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
#: Codes allowed for generic reads: only the block read. Every value the web
#: interface shows is a block read with code 2 (13 is CHGMODE, 121 a block id).
#: Adding a code here needs a review: other TDDP codes can upload firmware,
#: restore a configuration or change the password.
READ_CODES: Final = frozenset({CODE_READ})

DEFAULT_PORT: Final = 80
DEFAULT_TIMEOUT: Final = 10.0
MAX_BODY: Final = 1024 * 1024
USER_AGENT: Final = "Mozilla/5.0 (compatible; ha-tplink-wpa)"

# Login states sent after the error code of a 401 answer (modules/login/localLogin).
LOGIN_SESSIONS_FULL: Final = 0
LOGIN_LOCKED: Final = 1
LOGIN_ATTEMPTS: Final = (3, 5)  # the next field counts failed attempts
MAX_LOGIN_ATTEMPTS: Final = 10  # then the device locks logins for 2 hours

#: A session rejected less than this many seconds after a successful request
#: was taken by another client, not expired.
TAKEOVER_WINDOW: Final = 300.0
#: How long the client leaves the device to the other client by default.
DEFAULT_YIELD_TIME: Final = 600.0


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
    """Describe an answer without its contents (login answers hold the key and table).

    Short numeric lines (status codes, counters) are shown, other lines only
    by their length.
    """
    shown = [line if line.isdigit() and len(line) <= 6 else f"<{len(line)} chars>" for line in lines[:6]]
    return f"HTTP {resp.status}, lines {shown}, keep-alive {resp.keep_alive}"


@dataclass(slots=True)
class _AuthInfo:
    """Fields of a 401 login answer: error code, state, counter, key, table."""

    state: int | None
    count: int | None
    key: str | None
    table: str | None

    @classmethod
    def parse(cls, lines: list[str]) -> _AuthInfo:
        def num(i: int) -> int | None:
            return int(lines[i]) if len(lines) > i and lines[i].isdigit() else None

        key = lines[3] if len(lines) > 4 else None
        table = lines[4] if len(lines) > 4 else None
        return cls(num(1), num(2), key or None, table or None)

    @property
    def remaining(self) -> int | None:
        """Login attempts left before the lock, when the device says it."""
        if self.state in LOGIN_ATTEMPTS and self.count is not None:
            return max(MAX_LOGIN_ATTEMPTS - self.count, 0)
        return None

    def blocked_reason(self) -> str | None:
        if self.state == LOGIN_LOCKED:
            return "logins are locked after too many failed attempts (up to 2 hours)"
        if self.state == LOGIN_SESSIONS_FULL:
            return "the device has too many open sessions"
        return None


class TddpClient:
    """Client for one device. Create one per device and reuse it."""

    def __init__(
        self,
        host: str,
        password: str,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
        yield_time: float = DEFAULT_YIELD_TIME,
    ) -> None:
        self._host = host
        self._yield_time = yield_time
        self._last_ok: float | None = None  # monotonic time of the last accepted request
        self._paused_until = 0.0  # no new login before this time, unless taking over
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
        """Connect and log in now (used to test credentials). Takes the session."""
        async with self._lock:
            await self._close_transport()
            await self._ensure_session(take_over=True)

    async def async_login_status(self) -> tuple[int | None, int | None, int | None]:
        """Ask for a login challenge only (no password sent).

        Return (state, failed attempts, attempts left), each None when unknown.
        """
        async with self._lock:
            await self._close_transport()
            await self._connect()
            try:
                resp = await self._http_post(f"/?code={CODE_LOGIN}&asyn=0&id=!", "")
            except _ConnectionLost as err:
                raise CannotConnect(f"connection to {self._host} lost: {err}") from err
            finally:
                await self._close_transport()
        info = _AuthInfo.parse(_non_empty_lines(resp.body))
        return info.state, info.count, info.remaining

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

    async def async_read_records(self, block_id: str) -> list[dict[str, str]] | None:
        """Read a list block (connected devices...) as records. Secret fields are dropped.

        None when the block is missing from the answer.
        """
        body = read_body((block_id,))
        async with self._lock:
            resp = await self._call(CODE_READ, body)
        block = self._parse_ok(resp, CODE_READ).block(block_id)
        return None if block is None else block.records()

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
            resp = await self._call(CODE_READ, block_id, take_over=True)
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
            resp = await self._call(CODE_WRITE, new_block.serialize(), log_body=False, take_over=True)
            self._parse_ok(resp, CODE_WRITE)
        return True

    async def async_reboot(self) -> None:
        """Ask the device to reboot (code 6). The connection is closed afterwards."""
        async with self._lock:
            try:
                await self._ensure_session(take_over=True)
                # Same request as the web interface (modules/index rebootProxy).
                await self._http_post(self._path(CODE_REBOOT, asyn=1), "")
            except _ConnectionLost:
                # The device may drop the connection as soon as it reboots.
                _LOGGER.debug("Connection closed after reboot request")
            finally:
                await self._close_transport()

    async def async_disconnect(self) -> None:
        """Close the connection without logging out.

        The device keeps a single session and the web interface computes the
        same session id as this client: a logout could end the browser's session.
        """
        async with self._lock:
            await self._close_transport()

    def clear_pause(self) -> None:
        """Forget a pending step-aside: the next request may log in again."""
        self._paused_until = 0.0

    async def async_close(self) -> None:
        """Log out (best effort) and close the connection."""
        async with self._lock:
            if self._token is not None and self._writer is not None:
                with contextlib.suppress(_ConnectionLost, TddpError, OSError):
                    await self._http_post(self._path(CODE_LOGOUT), "")
            await self._close_transport()

    # --------------------------------------------------------------- internals

    def _path(self, code: int, *, asyn: int = 0) -> str:
        return f"/?code={code}&asyn={asyn}&id={self._token}"

    def _parse_ok(self, resp: _HttpResponse, code: int) -> TddpResponse:
        if resp.status != 200:
            raise UnexpectedResponse(f"code {code}: HTTP {resp.status}")
        parsed = parse_response(resp.body)
        if not parsed.ok:
            raise UnexpectedResponse(f"code {code}: device status {parsed.status}")
        return parsed

    async def _call(
        self, code: int, body: str, *, log_body: bool = True, take_over: bool = False
    ) -> _HttpResponse:
        """Send one request with the session token; recover once. Lock must be held.

        ``take_over``: log in even while stepping aside for another client
        (user actions); polls leave the session to the other client.
        """
        if code in FORBIDDEN_CODES:
            raise ForbiddenOperation(f"code {code} is never sent")
        if code == CODE_LOGIN:
            raise ForbiddenOperation("use async_login")
        for attempt in (1, 2):
            try:
                await self._ensure_session(take_over=take_over)
                resp = await self._http_post(self._path(code), body)
            except _ConnectionLost as err:
                await self._close_transport()
                if attempt == 1:
                    _LOGGER.debug("Connection lost (%s), reconnecting once", err)
                    continue
                raise CannotConnect(f"connection to {self._host} lost: {err}") from err
            if resp.status in (401, 403):
                await self._close_transport()
                now = time.monotonic()
                taken = self._last_ok is not None and now - self._last_ok < TAKEOVER_WINDOW
                self._last_ok = None
                if taken and not take_over:
                    self._paused_until = now + self._yield_time
                    raise self._session_in_use()
                if attempt == 1:
                    _LOGGER.debug("Session rejected (HTTP %s), logging in again", resp.status)
                    continue
                raise UnexpectedResponse(f"code {code}: session rejected after a new login")
            self._last_ok = time.monotonic()
            if log_body and _LOGGER.isEnabledFor(logging.DEBUG):
                _LOGGER.debug(
                    "code %s -> HTTP %s, body:\n%s", code, resp.status, redact_text(resp.body)[:2000]
                )
            else:
                _LOGGER.debug("code %s -> HTTP %s", code, resp.status)
            return resp
        raise AssertionError("unreachable")  # pragma: no cover

    async def _ensure_session(self, *, take_over: bool = False) -> None:
        """Connect and log in if needed. Lock must be held."""
        if self._token is None and not take_over and time.monotonic() < self._paused_until:
            raise self._session_in_use()
        if self._writer is None or self._writer.is_closing():
            await self._connect()
        if self._token is None:
            await self._login()

    def _session_in_use(self) -> SessionInUse:
        left = max(self._paused_until - time.monotonic(), 0.0)
        return SessionInUse(
            f"another client (the web interface?) is using the device's only session; "
            f"next try in {left / 60:.0f} min",
            retry_after=left,
        )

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
        """Log in (code 7) as the web interface does. Never logs the key, table or ids.

        1. ``id=!`` gets a 401 answer: error code, state, counter, key, table;
        2. ``id=<login_id(password, key, table)>``: 200 on success, and that id
           is then the session id of every request.
        """
        resp = await self._http_post(f"/?code={CODE_LOGIN}&asyn=0&id=!", "")
        lines = _non_empty_lines(resp.body)
        _LOGGER.debug("Login challenge: %s", _shape(resp, lines))
        if resp.status != 401 or not lines:
            raise UnexpectedResponse(f"unexpected login challenge: {_shape(resp, lines)}")
        info = _AuthInfo.parse(lines)
        if reason := info.blocked_reason():
            raise LoginBlocked(reason)
        if info.key is None or info.table is None:
            raise UnexpectedResponse(f"login challenge without key: {_shape(resp, lines)}")
        if info.remaining is not None and info.remaining <= 1:
            raise LoginBlocked(
                f"only {info.remaining} login attempt(s) left before the device locks logins "
                "for 2 hours: log in once from the web interface to reset the counter"
            )
        if not resp.keep_alive:
            raise UnexpectedResponse("device closed the connection during login")

        for attempt in (1, 2):
            token = js_encode(login_id(self._password, info.key, info.table))
            resp = await self._http_post(f"/?code={CODE_LOGIN}&asyn=0&id={token}", "")
            lines = _non_empty_lines(resp.body)
            _LOGGER.debug("Login answer: %s", _shape(resp, lines))
            if resp.status != 401:
                break
            answer = _AuthInfo.parse(lines)
            if reason := answer.blocked_reason():
                raise LoginBlocked(reason)
            # Like the web interface: a refusal that brings a new key and table
            # is retried once with them (the key changed under us).
            retry = (
                attempt == 1
                and answer.key is not None
                and answer.table is not None
                and (answer.key, answer.table) != (info.key, info.table)
                and (answer.remaining is None or answer.remaining > 1)
                and resp.keep_alive
            )
            if not retry:
                left = f" ({answer.remaining} attempt(s) left)" if answer.remaining is not None else ""
                raise InvalidAuth(f"the device rejected the password{left}")
            _LOGGER.debug("Login refused with a new key, retrying once with it")
            info = answer
        if resp.status == 403:
            raise InvalidAuth("the device rejected the password")
        if resp.status != 200:
            raise UnexpectedResponse(f"unexpected login answer: {_shape(resp, lines)}")
        # If the device closed the connection, the next request reconnects
        # and logs in again (a correct password does not count as an attempt).
        self._token = token
        self._last_ok = time.monotonic()
        self._paused_until = 0.0
        _LOGGER.debug("Logged in to %s", self._host)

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
