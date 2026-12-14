"""Powerline network connectivity."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TplinkPlcConfigEntry
from .entity import TplinkPlcEntity

PARALLEL_UPDATES = 0

PLC_CONNECTED = BinarySensorEntityDescription(
    key="plc_connected",
    translation_key="plc_connected",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the powerline status sensor if the profile has powerline information."""
    coordinator = entry.runtime_data
    plc = coordinator.profile.plc
    if plc is not None and plc.enabled(coordinator.experimental):
        async_add_entities([TplinkPlcConnectedSensor(coordinator, PLC_CONNECTED)])


class TplinkPlcConnectedSensor(TplinkPlcEntity, BinarySensorEntity):
    """On when at least one powerline neighbour is seen."""

    @property
    def is_on(self) -> bool | None:
        neighbors = self.coordinator.data.plc_neighbors
        return None if neighbors is None else len(neighbors) > 0
