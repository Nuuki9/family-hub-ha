import asyncio
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from custom_components.family_hub.core.store import HomeworkStore, StorageError
from custom_components.family_hub.core.worker import StorageWorker, WorkerBusy
from tests.test_store import CHILD, fixture


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="family-hub-worker-")
        self.path = Path(self.directory.name) / "homework.sqlite3"
        self.worker = StorageWorker(self.path, instance_id="worker-test", create=True, max_pending=1)
        self.initial = await self.worker.start()

    async def asyncTearDown(self):
        await self.worker.close()
        self.directory.cleanup()

    async def test_sqlite_owned_by_worker_thread_and_import_reads_after_commit(self):
        with self.assertRaises(sqlite3.ProgrammingError):
            self.worker._store._db.execute("SELECT 1")
        await self.worker.call("register_child", CHILD, "Example Student")
        result = await self.worker.call("import_envelope", fixture("sparx-import-v1.json"))
        snapshot = await self.worker.call("snapshot")
        self.assertEqual(result["created"], 3)
        self.assertEqual(len(snapshot["children"][0]["assignments"]), 3)

    async def test_worker_restart_restores_state_with_refresh_requirement(self):
        await self.worker.call("register_child", CHILD, "Example Student")
        await self.worker.call("import_envelope", fixture("sparx-import-v1.json"))
        await self.worker.close()
        self.worker = StorageWorker(self.path, instance_id="worker-test")
        restored = await self.worker.start()
        self.assertTrue(restored["requiresSourceRefresh"])
        self.assertEqual(len(restored["children"][0]["assignments"]), 3)

    async def test_cancelled_caller_does_not_abandon_transaction_or_queue_capacity(self):
        started, release = threading.Event(), threading.Event()
        original = self.worker._store.register_child

        def blocked(*args, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("Test failed to release worker")
            return original(*args, **kwargs)

        self.worker._store.register_child = blocked
        task = asyncio.create_task(self.worker.call("register_child", CHILD, "Example Student"))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaises(WorkerBusy):
                await self.worker.call("snapshot")
        finally:
            release.set()
            await self.worker.close()
        restored = HomeworkStore(self.path, instance_id="worker-test")
        try:
            self.assertEqual(restored.snapshot()["children"][0]["id"], CHILD)
        finally:
            restored.close()

    async def test_closed_worker_refuses_more_work(self):
        await self.worker.close()
        with self.assertRaisesRegex(RuntimeError, "not available"):
            await self.worker.call("snapshot")

    async def test_missing_database_start_fails_and_cleans_up_executor(self):
        missing = StorageWorker(Path(self.directory.name) / "missing.sqlite3", instance_id="worker-test")
        with self.assertRaises(StorageError):
            await missing.start()
        await missing.close()
        self.assertFalse((Path(self.directory.name) / "missing.sqlite3").exists())

    async def test_private_or_unknown_method_not_exposed(self):
        with self.assertRaises(ValueError):
            await self.worker.call("_db")


if __name__ == "__main__":
    unittest.main()
