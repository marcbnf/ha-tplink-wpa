"""Profile loading, model detection and device identity, shared by setup and config flow."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import format_mac
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, PROFILES_DIR
from .tddp import TddpClient, UnexpectedResponse
from .tddp.profile import ModelProfile, detect_profile, load_profiles

_LOGGER = logging.getLogger(__name__)
_PROFILES_KEY: HassKey[dict[str, ModelProfile]] = HassKey(f"{DOMAIN}_profiles")


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """What the device says about itself (every field may be unknown)."""

    mac: str | None = None
    model: str | None = None
    firmware: str | None = None
    hardware: str | None = None
    serial: str | None = None

    @property
    def unique_id(self) -> str | None:
        """Stable id of the device: MAC address, else serial number."""
        return self.mac or (self.serial.lower() if self.serial else None)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Result of a connection test."""

    profile: ModelProfile | None
    identity: DeviceIdentity


async def async_get_profiles(hass: HomeAssistant) -> dict[str, ModelProfile]:
    """Load the bundled profiles once (in the executor) and cache them."""
    if (profiles := hass.data.get(_PROFILES_KEY)) is None:
        profiles = await hass.async_add_executor_job(load_profiles, PROFILES_DIR)
        hass.data[_PROFILES_KEY] = profiles
    return profiles


async def async_detect(client: TddpClient, profiles: dict[str, ModelProfile]) -> ModelProfile | None:
    """Read each profile's detection block (one at a time) and return the matching profile."""
    values: dict[str, dict[str, str]] = {}
    for profile in profiles.values():
        block = profile.detect.block
        if not profile.detect.complete or block is None or block in values:
            continue
        try:
            values.update(await client.async_read_blocks([block]))
        except UnexpectedResponse as err:
            _LOGGER.debug("Detection block %s not readable: %s", block, err)
            values[block] = {}
    return detect_profile(profiles, values)


async def async_read_identity(client: TddpClient, profile: ModelProfile) -> DeviceIdentity:
    """Read MAC, model and versions if the profile says where they are."""
    spec = profile.device_info
    if not spec.complete or spec.block is None:
        return DeviceIdentity()
    try:
        fields = (await client.async_read_blocks([spec.block])).get(spec.block, {})
    except UnexpectedResponse as err:
        _LOGGER.debug("Device info block %s not readable: %s", spec.block, err)
        return DeviceIdentity()

    def get(name: str | None) -> str | None:
        return fields.get(name) or None if name else None

    mac = get(spec.mac_field)
    return DeviceIdentity(
        mac=format_mac(mac) if mac else None,
        model=get(spec.model_field),
        firmware=get(spec.firmware_field),
        hardware=get(spec.hardware_field),
        serial=get(spec.serial_field),
    )


async def async_probe(
    hass: HomeAssistant, host: str, password: str, profile_id: str | None = None
) -> ProbeResult:
    """Log in, detect the model (unless given) and read the device identity.

    Raises the client's CannotConnect / InvalidAuth / UnexpectedResponse.
    """
    profiles = await async_get_profiles(hass)
    async with TddpClient(host, password) as client:
        await client.async_login()
        profile = profiles.get(profile_id) if profile_id else await async_detect(client, profiles)
        identity = await async_read_identity(client, profile) if profile else DeviceIdentity()
    return ProbeResult(profile, identity)
