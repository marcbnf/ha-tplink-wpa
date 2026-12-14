"""Sensors: connected devices, powerline neighbours and powerline rates."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfDataRate
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PlcNeighbor, TplinkPlcConfigEntry, TplinkPlcCoordinator, TplinkPlcData
from .entity import TplinkPlcEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TplinkPlcSensorDescription(SensorEntityDescription):
    """Sensor computed from the coordinator data."""

    value_fn: Callable[[TplinkPlcData], int | None]


CONNECTED_CLIENTS = TplinkPlcSensorDescription(
    key="connected_clients",
    translation_key="connected_clients",
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda data: data.connected_clients,
)
PLC_NEIGHBORS = TplinkPlcSensorDescription(
    key="plc_neighbors",
    translation_key="plc_neighbors",
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda data: None if data.plc_neighbors is None else len(data.plc_neighbors),
)


@dataclass(frozen=True, kw_only=True)
class TplinkPlcRateDescription(SensorEntityDescription):
    """Rate to one powerline neighbour."""

    rate_fn: Callable[[PlcNeighbor], float | None]


TX_RATE = TplinkPlcRateDescription(
    key="plc_tx_rate",
    translation_key="plc_tx_rate",
    device_class=SensorDeviceClass.DATA_RATE,
    state_class=SensorStateClass.MEASUREMENT,
    rate_fn=lambda n: n.tx_rate,
)
RX_RATE = TplinkPlcRateDescription(
    key="plc_rx_rate",
    translation_key="plc_rx_rate",
    device_class=SensorDeviceClass.DATA_RATE,
    state_class=SensorStateClass.MEASUREMENT,
    rate_fn=lambda n: n.rx_rate,
)
UNITS = {"Mbit/s": UnitOfDataRate.MEGABITS_PER_SECOND, "kbit/s": UnitOfDataRate.KILOBITS_PER_SECOND}


async def async_setup_entry(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the sensors the profile declares; rate sensors appear with each neighbour."""
    coordinator = entry.runtime_data
    profile, exp = coordinator.profile, coordinator.experimental
    entities: list[SensorEntity] = []
    spec = profile.sensors.get("connected_clients")
    if spec is not None and spec.enabled(exp):
        entities.append(TplinkPlcSensor(coordinator, CONNECTED_CLIENTS))
    plc = profile.plc
    if plc is None or not plc.enabled(exp):
        async_add_entities(entities)
        return
    entities.append(TplinkPlcSensor(coordinator, PLC_NEIGHBORS))
    async_add_entities(entities)

    descriptions = [d for d, f in ((TX_RATE, plc.tx_rate_field), (RX_RATE, plc.rx_rate_field)) if f]
    unit = UNITS[plc.rate_unit]
    known: set[str] = set()

    @callback
    def _add_new_neighbors() -> None:
        neighbors = coordinator.data.plc_neighbors or {}
        new = [n for n in neighbors.values() if n.id not in known]
        known.update(n.id for n in new)
        async_add_entities(
            TplinkPlcRateSensor(coordinator, desc, neighbor, unit)
            for neighbor in new
            for desc in descriptions
        )

    _add_new_neighbors()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_neighbors))


class TplinkPlcSensor(TplinkPlcEntity, SensorEntity):
    """Value computed from the coordinator data."""

    entity_description: TplinkPlcSensorDescription

    @property
    def native_value(self) -> int | None:
        return self.entity_description.value_fn(self.coordinator.data)


class TplinkPlcRateSensor(TplinkPlcEntity, SensorEntity):
    """Powerline rate to one neighbour; unavailable while the neighbour is not seen."""

    entity_description: TplinkPlcRateDescription

    def __init__(
        self,
        coordinator: TplinkPlcCoordinator,
        description: TplinkPlcRateDescription,
        neighbor: PlcNeighbor,
        unit: str,
    ) -> None:
        slug = neighbor.id.lower().replace(":", "").replace("-", "")
        super().__init__(coordinator, description, f"{description.key}_{slug}")
        self._neighbor_id = neighbor.id
        self._attr_native_unit_of_measurement = unit
        self._attr_translation_placeholders = {"neighbor": neighbor.name or neighbor.id}

    def _neighbor(self) -> PlcNeighbor | None:
        return (self.coordinator.data.plc_neighbors or {}).get(self._neighbor_id)

    @property
    def available(self) -> bool:
        return super().available and self._neighbor() is not None

    @property
    def native_value(self) -> float | None:
        neighbor = self._neighbor()
        return None if neighbor is None else self.entity_description.rate_fn(neighbor)
