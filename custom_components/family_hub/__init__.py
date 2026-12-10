"""Family Hub: integration-owned storage foundation.

No source services, public HTTP commands or entity projections are registered
in this first slice. HA imports are lazy so the core can be tested independently.
"""

from dataclasses import dataclass

from .const import DOMAIN
from .core.worker import StorageWorker


@dataclass
class FamilyHubRuntime:
    worker: StorageWorker
    projection: dict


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
        entry.runtime_data = FamilyHubRuntime(worker, projection)
    except BaseException:
        await worker.close()
        raise
    return True


async def async_unload_entry(hass, entry):
    await entry.runtime_data.worker.close()
    return True
