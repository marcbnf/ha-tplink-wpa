"""Password scrambling used by the TP-Link web interface login (code 7)."""

from urllib.parse import quote

# Characters left untouched by JavaScript's encodeURIComponent.
_JS_SAFE = "-_.!~*'()"
_PAD = 187


def js_encode(value: str) -> str:
    """Percent-encode like JavaScript's ``encodeURIComponent``."""
    return quote(value, safe=_JS_SAFE)


def su_encrypt(key: str, password: str, table: str) -> str:
    """Scramble ``password`` with the challenge ``key`` and lookup ``table``.

    Port of the web interface's ``securityEncode``: both strings are padded
    with code 187, XOR-ed character by character, and each result picks a
    character in ``table``.
    """
    if not table:
        raise ValueError("empty lookup table")
    out = []
    for i in range(max(len(key), len(password))):
        a = ord(key[i]) if i < len(key) else _PAD
        b = ord(password[i]) if i < len(password) else _PAD
        out.append(table[(a ^ b) % len(table)])
    return "".join(out)
