"""A fake TDDP device on 127.0.0.1, close enough to the real one to test the client.

* login as the real web interface: ``id=!`` gets a 401 with error code, state,
  failed-attempt counter, key and table; ``id=login_id(...)`` logs in, and that
  id is the session id; 10 failed attempts lock logins (state 1);
* the session is bound to the TCP connection that logged in;
* code 2 reads blocks, code 1 replaces a block; the client list (block
  13|1,0,0) is sent indexed and grouped by field, as the real device sends lists;
* knobs to drop connections, expire sessions, hang, use chunked encoding...
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import itertools
from urllib.parse import parse_qs, unquote, urlsplit

from tddp.crypto import login_id

PASSWORD = "Pa$$ w0rd/é"
PSK = "MyVerySecretWifiKey"
KEY = "Kx7Qp2Lm9Zr4Ab8Cd1Ef6Gh3Ij0Kl5Mn"  # 32 chars, like the device
TABLE = "".join(chr(33 + (i * 7) % 90) for i in range(255))  # 255 chars, like the device
CLIENTS_BLOCK = "13|1,0,0"
KEY2 = "Zq1Wx2Ec3Rv4Tb5Yn6Um7Ik8Ol9Pa0Sd"  # after another client asked for a challenge
TABLE2 = TABLE[::-1]
TOKEN = login_id(PASSWORD, KEY, TABLE)  # session id after a successful login


def default_blocks() -> dict[str, list[str]]:
    return {
        "32|2,0,0": ["bEnable 1", "cSsid Home", "cPskSecret " + PSK, "bSecCheck 0", "uChannel 6"],
        "33|2,1,0": ["bEnable 1", "cSsid Home-5G", "cPskSecret " + PSK, "bSecCheck 0", "cUsrPIN 12345670"],
    }


@dataclass
class FakeDevice:
    password: str = PASSWORD
    blocks: dict[str, list[str]] = field(default_factory=default_blocks)
    clients: list[dict[str, str]] = field(
        default_factory=lambda: [
            {"mac": "AA-BB-CC-00-00-01", "ip": "192.168.0.10", "online": "1"},
            {"mac": "AA-BB-CC-00-00-02", "ip": "192.168.0.11", "online": "1"},
            {"mac": "AA-BB-CC-00-00-03", "ip": "192.168.0.12", "online": "0"},
            {"mac": "00-00-00-00-00-00", "ip": "", "online": "0"},
        ]
    )
    # knobs
    drop_next: int = 0  # close the connection instead of answering the next N requests
    expire_next: bool = False  # reject the next token once (session expired)
    hang: bool = False  # never answer
    chunked: bool = False
    close_after_response: bool = False
    failed_logins: int = 0  # failed-attempt counter of the device
    rotate_key: bool = False  # another client asks for a challenge right after ours
    key: str = KEY
    table: str = TABLE
    # observations
    connections: int = 0
    logins: int = 0
    requests: list[tuple[int, int, str]] = field(default_factory=list)  # (conn, code, body)
    writes: list[str] = field(default_factory=list)
    rebooted: bool = False
    port: int = 0
    _server: asyncio.Server | None = None
    _conn_ids: itertools.count = field(default_factory=lambda: itertools.count(1))
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            self._server.close_clients()
            for task in self._tasks:
                task.cancel()
            await self._server.wait_closed()

    def block_fields(self, block_id: str) -> dict[str, str]:
        return dict(line.split(" ", 1) for line in self.blocks[block_id])

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        conn = next(self._conn_ids)
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        self.connections += 1
        token: str | None = None
        try:
            while True:
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except (asyncio.IncompleteReadError, ConnectionError):
                    return
                lines = head.decode().split("\r\n")
                path = lines[0].split(" ")[1]
                length = 0
                for line in lines[1:]:
                    if line.lower().startswith("content-length:"):
                        length = int(line.split(":")[1])
                body = (await reader.readexactly(length)).decode() if length else ""
                query = parse_qs(urlsplit(path).query, keep_blank_values=True)
                code = int(query["code"][0])
                raw_id = urlsplit(path).query.split("id=", 1)[1]
                self.requests.append((conn, code, body))

                if self.hang:
                    await asyncio.sleep(3600)
                if self.drop_next:
                    self.drop_next -= 1
                    return
                if code == 7:
                    state = 1 if self.failed_logins >= 10 else 3
                    challenge = (
                        f"00007\r\n{state:05d}\r\n{self.failed_logins:05d}\r\n{self.key}\r\n{self.table}\r\n"
                    )
                    if raw_id == "!" or state == 1:
                        await self._send(writer, 401, challenge + "00000\r\n")
                        if self.rotate_key and raw_id == "!":
                            self.rotate_key = False
                            self.key, self.table = KEY2, TABLE2
                    elif unquote(raw_id) == login_id(self.password, self.key, self.table):
                        token = unquote(raw_id)
                        self.logins += 1
                        self.failed_logins = 0
                        await self._send(writer, 200, "00000\r\n")
                    else:
                        self.failed_logins += 1
                        state = 1 if self.failed_logins >= 10 else 3
                        await self._send(
                            writer,
                            401,
                            f"00007\r\n{state:05d}\r\n{self.failed_logins:05d}\r\n{self.key}\r\n{self.table}\r\n",
                        )
                    continue
                if token is None or unquote(raw_id) != token or self.expire_next:
                    self.expire_next = False
                    token = None
                    await self._send(writer, 401, "")
                    continue
                if code == 2:
                    out = ["00000"]
                    for block_id in body.split("#"):
                        if block_id == CLIENTS_BLOCK:
                            out += [f"id {block_id}", *self._client_lines()]
                        elif block_id in self.blocks:
                            out += [f"id {block_id}", *self.blocks[block_id]]
                    await self._send(writer, 200, "\r\n".join(out) + "\r\n")
                elif code == 1:
                    self.writes.append(body)
                    rows = [r for r in body.split("\r\n") if r]
                    self.blocks[rows[0].removeprefix("id ")] = rows[1:]
                    await self._send(writer, 200, "00000\r\n")
                elif code == 6:
                    self.rebooted = True
                    return
                elif code == 11:
                    token = None
                    await self._send(writer, 200, "00000\r\n")
                else:
                    await self._send(writer, 404, "")
                if self.close_after_response:
                    return
        finally:
            writer.close()

    def _client_lines(self) -> list[str]:
        names = list(dict.fromkeys(k for c in self.clients for k in c))
        return [f"{n} {i} {c.get(n, '')}" for n in names for i, c in enumerate(self.clients)]

    async def _send(self, writer: asyncio.StreamWriter, status: int, body: str) -> None:
        data = body.encode()
        reason = {200: "OK", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found"}[status]
        headers = [f"HTTP/1.1 {status} {reason}", "Content-Type: text/plain"]
        if self.close_after_response:
            headers.append("Connection: close")
        if self.chunked:
            headers.append("Transfer-Encoding: chunked")
            half = len(data) // 2
            payload = (
                b"".join(
                    f"{len(part):x}\r\n".encode() + part + b"\r\n"
                    for part in (data[:half], data[half:])
                    if part
                )
                + b"0\r\n\r\n"
            )
        else:
            headers.append(f"Content-Length: {len(data)}")
            payload = data
        writer.write(("\r\n".join(headers) + "\r\n\r\n").encode() + payload)
        await writer.drain()
