"""A bounded single-owner executor for SQLite and contract validation."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from .store import HomeworkStore


class WorkerBusy(RuntimeError):
    """The caller must retry later; no work was accepted."""


class StorageWorker:
    ALLOWED = frozenset({
        "register_child", "import_envelope", "import_source", "record_source_failure", "get_assignment", "list_assignments",
        "set_family_additions", "history", "subject_snapshots", "book_catalogue", "snapshot", "backup",
    })

    def __init__(self, path, *, instance_id, create=False, max_pending=16):
        if max_pending < 1:
            raise ValueError("Worker capacity must be positive")
        self._path = path
        self._instance_id = instance_id
        self._create = create
        self._max_pending = max_pending
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="family-hub-db")
        self._store = None
        self._pending = set()
        self._closing = False
        self._started = False
        self._close_task = None

    def _open(self):
        self._store = HomeworkStore(self._path, instance_id=self._instance_id, create=self._create)
        return self._store.snapshot()

    async def start(self):
        if self._started or self._closing:
            raise RuntimeError("Worker cannot be started twice")
        self._started = True
        try:
            snapshot = await asyncio.get_running_loop().run_in_executor(self._executor, self._open)
            # Restored collector health is historical context, not a fresh sync.
            return {**snapshot, "requiresSourceRefresh": True}
        except BaseException:
            await self.close()
            raise

    async def call(self, method, *args, **kwargs):
        if not self._started or self._closing or self._store is None:
            raise RuntimeError("Storage worker is not available")
        if method not in self.ALLOWED:
            raise ValueError("Unsupported storage method")
        if len(self._pending) >= self._max_pending:
            raise WorkerBusy("Storage worker is at capacity")
        future = asyncio.get_running_loop().run_in_executor(
            self._executor, partial(getattr(self._store, method), *args, **kwargs),
        )
        self._pending.add(future)
        future.add_done_callback(self._pending.discard)
        # Cancelling a request cannot cancel a transaction already running. Keep
        # tracking the underlying work until it finishes, including during unload.
        return await asyncio.shield(future)

    def _close(self):
        if self._store is not None:
            self._store.close()
            self._store = None

    async def close(self):
        if self._close_task is None:
            self._closing = True
            self._close_task = asyncio.create_task(self._finish_close())
        await asyncio.shield(self._close_task)

    async def _finish_close(self):
        self._closing = True
        await asyncio.get_running_loop().run_in_executor(self._executor, self._close)
        await asyncio.to_thread(self._executor.shutdown, wait=True)
