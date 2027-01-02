"""Tests for the MeteoAlarm event platform."""

from typing import Any
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from meteoalarmapi import UnexpectedError
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
    async_mock_restore_state_shutdown_restart,
    mock_restore_cache_with_extra_data,
)
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.meteoalarm.const import CONF_PROVINCE
from homeassistant.components.meteoalarm.coordinator import SCAN_INTERVAL
from homeassistant.const import (
    CONF_COUNTRY,
    EVENT_STATE_CHANGED,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from .conftest import ALERT

ENTITY_ID = "event.test_province_warning"

NEW_ALERT = ALERT | {
    "identifier": "2",
    "event": "Severe snow warning",
    "awareness_level": "3; orange; Severe",
    "awareness_type": "2; snow-ice",
}

pytestmark = pytest.mark.freeze_time("2026-01-01T12:00:00+00:00")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _update(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> list[tuple[str, str]]:
    """Update the coordinator and return the type and warning of each event."""
    no_event = {hass.states.get(ENTITY_ID).state, STATE_UNAVAILABLE, STATE_UNKNOWN}
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    return [
        (state.attributes["event_type"], state.attributes["identifier"])
        for change in changes
        if change.data["entity_id"] == ENTITY_ID
        and (state := change.data["new_state"]).state not in no_event
    ]


async def test_current_warnings_fire_nothing(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test the warnings found during setup are where the entity starts from."""
    await _setup(hass, mock_config_entry)

    assert hass.states.get(ENTITY_ID).state == STATE_UNKNOWN
    assert entity_registry.async_get(ENTITY_ID).unique_id == (
        f"{mock_config_entry.entry_id}_warning"
    )
    assert await _update(hass, freezer) == []
    assert hass.states.get(ENTITY_ID).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("alerts", "events"),
    [
        pytest.param([ALERT, NEW_ALERT], [("issued", "2")], id="issued"),
        pytest.param(
            [
                ALERT
                | {
                    "identifier": "2",
                    "awareness_level": "3; orange; Severe",
                    "message_type": "Update",
                    "references": (
                        f"sender,{ALERT['identifier']},2026-01-01T08:00:00+00:00"
                    ),
                }
            ],
            [("updated", "2")],
            id="updated",
        ),
        pytest.param([], [("ended", ALERT["identifier"])], id="ended"),
    ],
)
async def test_event(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
    alerts: list[dict[str, Any]],
    events: list[tuple[str, str]],
) -> None:
    """Test each event type has the warning's details."""
    await _setup(hass, mock_config_entry)

    mock_meteoalert.return_value.async_get_alerts.return_value = alerts
    assert await _update(hass, freezer) == events
    assert hass.states.get(ENTITY_ID) == snapshot


async def test_several_events_in_one_update(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test every warning that changed fires its own event."""
    await _setup(hass, mock_config_entry)

    mock_meteoalert.return_value.async_get_alerts.return_value = [
        NEW_ALERT,
        NEW_ALERT | {"identifier": "3", "awareness_type": "3; Thunderstorm"},
    ]
    assert await _update(hass, freezer) == [
        ("ended", ALERT["identifier"]),
        ("issued", "2"),
        ("issued", "3"),
    ]


async def test_ended_when_expired(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a warning ends when it expires, even if the feed still lists it."""
    await _setup(hass, mock_config_entry)

    freezer.move_to("2026-01-01T18:00:00+00:00")
    assert await _update(hass, freezer) == [("ended", ALERT["identifier"])]
    assert await _update(hass, freezer) == []


async def test_failed_update(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test an outage ends nothing, and is followed by what changed during it."""
    await _setup(hass, mock_config_entry)
    get_alerts = mock_meteoalert.return_value.async_get_alerts

    get_alerts.side_effect = UnexpectedError
    assert await _update(hass, freezer) == []
    assert hass.states.get(ENTITY_ID).state == STATE_UNAVAILABLE

    get_alerts.side_effect = None
    get_alerts.return_value = [ALERT, NEW_ALERT]
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    # The event trigger ignores a change from unavailable, so the entity is
    # available again before the event
    states = [
        change.data["new_state"]
        for change in changes
        if change.data["entity_id"] == ENTITY_ID
    ]
    assert [state.attributes["event_type"] for state in states] == [None, "issued"]
    assert states[0].state == STATE_UNKNOWN


async def test_restart(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a warning issued during a restart fires, and a known one doesn't."""
    get_alerts = mock_meteoalert.return_value.async_get_alerts
    await _setup(hass, mock_config_entry)
    get_alerts.return_value = [ALERT, NEW_ALERT]
    assert await _update(hass, freezer) == [("issued", "2")]
    last_event = hass.states.get(ENTITY_ID)
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await async_mock_restore_state_shutdown_restart(hass)

    get_alerts.return_value = [
        ALERT,
        NEW_ALERT,
        NEW_ALERT | {"identifier": "3", "awareness_type": "3; Thunderstorm"},
    ]
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY_ID)
    assert state.state == last_event.state
    assert state.attributes == last_event.attributes

    assert await _update(hass, freezer) == [("issued", "3")]


async def test_another_area_starts_again(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_meteoalert: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test the last event and the warnings of another area aren't restored."""
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(ENTITY_ID, "2026-01-01T11:00:00.000+00:00"),
                {
                    "last_event_type": "issued",
                    "last_event_attributes": NEW_ALERT,
                    "area": [
                        mock_config_entry.data[CONF_COUNTRY],
                        f"Not {mock_config_entry.data[CONF_PROVINCE]}",
                        None,
                        None,
                    ],
                    "warnings": [NEW_ALERT],
                },
            ),
        ),
    )
    await _setup(hass, mock_config_entry)

    state = hass.states.get(ENTITY_ID)
    assert state.state == STATE_UNKNOWN
    assert state.attributes["event_type"] is None
    assert "headline" not in state.attributes
    assert await _update(hass, freezer) == []
