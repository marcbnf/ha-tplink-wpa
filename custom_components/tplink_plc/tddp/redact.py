"""Masking of secrets in TDDP payloads, logs and captures.

A field is considered secret by name. The rules are deliberately broad: masking
a harmless field costs nothing, leaking a Wi-Fi key does.
"""

from __future__ import annotations

import re

MASK = "***"

# Known secret fields seen on TP-Link TDDP devices.
SECRET_FIELDS = frozenset(
    {"cPskSecret", "cPassWD", "cUsrPIN", "cApPin", "cRadiusKey", "cKeyVal", "powerlineKey"}
)

_SECRET_NAME_RE = re.compile(r"psk|passw|passwd|pwd|secret|wepkey|wpakey|radiuskey|keyval|token|cookie", re.I)
# "PIN"/"Pin" as a word part ("cUsrPIN", "bWpsPinEnable"), but not "Ping".
_PIN_RE = re.compile(r"(?:PIN|Pin)(?![a-z])")
# "cKey", "wepKey1", "key" ...
_KEY_RE = re.compile(r"(?:^|[a-z_])[Kk]ey\d*$")

_FIELD_LINE_RE = re.compile(r"^(\s*)([A-Za-z_]\w*)([ \t]+)(.*?)(\s*)$")
_QUERY_ID_RE = re.compile(r"([?&]id=)(?!!(?:[&\s\"']|$))[^&\s\"']+")
_HEADER_RE = re.compile(r"^(authorization|proxy-authorization|cookie|set-cookie)(\s*:\s*).*$", re.I)
_MAC_RE = re.compile(
    r"\b([0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2})"
    r"([:-])[0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}\b"
)


def is_secret_field(name: str) -> bool:
    """Return True if a field with this name may hold a secret."""
    return bool(
        name in SECRET_FIELDS or _SECRET_NAME_RE.search(name) or _PIN_RE.search(name) or _KEY_RE.search(name)
    )


def redact_line(line: str) -> str:
    """Mask one line of text (no line ending)."""
    if m := _HEADER_RE.match(line):
        return f"{m.group(1)}{m.group(2)}{MASK}"
    line = _QUERY_ID_RE.sub(lambda m: m.group(1) + MASK, line)
    m = _FIELD_LINE_RE.match(line)
    if m and m.group(4) and is_secret_field(m.group(2)):
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}{m.group(5)}"
    return line


def redact_text(text: str, *, mask_mac: bool = False) -> str:
    """Mask secrets in a TDDP body, an HTTP exchange or a log message.

    Session ids in query strings (``id=...``), auth/cookie headers and lines
    ``<secret field> <value>`` are masked. With ``mask_mac``, the last three
    bytes of MAC addresses are masked too (vendor prefix kept).
    """
    out = []
    for raw in text.splitlines(keepends=True):
        body = raw.rstrip("\r\n")
        ending = raw[len(body) :]
        line = redact_line(body)
        if mask_mac:
            line = _MAC_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}XX{m.group(2)}XX{m.group(2)}XX", line)
        out.append(line + ending)
    return "".join(out)
