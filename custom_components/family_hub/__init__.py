"""Family Hub read-only source pilot. HA imports stay out of the pure core."""

from dataclasses import dataclass
from copy import deepcopy
from datetime import UTC, datetime

from .core.homework_view import homework_view

from .const import DOMAIN
from .core.worker import StorageWorker


@dataclass
class FamilyHubRuntime:
    worker: StorageWorker
    projection: dict
    coordinator: object = None


async def async_setup(hass, config):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers.service import async_register_admin_service
    import voluptuous as vol

    async def get_snapshot(call):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError("Select a loaded Family Hub integration")
        runtime = entry.runtime_data
        if runtime.coordinator and not runtime.coordinator.last_update_success:
            raise ServiceValidationError("Family Hub storage is unavailable; check the integration status")
        snapshot = deepcopy(runtime.coordinator.data if runtime.coordinator else runtime.projection)
        now = datetime.now(UTC)
        for child in snapshot["children"]:
            child["homeworkView"] = homework_view(child, now)
        return snapshot

    async_register_admin_service(hass, DOMAIN, "get_snapshot", get_snapshot,
        schema=vol.Schema({vol.Required("config_entry_id"):str}), supports_response=SupportsResponse.ONLY)
    return True


async def _options_updated(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass, entry):
    from homeassistant.exceptions import ConfigEntryNotReady

    instance_id = entry.data.get("instance_id")
    if not instance_id:
        raise ConfigEntryNotReady("Family Hub storage identity is missing; setup needs attention")
    worker = StorageWorker(
        hass.config.path(DOMAIN, entry.entry_id, "homework.sqlite3"),
        instance_id=instance_id,
        create=not entry.data.get("storage_initialized", False),
    )
    try:
        projection = await worker.start()
    except Exception as error:
        raise ConfigEntryNotReady("Family Hub storage could not be opened; existing files were retained") from error
    try:
        # This persistent flag distinguishes a fresh install from a missing DB.
        if not entry.data.get("storage_initialized", False):
            hass.config_entries.async_update_entry(entry, data={**entry.data, "storage_initialized": True})
        projection.update(schema_version=1,read_only=True,source_writes_enabled=False,
                          matching_applied=False,data_status="not_configured",sources=[])
        runtime = entry.runtime_data = FamilyHubRuntime(worker, projection)
        children = entry.options.get("children", entry.data.get("children", []))
        if children:
            from .coordinator import FamilyHubCoordinator
            runtime.coordinator = FamilyHubCoordinator(hass, entry, worker, children)
            await runtime.coordinator.async_initialize()
            await hass.config_entries.async_forward_entry_setups(entry, ["sensor", "button"])
        entry.async_on_unload(entry.add_update_listener(_options_updated))
    except BaseException:
        if "runtime" in locals() and runtime.coordinator:
            await runtime.coordinator.async_stop()
        await worker.close()
        raise
    return True


async def async_unload_entry(hass, entry):
    if entry.runtime_data.coordinator:
        if not await hass.config_entries.async_unload_platforms(entry, ["sensor", "button"]):
            return False
        await entry.runtime_data.coordinator.async_stop()
    await entry.runtime_data.worker.close()
    return True
