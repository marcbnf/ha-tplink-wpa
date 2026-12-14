"""Reboot button."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import TplinkPlcConfigEntry
from .entity import TplinkPlcEntity
from .tddp import InvalidAuth, TddpError

PARALLEL_UPDATES = 1

REBOOT = ButtonEntityDescription(
    key="reboot",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=False,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the reboot button if the profile declares it (and it is enabled)."""
    coordinator = entry.runtime_data
    spec = coordinator.profile.buttons.get("reboot")
    if spec is not None and spec.enabled(coordinator.experimental):
        async_add_entities([TplinkPlcRebootButton(coordinator, REBOOT)])


class TplinkPlcRebootButton(TplinkPlcEntity, ButtonEntity):
    """Reboot the device (code 6)."""

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.async_reboot()
        except InvalidAuth as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except TddpError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="write_failed") from err
