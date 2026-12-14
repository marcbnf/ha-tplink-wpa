"""TP-Link Powerline (unofficial): TL-WPA and other devices with the "tplinkplc.net" web API."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from .const import CONF_PROFILE, DOMAIN
from .coordinator import TplinkPlcConfigEntry, TplinkPlcCoordinator
from .device import async_get_profiles
from .tddp import TddpClient

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: TplinkPlcConfigEntry) -> bool:
    """Set up one device: one client, one coordinator."""
    profiles = await async_get_profiles(hass)
    if (profile := profiles.get(entry.data[CONF_PROFILE])) is None:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unknown_profile",
            translation_placeholders={"profile": entry.data[CONF_PROFILE]},
        )
    client = TddpClient(entry.data[CONF_HOST], entry.data[CONF_PASSWORD])
    coordinator = TplinkPlcCoordinator(hass, entry, client, profile)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await client.async_close()
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TplinkPlcConfigEntry) -> bool:
    """Unload platforms, then log out and close the connection."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.client.async_close()
    return unloaded
