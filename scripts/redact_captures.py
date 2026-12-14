#!/usr/bin/env python3
"""Mask secrets in captures of the TP-Link web interface before sharing them.

    python scripts/redact_captures.py raw/capture.har -o docs/reference/captures/
    python scripts/redact_captures.py raw/session.txt -o docs/reference/captures/
    python scripts/redact_captures.py --check docs/        # CI: fail if a secret remains

Supported inputs: HAR files (browser developer tools, "Export HAR") and text
files (raw HTTP, copied requests, tool output). Masked:

* session ids (``id=...`` in URLs), Cookie/Authorization headers;
* lines ``<field> <value>`` whose field may hold a secret (Wi-Fi key,
  passwords, WPS PIN...);
* the whole login exchange (``code=7``): the challenge and the scrambled
  password together reveal the password;
* the last three bytes of MAC addresses (``--keep-mac`` to keep them).

Always re-read the output before publishing it: no tool catches everything.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "tplink_plc"))

from tddp.redact import MASK, is_secret_field, redact_text

_LOGIN_URL_RE = re.compile(r"[?&]code=7(?:&|$)")
_FIELD_RE = re.compile(r"^\s*([A-Za-z_]\w*)[ \t]+(\S.*?)\s*$")
_ID_RE = re.compile(r"[?&]id=([^&\s\"']+)")
TEXT_SUFFIXES = {".txt", ".log", ".http", ".md", ".py", ".json", ".har", ".yaml", ".yml"}


def _walk(value: Any, mask_mac: bool) -> Any:
    if isinstance(value, str):
        return redact_text(value, mask_mac=mask_mac)
    if isinstance(value, list):
        return [_walk(v, mask_mac) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if (
                k in ("name", "value")
                and isinstance(value.get("name"), str)
                and is_secret_field(value["name"])
            ):
                out[k] = MASK if k == "value" else v
            else:
                out[k] = _walk(v, mask_mac)
        return out
    return value


def redact_har(data: dict[str, Any], mask_mac: bool) -> dict[str, Any]:
    """Redact a HAR document. Login exchanges are emptied."""
    for entry in data.get("log", {}).get("entries", []):
        url = entry.get("request", {}).get("url", "")
        if _LOGIN_URL_RE.search(url):
            entry["request"]["url"] = _ID_RE.sub(
                lambda m: m.group(0).replace(m.group(1), MASK) if m.group(1) != "!" else m.group(0), url
            )
            if "postData" in entry["request"]:
                entry["request"]["postData"]["text"] = MASK
            content = entry.get("response", {}).get("content", {})
            if "text" in content:
                content["text"] = f"{MASK} (login exchange removed)"
    return _walk(data, mask_mac)


def redact_file(src: Path, mask_mac: bool) -> str:
    text = src.read_text(encoding="utf-8", errors="replace")
    if src.suffix == ".har":
        return json.dumps(redact_har(json.loads(text), mask_mac), indent=2, ensure_ascii=False) + "\n"
    return redact_text(text, mask_mac=mask_mac)


def find_secrets(text: str) -> list[str]:
    """Return a description of each unmasked secret found in ``text``."""
    problems = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in _ID_RE.finditer(line):
            value = m.group(1)
            # "!" starts a login; "{...}" and "<...>" are placeholders in code and docs.
            if value not in ("!", MASK, "%2A%2A%2A") and not value.startswith(("{", "<")):
                problems.append(f"line {lineno}: session id in URL")
        m = _FIELD_RE.match(line)
        if (
            m
            and is_secret_field(m.group(1))
            and m.group(2) not in (MASK, '"***"', "***,")
            and re.match(r"^[\w\-+/=.:@!$%]{4,}$", m.group(2))
        ):
            problems.append(f"line {lineno}: value of secret field {m.group(1)}")
        if re.match(r"(?i)^\s*\"?(cookie|authorization)\"?\s*:\s*\"?(?!\*\*\*)\S", line):
            problems.append(f"line {lineno}: cookie/authorization header")
    return problems


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    if isinstance(value, dict):
        if isinstance(value.get("name"), str) and is_secret_field(value["name"]):
            return [f"{value['name']} {value.get('value', '')}"]
        return [s for v in value.values() for s in _strings(v)]
    return []


def find_secrets_in_file(path: Path) -> list[str]:
    """Like :func:`find_secrets`, looking inside JSON/HAR string values too."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix in (".har", ".json"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return find_secrets(text)
        problems = [p for s in _strings(data) for p in find_secrets(s)]
        if isinstance(data, dict):
            for entry in data.get("log", {}).get("entries", []):
                url = entry.get("request", {}).get("url", "")
                content = entry.get("response", {}).get("content", {}).get("text", "")
                if _LOGIN_URL_RE.search(url) and content and not content.startswith(MASK):
                    problems.append("login exchange (code=7) not removed")
        return problems
    return find_secrets(text)


def check(paths: list[Path]) -> int:
    failures = 0
    for root in paths:
        if root.is_file():
            files = [root]
        else:  # raw/ folders are git-ignored and expected to hold secrets
            files = sorted(
                p for p in root.rglob("*") if p.is_file() and "raw" not in p.relative_to(root).parts
            )
        for path in files:
            if path.suffix not in TEXT_SUFFIXES:
                continue
            for problem in find_secrets_in_file(path):
                print(f"{path}: {problem}")
                failures += 1
    if failures:
        print(f"{failures} possible secret(s) found: run scripts/redact_captures.py on these files.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument(
        "-o", "--output", type=Path, help="output folder (default: next to input, *.redacted)"
    )
    parser.add_argument("--keep-mac", action="store_true", help="do not mask MAC addresses")
    parser.add_argument("--check", action="store_true", help="only report unmasked secrets (exit 1 if any)")
    args = parser.parse_args(argv)
    if args.check:
        return check(args.paths)
    for src in args.paths:
        out_text = redact_file(src, mask_mac=not args.keep_mac)
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
            dst = args.output / src.name
        else:
            dst = src.with_name(f"{src.stem}.redacted{src.suffix}")
        if dst.resolve() == src.resolve():
            parser.error(f"refusing to overwrite {src}")
        dst.write_text(out_text, encoding="utf-8")
        remaining = find_secrets_in_file(dst)
        print(
            f"{src} -> {dst}"
            + (f"  (check by hand: {len(remaining)} suspicious line(s))" if remaining else "")
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
