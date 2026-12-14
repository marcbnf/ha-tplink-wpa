"""Diagnostics, useful to report a new model. Secrets and identifiers are redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import TplinkPlcConfigEntry

TO_REDACT = {CONF_PASSWORD, CONF_HOST, "mac", "serial", "unique_id", "id", "name", "cSsid", "deviceId"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data({"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT),
        "profile": coordinator.profile.id,
        "experimental": coordinator.experimental,
        "identity": async_redact_data(asdict(coordinator.identity), TO_REDACT),
        "blocks": async_redact_data(data.blocks, TO_REDACT),  # secret fields already removed
        "connected_clients": data.connected_clients,
        "plc_neighbors": None
        if data.plc_neighbors is None
        else [async_redact_data(asdict(n), TO_REDACT) for n in data.plc_neighbors.values()],
    }
