"""Model profiles: what a device supports and where it lives in the TDDP API.

Profiles are JSON files (``profiles/*.json``, see ``profiles/_template.json``).
Each feature has a ``status``:

* ``verified``: tested on real hardware;
* ``captured``: seen in captures of the web interface, not yet tested;
* ``unconfirmed``: a guess, to be confirmed by a capture.

Entities are created for ``verified`` and ``captured`` features, and for
``unconfirmed`` ones only when the user enables experimental features. A
feature whose location is incomplete (``null``) is never created.
"""

from __future__ import annotations

from collections.abc import Mapping, Set as AbstractSet
import dataclasses
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Final

from .protocol import BLOCK_ID_RE
from .redact import is_secret_field

STATUS_VERIFIED: Final = "verified"
STATUS_CAPTURED: Final = "captured"
STATUS_UNCONFIRMED: Final = "unconfirmed"
STATUSES: Final = (STATUS_VERIFIED, STATUS_CAPTURED, STATUS_UNCONFIRMED)

SCHEMA_VERSION: Final = 1
SWITCH_KEYS: Final = ("wifi_2_4ghz", "wifi_5ghz", "led")
BUTTON_KEYS: Final = ("reboot",)
SENSOR_KEYS: Final = ("connected_clients",)


class ProfileError(ValueError):
    """A profile file is invalid."""


@dataclass(frozen=True, slots=True)
class Feature:
    """Common part of every feature."""

    key: str
    status: str

    @property
    def complete(self) -> bool:
        """True when every location needed to use the feature is known."""
        return True

    def enabled(self, experimental: bool) -> bool:
        """Whether an entity should be created for this feature."""
        return self.complete and (experimental or self.status != STATUS_UNCONFIRMED)


@dataclass(frozen=True, slots=True)
class SwitchSpec(Feature):
    """An on/off field in a block, written with read-modify-write."""

    block: str | None
    field: str | None
    on: str = "1"
    off: str = "0"
    set_if_present_on: Mapping[str, str] = dataclasses.field(default_factory=dict)
    set_if_present_off: Mapping[str, str] = dataclasses.field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.block is not None and self.field is not None


@dataclass(frozen=True, slots=True)
class ButtonSpec(Feature):
    """An action with a fixed code (only reboot today)."""


@dataclass(frozen=True, slots=True)
class CountSpec(Feature):
    """A sensor counting the records of a list block.

    A record counts when ``id_field`` is set (not empty, not an all-zero MAC)
    and none of its fields equals the value given in ``exclude``.
    """

    block: str | None
    id_field: str | None
    exclude: Mapping[str, str] = dataclasses.field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.block is not None and self.id_field is not None

    def count(self, records: list[dict[str, str]]) -> int:
        """Number of records that count."""
        if self.id_field is None:
            return 0
        return sum(
            1
            for r in records
            if _real_id(r.get(self.id_field, "")) and not any(r.get(k) == v for k, v in self.exclude.items())
        )


def _real_id(value: str) -> bool:
    return value.strip("0:-. ") != ""


@dataclass(frozen=True, slots=True)
class PlcSpec(Feature):
    """Powerline neighbours, from a list block with one record each."""

    block: str | None
    id_field: str | None = None
    name_field: str | None = None
    tx_rate_field: str | None = None
    rx_rate_field: str | None = None
    rate_unit: str = "Mbit/s"

    @property
    def complete(self) -> bool:
        return self.block is not None and self.id_field is not None


@dataclass(frozen=True, slots=True)
class DetectSpec:
    """Where to read a value identifying the model, and the regex it must match."""

    status: str
    block: str | None
    field: str | None
    pattern: str | None

    @property
    def complete(self) -> bool:
        return None not in (self.block, self.field, self.pattern)

    def matches(self, value: str) -> bool:
        return self.pattern is not None and re.search(self.pattern, value) is not None


@dataclass(frozen=True, slots=True)
class DeviceInfoSpec:
    """Where to read MAC address, serial number, model, firmware and hardware versions."""

    status: str
    block: str | None
    mac_field: str | None = None
    model_field: str | None = None
    firmware_field: str | None = None
    hardware_field: str | None = None
    serial_field: str | None = None

    @property
    def complete(self) -> bool:
        return self.block is not None


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """A parsed and validated model profile."""

    id: str
    manufacturer: str
    model: str
    detect: DetectSpec
    device_info: DeviceInfoSpec
    switches: Mapping[str, SwitchSpec]
    buttons: Mapping[str, ButtonSpec]
    sensors: Mapping[str, CountSpec]
    plc: PlcSpec | None

    @property
    def name(self) -> str:
        """Human-readable name, for the profile choice list."""
        return f"{self.manufacturer} {self.model}"

    def read_blocks(self, experimental: bool) -> list[str]:
        """Blocks to read at each update, for enabled features and device info."""
        blocks = [s.block for s in self.switches.values() if s.enabled(experimental) and s.block]
        return list(dict.fromkeys(blocks))


# ----------------------------------------------------------------- validation


def _expect(cond: bool, path: str, msg: str) -> None:
    if not cond:
        raise ProfileError(f"{path}: {msg}")


def _obj(
    data: Any, path: str, allowed: AbstractSet[str], required: AbstractSet[str] = frozenset()
) -> dict[str, Any]:
    _expect(isinstance(data, dict), path, "must be an object")
    unknown = set(data) - allowed
    _expect(not unknown, path, f"unknown keys {sorted(unknown)}")
    missing = required - set(data)
    _expect(not missing, path, f"missing keys {sorted(missing)}")
    return dict(data)


def _opt_str(data: dict[str, Any], key: str, path: str) -> str | None:
    value = data.get(key)
    _expect(value is None or isinstance(value, str), f"{path}.{key}", "must be a string or null")
    return value


def _status(data: dict[str, Any], path: str) -> str:
    status = data.get("status")
    _expect(status in STATUSES, f"{path}.status", f"must be one of {STATUSES}")
    return str(status)


def _block(data: dict[str, Any], key: str, path: str) -> str | None:
    value = _opt_str(data, key, path)
    _expect(value is None or bool(BLOCK_ID_RE.match(value)), f"{path}.{key}", "must look like '33|2,1,0'")
    return value


def _field(data: dict[str, Any], key: str, path: str) -> str | None:
    value = _opt_str(data, key, path)
    _expect(value is None or not is_secret_field(value), f"{path}.{key}", "secret fields are not allowed")
    return value


def _str_map(data: Any, path: str) -> dict[str, str]:
    if data is None:
        return {}
    _expect(isinstance(data, dict), path, "must be an object")
    for name, value in data.items():
        _expect(isinstance(value, str), f"{path}.{name}", "must be a string")
        _expect(not is_secret_field(name), f"{path}.{name}", "secret fields are not allowed")
    return dict(data)


_COMMON = {"status", "comment"}


def parse_profile(data: Any, source: str = "<profile>") -> ModelProfile:
    """Validate a profile document and return it parsed."""
    top = _obj(
        data,
        source,
        {
            "$schema",
            "schema_version",
            "id",
            "manufacturer",
            "model",
            "hardware_versions",
            "firmware_versions",
            "sources",
            "notes",
            "detect",
            "device_info",
            "switches",
            "buttons",
            "sensors",
            "plc",
        },
        {"schema_version", "id", "manufacturer", "model", "detect", "device_info"},
    )
    _expect(top["schema_version"] == SCHEMA_VERSION, f"{source}.schema_version", f"must be {SCHEMA_VERSION}")
    for key in ("id", "manufacturer", "model"):
        _expect(isinstance(top[key], str) and top[key] != "", f"{source}.{key}", "must be a non-empty string")
    _expect(
        bool(re.match(r"^[a-z0-9][a-z0-9_.-]*$", top["id"])),
        f"{source}.id",
        "lowercase letters, digits, - _ .",
    )
    for key in ("hardware_versions", "firmware_versions", "sources"):
        value = top.get(key, [])
        _expect(
            isinstance(value, list) and all(isinstance(v, str) for v in value),
            f"{source}.{key}",
            "must be a list of strings",
        )

    path = f"{source}.detect"
    d = _obj(top["detect"], path, _COMMON | {"block", "field", "pattern"})
    pattern = _opt_str(d, "pattern", path)
    if pattern is not None:
        try:
            re.compile(pattern)
        except re.error as err:
            raise ProfileError(f"{path}.pattern: {err}") from err
    detect = DetectSpec(_status(d, path), _block(d, "block", path), _field(d, "field", path), pattern)

    path = f"{source}.device_info"
    d = _obj(
        top["device_info"],
        path,
        _COMMON | {"block", "mac_field", "model_field", "firmware_field", "hardware_field", "serial_field"},
    )
    device_info = DeviceInfoSpec(
        _status(d, path),
        _block(d, "block", path),
        _field(d, "mac_field", path),
        _field(d, "model_field", path),
        _field(d, "firmware_field", path),
        _field(d, "hardware_field", path),
        _field(d, "serial_field", path),
    )

    switches: dict[str, SwitchSpec] = {}
    raw = _obj(top.get("switches", {}), f"{source}.switches", set(SWITCH_KEYS))
    for key, value in raw.items():
        path = f"{source}.switches.{key}"
        d = _obj(value, path, _COMMON | {"block", "field", "on", "off", "set_if_present"})
        sip = _obj(d.get("set_if_present", {}), f"{path}.set_if_present", {"on", "off"})
        on, off = d.get("on", "1"), d.get("off", "0")
        _expect(
            isinstance(on, str) and isinstance(off, str) and on != off,
            path,
            "'on'/'off' must be different strings",
        )
        switches[key] = SwitchSpec(
            key,
            _status(d, path),
            _block(d, "block", path),
            _field(d, "field", path),
            on,
            off,
            _str_map(sip.get("on"), f"{path}.set_if_present.on"),
            _str_map(sip.get("off"), f"{path}.set_if_present.off"),
        )

    buttons: dict[str, ButtonSpec] = {}
    raw = _obj(top.get("buttons", {}), f"{source}.buttons", set(BUTTON_KEYS))
    for key, value in raw.items():
        path = f"{source}.buttons.{key}"
        d = _obj(value, path, _COMMON)
        buttons[key] = ButtonSpec(key, _status(d, path))

    sensors: dict[str, CountSpec] = {}
    raw = _obj(top.get("sensors", {}), f"{source}.sensors", set(SENSOR_KEYS))
    for key, value in raw.items():
        path = f"{source}.sensors.{key}"
        d = _obj(value, path, _COMMON | {"block", "id_field", "exclude"})
        sensors[key] = CountSpec(
            key,
            _status(d, path),
            _block(d, "block", path),
            _field(d, "id_field", path),
            _str_map(d.get("exclude"), f"{path}.exclude"),
        )

    plc: PlcSpec | None = None
    if top.get("plc") is not None:
        path = f"{source}.plc"
        d = _obj(
            top["plc"],
            path,
            _COMMON | {"block", "id_field", "name_field", "tx_rate_field", "rx_rate_field", "rate_unit"},
        )
        unit = d.get("rate_unit", "Mbit/s")
        _expect(unit in ("Mbit/s", "kbit/s"), f"{path}.rate_unit", "must be 'Mbit/s' or 'kbit/s'")
        plc = PlcSpec(
            "plc",
            _status(d, path),
            _block(d, "block", path),
            _field(d, "id_field", path),
            _field(d, "name_field", path),
            _field(d, "tx_rate_field", path),
            _field(d, "rx_rate_field", path),
            unit,
        )

    return ModelProfile(
        id=top["id"],
        manufacturer=top["manufacturer"],
        model=top["model"],
        detect=detect,
        device_info=device_info,
        switches=switches,
        buttons=buttons,
        sensors=sensors,
        plc=plc,
    )


def load_profiles(directory: Path) -> dict[str, ModelProfile]:
    """Load every ``*.json`` profile of a folder (``_*`` and ``*.schema.json`` skipped).

    Blocking I/O: run it in an executor from async code.
    """
    profiles: dict[str, ModelProfile] = {}
    for path in sorted(directory.glob("*.json")):
        if path.name.startswith("_") or path.name.endswith(".schema.json"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise ProfileError(f"{path.name}: {err}") from err
        profile = parse_profile(data, path.name)
        if profile.id in profiles:
            raise ProfileError(f"{path.name}: duplicate profile id {profile.id!r}")
        profiles[profile.id] = profile
    return profiles


def detect_profile(
    profiles: Mapping[str, ModelProfile], values: Mapping[str, Mapping[str, str]]
) -> ModelProfile | None:
    """Return the first profile whose detection rule matches the blocks read."""
    for profile in profiles.values():
        spec = profile.detect
        if not spec.complete or spec.block is None or spec.field is None:
            continue
        value = values.get(spec.block, {}).get(spec.field)
        if value is not None and spec.matches(value):
            return profile
    return None
