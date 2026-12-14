"""Model profiles: shipped files, template, schema and validation rules."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from tddp.profile import ProfileError, detect_profile, load_profiles, parse_profile

PROFILES = Path(__file__).resolve().parents[2] / "custom_components/tplink_plc/profiles"


def _load(name: str) -> dict[str, Any]:
    return json.loads((PROFILES / name).read_text())


def test_shipped_profiles_load() -> None:
    profiles = load_profiles(PROFILES)
    assert "tl-wpa7617" in profiles
    assert "_template" not in str(list(profiles))


def test_wpa7617_profile() -> None:
    profile = load_profiles(PROFILES)["tl-wpa7617"]
    wifi5 = profile.switches["wifi_5ghz"]
    assert (wifi5.block, wifi5.field, wifi5.status) == ("33|2,1,0", "bEnable", "captured")
    assert wifi5.enabled(experimental=False)
    # everything not seen in a capture stays off unless experimental features are on
    assert not profile.switches["wifi_2_4ghz"].enabled(experimental=False)
    assert profile.switches["wifi_2_4ghz"].enabled(experimental=True)
    assert not profile.switches["led"].enabled(experimental=True)  # location unknown
    assert not profile.buttons["reboot"].enabled(experimental=False)
    assert profile.plc is not None and not profile.plc.enabled(experimental=True)
    assert profile.read_blocks(experimental=False) == ["33|2,1,0"]
    assert sorted(profile.read_blocks(experimental=True)) == ["32|2,0,0", "33|2,1,0"]


def test_template_is_valid() -> None:
    profile = parse_profile(_load("_template.json"))
    assert not any(s.enabled(experimental=True) for s in profile.switches.values())


@pytest.mark.parametrize("name", ["tl-wpa7617.json", "_template.json"])
def test_schema_accepts_profiles(name: str) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(_load(name), _load("profile.schema.json"))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("sensors", "connected_clients", "code"), 5),  # factory reset
        (("sensors", "connected_clients", "code"), 0),  # shell
        (("plc", "code"), 1),  # write
        (("switches", "wifi_5ghz", "field"), "cPskSecret"),
        (("switches", "wifi_5ghz", "set_if_present", "on"), {"cPassWD": "x"}),
        (("switches", "wifi_5ghz", "block"), "33|2,1,0#5|0,0,0"),
        (("switches", "wifi_5ghz", "status"), "maybe"),
        (("switches", "wifi_5ghz", "colour"), "red"),
        (("switches", "wifi_6ghz"), {"status": "captured", "block": None, "field": None}),
        (("schema_version",), 2),
    ],
)
def test_invalid_profiles_rejected(path: tuple[str, ...], value: Any) -> None:
    data = copy.deepcopy(_load("tl-wpa7617.json"))
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ProfileError):
        parse_profile(data)


def test_detect_profile() -> None:
    data = _load("tl-wpa7617.json")
    data["detect"].update(block="1|1,0,0", field="cModel")
    profiles = {"x": parse_profile(data)}
    assert detect_profile(profiles, {"1|1,0,0": {"cModel": "TL-WPA7617 v1"}}) is profiles["x"]
    assert detect_profile(profiles, {"1|1,0,0": {"cModel": "TL-WPA8631"}}) is None
    assert detect_profile(profiles, {}) is None
