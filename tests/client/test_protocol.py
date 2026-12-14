"""Body format, crypto parity with the reference script, redaction."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

from tddp.crypto import DEFAULT_KEY, DEFAULT_TABLE, js_encode, login_id, su_encrypt
from tddp.errors import UnexpectedResponse
from tddp.protocol import parse_response, read_body
from tddp.redact import is_secret_field, redact_text

ROOT = Path(__file__).resolve().parents[2]
BODY = "00000\r\nid 33|2,1,0\r\nbEnable 1\r\ncSsid My Wifi\r\ncPskSecret k3y\r\nbSecCheck 0\r\n"


# Vectors computed with the original reference script (su_encrypt / js_encode),
# kept in git history: docs/reference/tplink_wpa7617_wifi.py.
@pytest.mark.parametrize(
    ("key", "password", "table", "expected"),
    [
        ("abc", "password123", "XYZxyz0123", "1x0XyZYx210"),
        ("longer-key-0123456789", "p", "AbC", "bCAbAAAbACAbACbCbACCb"),
        ("Kx7Qp2Lm", "é ü/&?", "0123456789abcdef/+=&%~!*", "=/b6ed7!"),
    ],
)
def test_su_encrypt_reference_vectors(key: str, password: str, table: str, expected: str) -> None:
    assert su_encrypt(key, password, table) == expected


def test_js_encode_like_encode_uri_component() -> None:
    assert js_encode("=/b6ed7!") == "%3D%2Fb6ed7!"
    assert js_encode("é ü/&?") == "%C3%A9%20%C3%BC%2F%26%3F"
    assert js_encode("-_.!~*'()") == "-_.!~*'()"


def test_login_id_is_two_step_encrypt() -> None:
    # doEncrypt (built-in key/table), then the device's key/table (localLoginProxy.auth)
    assert len(DEFAULT_KEY) == 15 and len(DEFAULT_TABLE) == 255
    password, key, table = "secret12", "K" * 32, "abcdefghij" * 25 + "klmno"
    step1 = su_encrypt(password, DEFAULT_KEY, DEFAULT_TABLE)
    assert login_id(password, key, table) == su_encrypt(key, step1, table)
    assert su_encrypt("ab", "xyz", "0123456789") == su_encrypt("xyz", "ab", "0123456789")  # symmetric


def test_su_encrypt_empty_table() -> None:
    with pytest.raises(ValueError):
        su_encrypt("a", "b", "")


def test_parse_response() -> None:
    resp = parse_response(BODY)
    assert resp.status == "00000" and resp.ok
    block = resp.block("33|2,1,0")
    assert block is not None
    assert block.fields() == {"bEnable": "1", "cSsid": "My Wifi", "bSecCheck": "0"}
    assert block.fields(include_secrets=True)["cPskSecret"] == "k3y"
    assert not parse_response("00007\r\n").ok


def test_with_changes_and_serialize() -> None:
    block = parse_response(BODY).block("33|2,1,0")
    assert block is not None
    new = block.with_changes({"bEnable": "0"})
    assert new.serialize() == "id 33|2,1,0\r\nbEnable 0\r\ncSsid My Wifi\r\ncPskSecret k3y\r\nbSecCheck 0\r\n"
    assert block.fields()["bEnable"] == "1"  # original untouched


def test_with_changes_refuses_ambiguous_field() -> None:
    block = parse_response("id 13|1,0,0\nmac a\nmac b\n").block("13|1,0,0")
    assert block is not None
    with pytest.raises(UnexpectedResponse):
        block.with_changes({"mac": "c"})


def test_records() -> None:
    resp = parse_response("id 13|1,0,0\nmac a\nip 1\ncPassWD x\nmac b\nip 2\n")
    assert resp.records() == [{"mac": "a", "ip": "1"}, {"mac": "b", "ip": "2"}]


def test_indexed_records() -> None:
    """Lists as the TL-WPA7617 sends them: '<field> <index> <value>', grouped by field."""
    resp = parse_response(
        "00000\nid 13|1,0,0\n"
        "mac 0 AA-BB-CC-00-00-01\nmac 1 AA-BB-CC-00-00-02\n"
        "name 0 Phone of Marc\nname 1\n"
        "cKeyVal 0 s3cret\ncKeyVal 1\n"
    )
    assert resp.records() == [
        {"mac": "AA-BB-CC-00-00-01", "name": "Phone of Marc"},
        {"mac": "AA-BB-CC-00-00-02", "name": ""},
    ]


def test_fields_are_url_decoded_but_writes_keep_raw_lines() -> None:
    block = parse_response("00000\nid 0|1,0,0\nsoftVer 1.0.10%20Build\nmodelName TL-WPA7617\n").block(
        "0|1,0,0"
    )
    assert block is not None
    assert block.fields()["softVer"] == "1.0.10 Build"
    assert "softVer 1.0.10%20Build" in block.with_changes({"modelName": "x"}).serialize()


def test_redact_wep_keys() -> None:
    assert redact_text("cKeyVal 0 s3cret\ncKeyVal 1\n") == "cKeyVal ***\ncKeyVal ***\n"


def test_read_body_validates() -> None:
    assert read_body(("32|2,0,0", "33|2,1,0")) == "32|2,0,0#33|2,1,0"
    with pytest.raises(ValueError):
        read_body(("33|2,1,0#5",))


@pytest.mark.parametrize(
    "name",
    [
        "cPskSecret",
        "cPassWD",
        "cUsrPIN",
        "bWpsPinEnable",
        "wepKey1",
        "cKey",
        "token",
        "cKeyVal",
        "powerlineKey",
    ],
)
def test_secret_fields(name: str) -> None:
    assert is_secret_field(name)


@pytest.mark.parametrize("name", ["bEnable", "cSsid", "bSecCheck", "uPingTime", "uChannel", "cKeyType"])
def test_not_secret_fields(name: str) -> None:
    assert not is_secret_field(name)


def test_redact_text() -> None:
    text = (
        "POST /?code=2&asyn=0&id=abc%2Fdef HTTP/1.1\r\nCookie: session=1\r\n\r\n"
        "cPskSecret k3y\r\nbEnable 1\r\nmac 50:C7:BF:12:34:56\r\n/?code=7&asyn=0&id=!\r\n"
    )
    out = redact_text(text, mask_mac=True)
    assert "abc%2Fdef" not in out and "id=***" in out
    assert "session=1" not in out
    assert "k3y" not in out and "cPskSecret ***" in out
    assert "bEnable 1" in out
    assert "50:C7:BF:XX:XX:XX" in out
    assert "id=!" in out
    assert out.count("\r\n") == text.count("\r\n")


def test_client_package_does_not_import_home_assistant() -> None:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import tddp, tddp.profile, tddp.__main__; "
        "assert not any(m.split('.')[0] == 'homeassistant' for m in sys.modules), 'homeassistant imported'"
    )
    subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code, str(ROOT / "custom_components/tplink_plc")], check=True
    )
