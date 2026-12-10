"""Small operational projections, not homework priority or all-clear signals."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data.coordinator
    async_add_entities([FamilyHubSensor(coordinator, entry, key) for key in
                        ("data_status", "stored_assignments", "source_errors")])


class FamilyHubSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self.key = key
        self.entry_id = entry.entry_id
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN,entry.entry_id)}, name="Family Hub",
                                           manufacturer="Family Hub", model="Homework data hub")
        if key == "data_status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ["not_configured", "imported", "partial", "unavailable"]

    @property
    def native_value(self):
        data = self.coordinator.data
        if self.key == "data_status":
            return data["data_status"]
        if self.key == "source_errors":
            return sum(s["readState"] == "unavailable" for s in data["sources"])
        return sum(len(c["assignments"]) for c in data["children"])

    @property
    def extra_state_attributes(self):
        if self.key != "data_status":
            return {"includes_history":True, "matching_applied":False} if self.key == "stored_assignments" else None
        return {"read_only":True, "source_writes_enabled":False,
                "data_role":"family_hub_snapshot", "schema_version":1,
                "config_entry_id":self.entry_id,
                "snapshot_revision":self.coordinator.data["snapshot_revision"],
                "configured_sources":len(self.coordinator.data["sources"]),
                "unknown_freshness_sources":sum(s["health"]["status"] == "unknown"
                                                for s in self.coordinator.data["sources"])}
