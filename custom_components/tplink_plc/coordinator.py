"""Data update coordinator: one client and one poll per device."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_EXPERIMENTAL, DEFAULT_SCAN_INTERVAL, DOMAIN, PAUSE_DURATION
from .device import DeviceIdentity, async_read_identity
from .tddp import (
    CannotConnect,
    InvalidAuth,
    LoginBlocked,
    SessionInUse,
    TddpClient,
    TddpError,
    UnexpectedResponse,
)
from .tddp.profile import ModelProfile

_LOGGER = logging.getLogger(__name__)

type TplinkPlcConfigEntry = ConfigEntry[TplinkPlcCoordinator]


@dataclass(frozen=True, slots=True)
class PlcNeighbor:
    """One powerline device seen by this one."""

    id: str
    name: str | None
    tx_rate: float | None
    rx_rate: float | None


@dataclass(slots=True)
class TplinkPlcData:
    """Everything read at one update. Secret fields are never included."""

    blocks: dict[str, dict[str, str]] = field(default_factory=dict)
    connected_clients: int | None = None
    plc_neighbors: dict[str, PlcNeighbor] | None = None


def _rate(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


class TplinkPlcCoordinator(DataUpdateCoordinator[TplinkPlcData]):
    """Poll one device through its single client."""

    config_entry: TplinkPlcConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: TplinkPlcConfigEntry,
        client: TddpClient,
        profile: ModelProfile,
    ) -> None:
        seconds = config_entry.options.get(CONF_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN} {client.host}",
            update_interval=timedelta(seconds=seconds) if seconds else DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self.profile = profile
        self.experimental: bool = config_entry.options.get(CONF_EXPERIMENTAL, False)
        self.identity = DeviceIdentity()
        # A refused login right after the web interface took the session can be a
        # conflict, not a wrong password: ask for the password on the second one.
        self._auth_failures = 0
        # Set by the "pause" button: no poll before this time (UTC).
        self.paused_until: datetime | None = None

    async def async_pause(self) -> None:
        """Stop polling for PAUSE_DURATION and let go of the connection."""
        self.paused_until = dt_util.utcnow() + PAUSE_DURATION
        await self.client.async_disconnect()
        await self.async_refresh()

    async def async_resume(self) -> None:
        """Poll again now, even if the client was stepping aside."""
        self.end_pause()
        await self.async_refresh()

    def end_pause(self) -> None:
        """Forget any pause: called before a user action takes the session back."""
        self.paused_until = None
        self.client.clear_pause()

    async def _async_setup(self) -> None:
        """Read the device identity once, during the first refresh."""
        try:
            self.identity = await async_read_identity(self.client, self.profile)
        except TddpError as err:
            raise self._translate(err) from err

    async def _async_update_data(self) -> TplinkPlcData:
        if self.paused_until is not None:
            if dt_util.utcnow() < self.paused_until:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="paused",
                    translation_placeholders={"time": dt_util.as_local(self.paused_until).strftime("%H:%M")},
                )
            self.paused_until = None
        try:
            data = await self._async_fetch()
        except TddpError as err:
            raise self._translate(err) from err
        self._auth_failures = 0
        return data

    def _translate(self, err: TddpError) -> Exception:
        if isinstance(err, LoginBlocked):
            # Not a wrong password: no reauth, retry at the next poll.
            return UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="login_blocked",
                translation_placeholders={"reason": str(err)},
            )
        if isinstance(err, SessionInUse):
            return UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="session_in_use",
                translation_placeholders={"minutes": str(max(round(err.retry_after / 60), 1))},
            )
        if isinstance(err, InvalidAuth):
            self._auth_failures += 1
            if self._auth_failures >= 2:
                return ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="invalid_auth")
            _LOGGER.debug("Login refused once (%s), retrying at the next update", err)
            return UpdateFailed(translation_domain=DOMAIN, translation_key="login_refused_once")
        if isinstance(err, CannotConnect):
            return UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"host": self.client.host},
            )
        _LOGGER.debug("Unexpected answer from %s: %s", self.client.host, err)
        return UpdateFailed(translation_domain=DOMAIN, translation_key="unexpected_response")

    async def _async_fetch(self) -> TplinkPlcData:
        exp = self.experimental
        data = TplinkPlcData()
        blocks = self.profile.read_blocks(exp)
        if blocks:
            data.blocks = await self.client.async_read_blocks(blocks)
        else:
            await self.client.async_connect()  # still detect an unreachable device

        # Optional reads: an unexpected answer only blanks the matching entities.
        spec = self.profile.sensors.get("connected_clients")
        if spec is not None and spec.enabled(exp) and spec.block is not None:
            try:
                records = await self.client.async_read_records(spec.block)
            except UnexpectedResponse as err:
                _LOGGER.debug("Connected devices not readable: %s", err)
            else:
                data.connected_clients = None if records is None else spec.count(records)

        plc = self.profile.plc
        if plc is not None and plc.enabled(exp) and plc.block is not None and plc.id_field:
            try:
                records = await self.client.async_read_records(plc.block)
            except UnexpectedResponse as err:
                _LOGGER.debug("Powerline information not readable: %s", err)
            else:
                data.plc_neighbors = {}
                for record in records or []:
                    if not (neighbor_id := record.get(plc.id_field)):
                        continue
                    data.plc_neighbors[neighbor_id] = PlcNeighbor(
                        id=neighbor_id,
                        name=record.get(plc.name_field) if plc.name_field else None,
                        tx_rate=_rate(record.get(plc.tx_rate_field)) if plc.tx_rate_field else None,
                        rx_rate=_rate(record.get(plc.rx_rate_field)) if plc.rx_rate_field else None,
                    )
        return data
