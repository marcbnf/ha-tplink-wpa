"""Command line tool to explore a device, without Home Assistant.

Run from ``custom_components/tplink_plc``::

    TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 login
    TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 read "33|2,1,0" "32|2,0,0"
    TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 code 13
    python -m tddp profiles

Only reads: nothing is ever written to the device. Secret fields are shown as
``***`` and MAC addresses are partly masked (``--show-mac`` to keep them), so
the output can be pasted in an issue.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
from pathlib import Path
import sys

from .client import TddpClient
from .errors import TddpError
from .profile import ProfileError, load_profiles
from .protocol import TddpResponse, read_body
from .redact import MASK, is_secret_field, redact_text

PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"


def _print_response(resp: TddpResponse, mask_mac: bool) -> None:
    if resp.status is not None:
        print(f"status {resp.status}")
    for section in resp.sections:
        if section.header:
            print(section.header)
        for key, value in section.items():
            shown = MASK if is_secret_field(key) and value else value
            print(redact_text(f"{key} {shown}", mask_mac=mask_mac))
        print()


async def _run(args: argparse.Namespace) -> int:
    if args.command == "status":
        async with TddpClient(args.host, "", port=args.port) as client:
            state, failed, left = await client.async_login_status()
        print(f"login state {state}, failed attempts {failed}, attempts left {left}")
        return 0
    password = os.environ.get("TPLINK_PASSWORD") or getpass.getpass("Device password: ")
    mask_mac = not args.show_mac
    async with TddpClient(args.host, password, port=args.port) as client:
        if args.command == "login":
            await client.async_login()
            print("login OK")
        elif args.command == "read":
            resp = await client.async_read_code(2, read_body(tuple(args.blocks)))
            _print_response(resp, mask_mac)
        elif args.command == "code":
            resp = await client.async_read_code(args.code, args.body)
            _print_response(resp, mask_mac)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tddp", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--host", default=os.environ.get("TPLINK_HOST"))
    parser.add_argument("--port", type=int, default=80)
    parser.add_argument("--show-mac", action="store_true", help="do not mask MAC addresses")
    parser.add_argument("--debug", action="store_true", help="debug logs (secrets masked)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="login attempts left (sends no password)")
    sub.add_parser("login", help="test the password")
    p = sub.add_parser("read", help="read blocks (code 2)")
    p.add_argument("blocks", nargs="+", metavar="BLOCK", help="block id, e.g. '33|2,1,0'")
    p = sub.add_parser("code", help="read-only request (codes 2, 13, 121)")
    p.add_argument("code", type=int)
    p.add_argument("--body", default="")
    sub.add_parser("profiles", help="validate the bundled profiles")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING)

    if args.command == "profiles":
        try:
            profiles = load_profiles(PROFILES_DIR)
        except ProfileError as err:
            print(f"invalid profile: {err}", file=sys.stderr)
            return 1
        for profile in profiles.values():
            print(f"{profile.id}: {profile.name}")
        return 0
    if not args.host:
        parser.error("--host (or TPLINK_HOST) is required")
    try:
        return asyncio.run(_run(args))
    except (TddpError, ValueError) as err:
        print(f"error: {type(err).__name__}: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
