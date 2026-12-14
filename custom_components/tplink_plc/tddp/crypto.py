"""Password scrambling of the TP-Link web interface login (code 7).

Port of ``$.su.encrypt`` from the device's ``js/su/su.fun.js``, and of the
login steps of ``modules/main/main.js`` and ``modules/login/localLogin/models.js``:

1. the password field is scrambled with the built-in key and table
   (``doEncrypt``);
2. the result is scrambled again with the key and table sent by the device in
   its 401 answer; that value is both the login ``id`` and the session id.
"""

from urllib.parse import quote

# Characters left untouched by JavaScript's encodeURIComponent ($.su.encodePara).
_JS_SAFE = "-_.!~*'()"
_PAD = 187

#: Built-in key and lookup table of $.su.encrypt (constants of the web interface).
DEFAULT_KEY = "RDpbLfCPsJZ7fiv"
DEFAULT_TABLE = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4rBL3cD02KZciXTysVXiV8ngg6vL48rPJyAUw0Hu"
    "rW20xqxv9aYb4M9wK1Ae0wlro510qXeU07kV57fQMc8L6aLgMLwygtc0F10a0Dg70TOoouyFhdysuRMO51yY5ZlOZZLEal1h0t9YQW"
    "0Ko7oBwmCAHoic4HYbUyVeU3sfQ1xtXcPcf1aT303wAQhv66qzW"
)


def js_encode(value: str) -> str:
    """Percent-encode like JavaScript's ``encodeURIComponent``."""
    return quote(value, safe=_JS_SAFE)


def su_encrypt(a: str, b: str, table: str) -> str:
    """``$.su.encrypt``: XOR two strings (padded with code 187), map into ``table``.

    The operation is symmetric in ``a`` and ``b``.
    """
    if not table:
        raise ValueError("empty lookup table")
    out = []
    for i in range(max(len(a), len(b))):
        x = ord(a[i]) if i < len(a) else _PAD
        y = ord(b[i]) if i < len(b) else _PAD
        out.append(table[(x ^ y) % len(table)])
    return "".join(out)


def login_id(password: str, key: str, table: str) -> str:
    """Login id (and session id) for ``password`` and the device's ``key``/``table``."""
    return su_encrypt(key, su_encrypt(password, DEFAULT_KEY, DEFAULT_TABLE), table)
