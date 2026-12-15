"""Setup, entities, writes, error handling."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.tplink_plc.const import DOMAIN
from custom_components.tplink_plc.tddp import CannotConnect, InvalidAuth, SessionInUse

from .conftest import B5, B24, LED, MAC, options

WIFI5 = "switch.tl_wpa7617_wi_fi_5_ghz"
WIFI24 = "switch.tl_wpa7617_wi_fi_2_4_ghz"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_confirmed_entities_only(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(WIFI5).state == STATE_ON
    assert entity_registry.async_get(WIFI5).unique_id == f"{MAC}_wifi_5ghz"
    assert hass.states.get(WIFI24).state == STATE_ON
    assert hass.states.get("switch.tl_wpa7617_leds").state == STATE_ON
    # unconfirmed features (reboot) and features without a location (powerline) are not created
    assert sorted(
        e.unique_id
        for e in er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)
        if e.domain in ("button", "binary_sensor")
    ) == [f"{MAC}_pause_polling", f"{MAC}_resume_polling"]
    mock_client.async_read_blocks.assert_awaited_with([B5, B24, LED])
    mock_client.async_read_records.assert_awaited_with("13|1,0,0")


async def test_experimental_entities(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    mock_client.async_read_records.return_value = [
        {"mac": "AA-BB-CC-00-00-01", "online": "1"},
        {"mac": "AA-BB-CC-00-00-02", "online": "1"},
        {"mac": "AA-BB-CC-00-00-03", "online": "1"},
        {"mac": "AA-BB-CC-00-00-04", "online": "0"},  # offline
        {"mac": "00-00-00-00-00-00", "online": "0"},  # empty slot
    ]
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options=options(experimental=True))
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(WIFI24).state == STATE_ON
    assert hass.states.get("sensor.tl_wpa7617_connected_devices").state == "3"
    # reboot button exists but is disabled by default
    assert hass.states.get("button.tl_wpa7617_restart") is None


async def test_turn_off_writes_only_target_fields(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    blocks: dict[str, dict[str, str]],
) -> None:
    await _setup(hass, config_entry)

    async def update(block: str, changes: dict[str, str], *, set_if_present: dict[str, str]) -> bool:
        blocks[block].update(changes)
        return True

    mock_client.async_update_fields.side_effect = update
    await hass.services.async_call("switch", "turn_off", {"entity_id": WIFI5}, blocking=True)
    mock_client.async_update_fields.assert_awaited_once_with(
        B5, {"bEnable": "0"}, set_if_present={"bSecCheck": "1"}
    )
    await hass.async_block_till_done()
    assert hass.states.get(WIFI5).state == STATE_OFF


async def test_unreachable_makes_entities_unavailable(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    mock_client.async_read_blocks.side_effect = CannotConnect("down")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE


async def test_invalid_auth_starts_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    mock_client.async_read_blocks.side_effect = InvalidAuth("nope")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    # one refusal can be a session conflict: no reauth yet
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_session_in_use_does_not_start_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    read_blocks = mock_client.async_read_blocks.side_effect
    mock_client.async_read_blocks.side_effect = SessionInUse("web interface", retry_after=600)
    for _ in range(3):
        freezer.tick(timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE
    mock_client.async_read_blocks.side_effect = read_blocks
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(WIFI5).state == STATE_ON


async def test_setup_retry_when_unreachable(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    mock_client.async_read_blocks.side_effect = CannotConnect("down")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    mock_client.async_close.assert_awaited()


async def test_unload_closes_client(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    mock_client.async_close.assert_awaited()


async def test_login_blocked_does_not_start_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    from custom_components.tplink_plc.tddp import LoginBlocked

    await _setup(hass, config_entry)
    mock_client.async_read_blocks.side_effect = LoginBlocked("locked")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


PAUSE = "button.tl_wpa7617_pause_polling_for_30_min"
RESUME = "button.tl_wpa7617_resume_polling"


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_pause_stops_polling_for_30_min(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    await hass.services.async_call("button", "press", {"entity_id": PAUSE}, blocking=True)
    await hass.async_block_till_done()
    mock_client.async_disconnect.assert_awaited_once()
    mock_client.async_close.assert_not_awaited()  # no logout: it could end the browser's session
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE
    assert hass.states.get(RESUME).state != STATE_UNAVAILABLE
    reads = mock_client.async_read_blocks.await_count
    for _ in range(25):
        await _tick(hass, freezer, 61)
    assert mock_client.async_read_blocks.await_count == reads
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    for _ in range(6):
        await _tick(hass, freezer, 61)
    assert mock_client.async_read_blocks.await_count > reads
    assert hass.states.get(WIFI5).state == STATE_ON


async def test_resume_polls_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    await _setup(hass, config_entry)
    await hass.services.async_call("button", "press", {"entity_id": PAUSE}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(WIFI5).state == STATE_UNAVAILABLE
    await hass.services.async_call("button", "press", {"entity_id": RESUME}, blocking=True)
    await hass.async_block_till_done()
    mock_client.clear_pause.assert_called()
    assert hass.states.get(WIFI5).state == STATE_ON


async def test_switch_action_ends_pause(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    await hass.services.async_call("button", "press", {"entity_id": PAUSE}, blocking=True)
    await hass.async_block_till_done()
    assert coordinator.paused_until is not None
    # the entity is unavailable, so call the write path directly as a user action would
    entity = hass.data["entity_components"]["switch"].get_entity(WIFI5)
    await entity.async_turn_off()
    await hass.async_block_till_done()
    assert coordinator.paused_until is None
    mock_client.clear_pause.assert_called()
    assert hass.states.get(WIFI5).state == STATE_ON  # polled again (mock data unchanged)
