"""Base entity: device info and unique ids from the MAC address when known."""

from __future__ import annotations

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TplinkPlcCoordinator


def device_key(coordinator: TplinkPlcCoordinator) -> str:
    """Stable id of the device: MAC address (entry unique id), else the entry id."""
    entry = coordinator.config_entry
    return entry.unique_id or entry.entry_id


class TplinkPlcEntity(CoordinatorEntity[TplinkPlcCoordinator]):
    """Common base of every entity of the integration."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TplinkPlcCoordinator,
        description: EntityDescription,
        unique_suffix: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        key = device_key(coordinator)
        self._attr_unique_id = f"{key}_{unique_suffix or description.key}"
        identity = coordinator.identity
        mac = identity.mac
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)},
            name=coordinator.profile.model,
            connections={(CONNECTION_NETWORK_MAC, mac)} if mac else set(),
            manufacturer=coordinator.profile.manufacturer,
            model=identity.model or coordinator.profile.model,
            sw_version=identity.firmware,
            hw_version=identity.hardware,
            serial_number=identity.serial,
            configuration_url=f"http://{coordinator.config_entry.data[CONF_HOST]}",
        )
