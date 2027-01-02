"""Event platform for the MeteoAlarm integration."""

from dataclasses import dataclass
from typing import Any, override

from meteoalarmapi import AlertTracker

from homeassistant.components.event import EventEntity, EventExtraStoredData
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData

from .coordinator import MeteoAlarmConfigEntry, MeteoAlarmCoordinator, monitored_area
from .entity import MeteoAlarmEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeteoAlarmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the MeteoAlarm event entity from a config entry."""
    async_add_entities([MeteoAlarmWarningEvent(entry.runtime_data)])


@dataclass
class MeteoAlarmExtraStoredData(EventExtraStoredData):
    """The last event, and the warnings the next update is compared with."""

    area: list[Any]
    warnings: list[dict[str, Any]] | None


class MeteoAlarmWarningEvent(MeteoAlarmEntity, EventEntity):
    """Fires for each warning that is issued, updated or ended."""

    _attr_event_types = ["issued", "updated", "ended"]
    _attr_translation_key = "warning"
    _unrecorded_attributes = frozenset({"description", "instruction"})

    def __init__(self, coordinator: MeteoAlarmCoordinator) -> None:
        """Initialize the event entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_warning"
        self._area = [*monitored_area(entry.data)]
        self._tracker = AlertTracker()

    @override
    async def async_get_last_extra_data(self) -> ExtraStoredData | None:
        """Return the stored event and warnings, unless they're for another area."""
        extra_data = await super().async_get_last_extra_data()
        if extra_data is None or extra_data.as_dict().get("area") != self._area:
            return None
        return extra_data

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the known warnings, or start from the current ones."""
        await super().async_added_to_hass()
        if (extra_data := await self.async_get_last_extra_data()) and (
            warnings := extra_data.as_dict()["warnings"]
        ) is not None:
            # What changed in the meantime fires at the next update, as
            # automations may not be running yet
            self._tracker = AlertTracker(warnings)
        else:
            self._tracker.update(self.coordinator.current_alerts())

    @property
    @override
    def extra_restore_state_data(self) -> MeteoAlarmExtraStoredData:
        """Return the last event and the known warnings to be restored."""
        event = super().extra_restore_state_data
        return MeteoAlarmExtraStoredData(
            event.last_event_type,
            event.last_event_attributes,
            self._area,
            self._tracker.known,
        )

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Fire an event for each warning that changed."""
        # After an outage, be available again before the first event
        super()._handle_coordinator_update()
        if not self.coordinator.last_update_success:
            return
        for change in self._tracker.update(self.coordinator.current_alerts()):
            attributes = dict(change.alert)
            if change.previous:
                attributes["previous_awareness_level"] = change.previous.get(
                    "awareness_level"
                )
            self._trigger_event(change.type, attributes)
            self.async_write_ha_state()
