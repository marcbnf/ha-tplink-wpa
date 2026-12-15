"""Buttons: pause or resume polling, and reboot."""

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
PAUSE = ButtonEntityDescription(key="pause_polling", translation_key="pause_polling")
RESUME = ButtonEntityDescription(key="resume_polling", translation_key="resume_polling")


async def async_setup_entry(
    hass: HomeAssistant, entry: TplinkPlcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Pause and resume buttons; the reboot button if the profile declares (and enables) it."""
    coordinator = entry.runtime_data
    entities: list[ButtonEntity] = [
        TplinkPlcPauseButton(coordinator, PAUSE),
        TplinkPlcResumeButton(coordinator, RESUME),
    ]
    spec = coordinator.profile.buttons.get("reboot")
    if spec is not None and spec.enabled(coordinator.experimental):
        entities.append(TplinkPlcRebootButton(coordinator, REBOOT))
    async_add_entities(entities)


class _AlwaysAvailableButton(TplinkPlcEntity, ButtonEntity):
    """Usable while polling is paused (the other entities are then unavailable)."""

    @property
    def available(self) -> bool:
        return True


class TplinkPlcPauseButton(_AlwaysAvailableButton):
    """Stop polling for 30 minutes, to leave the single session to the web interface."""

    async def async_press(self) -> None:
        await self.coordinator.async_pause()


class TplinkPlcResumeButton(_AlwaysAvailableButton):
    """Poll again now (this ends a web interface session)."""

    async def async_press(self) -> None:
        await self.coordinator.async_resume()


class TplinkPlcRebootButton(TplinkPlcEntity, ButtonEntity):
    """Reboot the device (code 6)."""

    async def async_press(self) -> None:
        self.coordinator.end_pause()  # a user action takes the session back
        try:
            await self.coordinator.client.async_reboot()
        except InvalidAuth as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except TddpError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="write_failed") from err
