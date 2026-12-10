"""Lifecycle contract checks with HA interface doubles, not a real HA instance."""

from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from custom_components.family_hub import async_setup_entry, async_unload_entry
from tests.test_store import CHILD, fixture


class SetupNotReady(Exception):
    pass


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="family-hub-lifecycle-")
        self.root = Path(self.directory.name)
        self.entry = SimpleNamespace(entry_id="test-entry", data={"instance_id":"instance-test"}, options={},
            async_on_unload=lambda unsub: None, add_update_listener=lambda listener: lambda: None)
        self.hass = SimpleNamespace(
            config=SimpleNamespace(path=lambda *parts: str(self.root.joinpath(*parts))),
            config_entries=SimpleNamespace(async_update_entry=self.update_entry),
        )
        exceptions = ModuleType("homeassistant.exceptions")
        exceptions.ConfigEntryNotReady = SetupNotReady
        self.modules = patch.dict(sys.modules, {"homeassistant.exceptions":exceptions})
        self.modules.start()

    def update_entry(self, entry, *, data):
        entry.data = data

    async def asyncTearDown(self):
        if hasattr(self.entry, "runtime_data"):
            await self.entry.runtime_data.worker.close()
        self.modules.stop()
        self.directory.cleanup()

    async def test_setup_unload_reload_preserves_committed_projection(self):
        self.assertTrue(await async_setup_entry(self.hass, self.entry))
        self.assertTrue(self.entry.data["storage_initialized"])
        worker = self.entry.runtime_data.worker
        await worker.call("register_child", CHILD, "Example Student")
        await worker.call("import_envelope", fixture("sparx-import-v1.json"))
        self.assertTrue(await async_unload_entry(self.hass, self.entry))
        self.assertTrue(await async_setup_entry(self.hass, self.entry))
        projection = self.entry.runtime_data.projection
        self.assertTrue(projection["requiresSourceRefresh"])
        self.assertEqual(len(projection["children"][0]["assignments"]), 3)

    async def test_missing_initialised_database_fails_instead_of_recreating_empty_state(self):
        await async_setup_entry(self.hass, self.entry)
        await async_unload_entry(self.hass, self.entry)
        database = self.root / "family_hub/test-entry/homework.sqlite3"
        database.unlink()
        with self.assertRaises(SetupNotReady):
            await async_setup_entry(self.hass, self.entry)
        self.assertFalse(database.exists())

    async def test_missing_instance_identity_does_not_create_storage(self):
        self.entry.data = {}
        with self.assertRaises(SetupNotReady):
            await async_setup_entry(self.hass, self.entry)
        self.assertFalse((self.root / "family_hub").exists())
