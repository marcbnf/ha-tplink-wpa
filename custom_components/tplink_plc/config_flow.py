"""Config, options, reauth and reconfigure flows."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_SCAN_INTERVAL
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

try:  # Home Assistant switched from voluptuous to its drop-in replacement probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol  # type: ignore[no-redef]

from .const import (
    CONF_EXPERIMENTAL,
    CONF_PROFILE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .coordinator import TplinkPlcConfigEntry
from .device import DeviceIdentity, ProbeResult, async_get_profiles, async_probe
from .tddp import CannotConnect, InvalidAuth, LoginBlocked, UnexpectedResponse
from .tddp.profile import ModelProfile

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {vol.Required(CONF_HOST): TextSelector(), vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})
RECONFIGURE_SCHEMA = vol.Schema(
    {vol.Required(CONF_HOST): TextSelector(), vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR}
)
OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCAN_INTERVAL): NumberSelector(
            NumberSelectorConfig(
                min=MIN_SCAN_INTERVAL,
                max=MAX_SCAN_INTERVAL,
                step=10,
                unit_of_measurement="s",
                mode=NumberSelectorMode.BOX,
            )
        ),
        vol.Required(CONF_EXPERIMENTAL): BooleanSelector(),
    }
)


class TplinkPlcConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a device: host and password, connection test, model detection."""

    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._password = ""
        self._identity = DeviceIdentity()

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: TplinkPlcConfigEntry) -> TplinkPlcOptionsFlow:
        """Options: poll interval and experimental features."""
        return TplinkPlcOptionsFlow()

    async def _async_try(
        self, host: str, password: str, profile_id: str | None = None
    ) -> tuple[ProbeResult | None, dict[str, str]]:
        try:
            return await async_probe(self.hass, host, password, profile_id), {}
        except CannotConnect:
            error = "cannot_connect"
        except LoginBlocked as err:
            _LOGGER.warning("Login to %s not attempted or refused: %s", host, err)
            error = "login_blocked"
        except InvalidAuth:
            error = "invalid_auth"
        except UnexpectedResponse as err:
            _LOGGER.debug("Unexpected answer from %s: %s", host, err)
            error = "unexpected_response"
        except Exception:
            _LOGGER.exception("Unexpected error while testing %s", host)
            error = "unknown"
        return None, {"base": error}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            self._async_abort_entries_match({CONF_HOST: host})
            result, errors = await self._async_try(host, user_input[CONF_PASSWORD])
            if result is not None:
                self._host, self._password = host, user_input[CONF_PASSWORD]
                self._identity = result.identity
                if result.profile is not None:
                    return await self._async_create(result.profile)
                return await self.async_step_profile()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_HOST: user_input[CONF_HOST]} if user_input else {}
            ),
            errors=errors,
        )

    async def async_step_profile(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The model was not detected: let the user pick a profile."""
        profiles = await async_get_profiles(self.hass)
        errors: dict[str, str] = {}
        if user_input is not None:
            profile = profiles[user_input[CONF_PROFILE]]
            result, errors = await self._async_try(self._host, self._password, profile.id)
            if result is not None:
                self._identity = result.identity
                return await self._async_create(profile)
        options = [SelectOptionDict(value=p.id, label=p.name) for p in profiles.values()]
        schema = vol.Schema(
            {
                vol.Required(CONF_PROFILE): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(
            step_id="profile",
            data_schema=schema,
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def _async_create(self, profile: ModelProfile) -> ConfigFlowResult:
        if self._identity.unique_id:
            await self.async_set_unique_id(self._identity.unique_id)
            self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})
        return self.async_create_entry(
            title=f"{profile.model} ({self._host})",
            data={CONF_HOST: self._host, CONF_PASSWORD: self._password, CONF_PROFILE: profile.id},
        )

    async def _async_check_same_device(self, entry: TplinkPlcConfigEntry, identity: DeviceIdentity) -> None:
        """Abort if the device answering is not the one of the entry (when its id is known)."""
        if identity.unique_id and entry.unique_id:
            await self.async_set_unique_id(identity.unique_id)
            self._abort_if_unique_id_mismatch(reason="wrong_device")

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The password was rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            result, errors = await self._async_try(
                entry.data[CONF_HOST], user_input[CONF_PASSWORD], entry.data[CONF_PROFILE]
            )
            if result is not None:
                await self._async_check_same_device(entry, result.identity)
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"host": entry.data[CONF_HOST]},
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change host (and optionally password)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            password = user_input.get(CONF_PASSWORD) or entry.data[CONF_PASSWORD]
            for other in self._async_current_entries(include_ignore=False):
                if other.entry_id != entry.entry_id and other.data.get(CONF_HOST) == host:
                    return self.async_abort(reason="already_configured")
            result, errors = await self._async_try(host, password, entry.data[CONF_PROFILE])
            if result is not None:
                await self._async_check_same_device(entry, result.identity)
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_PASSWORD: password}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA, {CONF_HOST: (user_input or entry.data)[CONF_HOST]}
            ),
            errors=errors,
        )


class TplinkPlcOptionsFlow(OptionsFlowWithReload):
    """Poll interval and experimental (unconfirmed) features."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and save the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_EXPERIMENTAL: bool(user_input[CONF_EXPERIMENTAL]),
                }
            )
        defaults = {
            CONF_SCAN_INTERVAL: int(DEFAULT_SCAN_INTERVAL.total_seconds()),
            CONF_EXPERIMENTAL: False,
            **self.config_entry.options,
        }
        return self.async_show_form(
            step_id="init", data_schema=self.add_suggested_values_to_schema(OPTIONS_SCHEMA, defaults)
        )
