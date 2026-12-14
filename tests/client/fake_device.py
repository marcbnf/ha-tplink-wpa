"""A fake TDDP device on 127.0.0.1, close enough to the real one to test the client.

* login in two steps (401 challenge, then scrambled password);
* the session token is bound to the TCP connection that logged in;
* code 2 reads blocks, code 1 replaces a block, codes 13/121 return records;
* knobs to drop connections, expire sessions, hang, use chunked encoding...
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import itertools
from urllib.parse import parse_qs, unquote, urlsplit

from tddp.crypto import js_encode, su_encrypt

PASSWORD = "Pa$$ w0rd/é"
PSK = "MyVerySecretWifiKey"
KEY = "Kx7Qp2Lm9Zr4"
TABLE = (
    "RDpbLfCPsJZ7fiv3Ln9PxWcLThvH4Ct8yQ5Mzz9Ur9tGIhNWEi0eJsUBpDJLVMXKOyhVF0"
    "j3jtCqQjZuYaM2HkOnVBOv8GVPNw2xBmRk8WAcpWs3w"
)
TOKEN = "t0k/en+=9"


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
            {"mac": "AA:BB:CC:00:00:01", "ip": "192.168.0.10"},
            {"mac": "AA:BB:CC:00:00:02", "ip": "192.168.0.11"},
        ]
    )
    # knobs
    drop_next: int = 0  # close the connection instead of answering the next N requests
    expire_next: bool = False  # reject the next token once (session expired)
    hang: bool = False  # never answer
    chunked: bool = False
    close_after_response: bool = False
    login_answer: str | None = None  # override the body of a successful login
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
                    if raw_id == "!":
                        await self._send(writer, 401, f"{KEY}\r\n{TABLE}\r\n")
                    elif raw_id == js_encode(su_encrypt(KEY, self.password, TABLE)):
                        token = TOKEN
                        self.logins += 1
                        await self._send(writer, 200, self.login_answer or f"00000\r\n{TOKEN}\r\n")
                    else:
                        await self._send(writer, 403, "00001\r\n")
                    continue
                if token is None or unquote(raw_id) != token or self.expire_next:
                    self.expire_next = False
                    token = None
                    await self._send(writer, 401, "")
                    continue
                if code == 2:
                    out = ["00000"]
                    for block_id in body.split("#"):
                        if block_id in self.blocks:
                            out += [f"id {block_id}", *self.blocks[block_id]]
                    await self._send(writer, 200, "\r\n".join(out) + "\r\n")
                elif code == 1:
                    self.writes.append(body)
                    rows = [r for r in body.split("\r\n") if r]
                    self.blocks[rows[0].removeprefix("id ")] = rows[1:]
                    await self._send(writer, 200, "00000\r\n")
                elif code == 13:
                    out = ["00000", "id 13|1,0,0"]
                    for client in self.clients:
                        out += [f"{k} {v}" for k, v in client.items()]
                    await self._send(writer, 200, "\r\n".join(out) + "\r\n")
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
