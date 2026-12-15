"""Wi-Fi radio and LED switches."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import TplinkPlcConfigEntry, TplinkPlcCoordinator
from .entity import TplinkPlcEntity
from .tddp import InvalidAuth, TddpError
from .tddp.profile import SwitchSpec

PARALLEL_UPDATES = 1

DESCRIPTIONS: dict[str, SwitchEntityDescription] = {
    "wifi_2_4ghz": SwitchEntityDescription(key="wifi_2_4ghz", translation_key="wifi_2_4ghz"),
    "wifi_5ghz": SwitchEntityDescription(key="wifi_5ghz", translation_key="wifi_5ghz"),
    "led": SwitchEntityDescription(key="led", translation_key="led", entity_category=EntityCategory.CONFIG),
}


async def async_setup_entry(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create a switch for each switch the model profile declares (and enables)."""
    coordinator = entry.runtime_data
    async_add_entities(
        TplinkPlcSwitch(coordinator, DESCRIPTIONS[key], spec)
        for key, spec in coordinator.profile.switches.items()
        if key in DESCRIPTIONS and spec.enabled(coordinator.experimental)
    )


class TplinkPlcSwitch(TplinkPlcEntity, SwitchEntity):
    """An on/off field of a block, changed by read-modify-write."""

    def __init__(
        self, coordinator: TplinkPlcCoordinator, description: SwitchEntityDescription, spec: SwitchSpec
    ) -> None:
        super().__init__(coordinator, description)
        self._spec = spec

    def _value(self) -> str | None:
        assert self._spec.block is not None and self._spec.field is not None
        return self.coordinator.data.blocks.get(self._spec.block, {}).get(self._spec.field)

    @property
    def available(self) -> bool:
        return super().available and self._value() is not None

    @property
    def is_on(self) -> bool | None:
        value = self._value()
        return None if value is None else value == self._spec.on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)

    async def _async_set(self, on: bool) -> None:
        spec = self._spec
        assert spec.block is not None and spec.field is not None
        self.coordinator.end_pause()  # a user action takes the session back
        try:
            await self.coordinator.client.async_update_fields(
                spec.block,
                {spec.field: spec.on if on else spec.off},
                set_if_present=spec.set_if_present_on if on else spec.set_if_present_off,
            )
        except InvalidAuth as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except TddpError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="write_failed") from err
        await self.coordinator.async_request_refresh()
