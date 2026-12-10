"""Re-read source caches without asking providers to fetch or change homework."""

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.entity import DeviceInfo, EntityCategory

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([FamilyHubRefresh(entry)])


class FamilyHubRefresh(ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry):
        self.coordinator = entry.runtime_data.coordinator
        self._attr_unique_id = f"{entry.entry_id}_refresh"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN,entry.entry_id)})

    async def async_press(self):
        await self.coordinator.async_request_refresh()
