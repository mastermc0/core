"""Base entity for the MeteoAlarm integration."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN
from .coordinator import MeteoAlarmCoordinator


class MeteoAlarmEntity(CoordinatorEntity[MeteoAlarmCoordinator]):
    """An entity for a region or a location."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(self, coordinator: MeteoAlarmCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="MeteoAlarm",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://meteoalarm.org",
        )
