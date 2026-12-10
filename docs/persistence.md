# Persistent import foundation

Storage version: 1. Import contract: 1. Storage foundation plus read-only source pilot, 10 December 2026.

The product repository's earlier SQL was a reference, never a deployed schema. This implementation starts a new database and does not claim to migrate that SQL. Any actual future schema upgrade must use an ordered, backed-up migration; other versions are currently refused without altering their data.

## Ownership and identities

One family-level HA config entry owns its SQLite file. The initial config flow creates a durable instance identity. Setup writes a persistent `storage_initialized` flag only after storage opens successfully; subsequent missing storage therefore fails rather than creating an empty family. Opening a file checks integrity, foreign keys, schema version and instance identity.

`children` stores explicitly registered canonical child IDs. Each source learner is uniquely bound by system, HA connection and learner identity. The same source learner cannot silently move to another child. Source record keys preserve the import's child/connection/learner/subject/assignment scope. Canonical assignment IDs are generated once and survive repeat imports/restarts.

This slice creates one canonical assignment per source record. Exact EduLink to-do/calendar links are already collapsed by the adapter. Cross-source matching/merging is not implemented; a distinct EduLink/Sparx source reference remains separate until that next slice. Reader due-date identity remains provisional, not high confidence.

## Transactions and history

One accepted import transaction updates source scope/health/coverage, source records, assignments, relevant history, teacher metadata, subject snapshots/book metadata and quarantine. A failed batch rolls back the transaction, including its new assignments and history. Child registration is a separate explicit operation. External network calls never occur in the transaction; this slice has none.

Latest source evidence is kept separately from a stable projection. Meaningful changes append history; unchanged reads only update last-read/source-observation metadata. A different snapshot revision or a clock-derived due/overdue label alone does not create a progress event. Progress regression is meaningful and retained. Initial observations are not automatically translated into celebrations, rewards or source writes.

Keep source observation, integration read and database-recorded timestamps separate. All stored timing columns are normalised UTC. `createdAt`/`updatedAt` are database recording times; they are not assignment set/completion times. Actual completion actor/time remain unknown when the source does not supply them. Last-incomplete and first-complete source observations are retained, but do not establish active work duration or a per-recompletion session model.

Source timestamps and integration reads reject older batches. A recent read of an older Sparx cache cannot replace newer source facts. Changed assignment facts with the same known source observation timestamp are quarantined rather than treated as a reopening. A Sparx batch without a source observation clock can update unavailable/unknown scope health, but its records are quarantined and existing subject facts retained. EduLink has no source clock, so it uses ordered read observations while continuing to report unknown source freshness. It cannot provide the same source-time guarantee.

The per-batch presence marker prevents stale completion-write capability surviving a disappearance. Absence leaves the assignment and its last known completion intact; it does not prove completion, expiry or deletion. `observation.presentInLatestBatch` exposes that gap, and effective completion-write capability becomes false until the record reappears. Partial coverage still requires interpretation by the future policy layer. No generic missing/overdue/closed-uncompleted workflow is inferred in this storage slice.

## Source metadata and family additions

`source_records.latest_json` retains the current normalised source record/evidence. Retained description/teacher metadata prevents empty historical calendar descriptions from erasing useful instructions or attribution captured earlier. Teacher records use source-scoped names with explicit weak identity; they are not globally matched by name.

Family additions live in a separate table and are overlaid only when reading an assignment. Supported storage fields include title/description corrections, work type, size, obligation, delivery mode, planning date, note and the future manual approval flag. These fields establish storage capability, not new UI/rule scope. `None` clears an override and reveals the latest source value. Changes require a trusted actor, child ownership and the expected assignment revision. A same-value retry creates no extra event/revision. Completion/progress cannot be changed through this metadata method, and Sparx work cannot require parent confirmation.

Subject snapshots retain source XP/levels, SRP, Gold Reader, streak lower-bound flags, provisional/final stars and current/recent book observations independently of assignments. Relevant changes append history across assignment rollover. A metadata catalogue deduplicates the same source-subject/title/author and preserves nonempty descriptions. Those keys are provisional, not provider book IDs or cross-source catalogue matches. A current-book gap/replacement is preserved as an observation, not proof of completion or an exact finish date. Reading episodes, duration metrics and SRP-to-book attribution remain deferred.

## Worker, backups and HA lifecycle

All database create/read/write/validation/backup/close operations run through a dedicated single-thread executor. SQLite's thread-ownership check remains enabled. Up to 16 queued/running calls are accepted; excess calls receive `WorkerBusy` before being queued. Cancelled request waiters do not cancel already accepted transactions or free capacity prematurely. Close prevents new work, drains accepted work and closes SQLite on its owner thread.

The HA runtime opens the worker, registers configured children, reads source caches through the coordinator and publishes a committed in-memory projection. Unload stops source listeners/scheduled refreshes, waits for in-flight imports and closes the worker. Restored state is explicitly marked `requiresSourceRefresh`; persisted health is historical context, not a new successful school fetch. Assignment observation health is the imported evaluation as of its read clock; consumers must evaluate freshness again before making a current policy decision. Diagnostic entities expose data-import health/counts and a content revision; none claims a homework all-clear. Cache-read timestamps alone do not change the content revision. The full snapshot action is HA-admin-only; no PWA API or source-write endpoint is introduced.

Backups use SQLite's online backup API, verify integrity and foreign keys, and publish a private snapshot atomically without replacing an existing target. Database/snapshot files use owner-only creation permissions. Backup rotation, portable exports, restore UI, Repair notifications and full migration handling are not yet implemented. No retention deletion or automatic purge runs.

## Verified limits

Tests prove repeat import/restart identity, separate family overrides, meaningful history, atomic batch rollback, scoped ownership, source-order protection, description preservation, book metadata preservation, consistent backups, worker ownership/cancellation/capacity and setup/unload behaviour against HA interface doubles.

The separate real-HA suite now exercises loader/config/options flows, entities/services, source read transports, admin protection, source failures, rename handling and reload against HA Core 2026.12.0 using synthetic providers. It does not prove the household deployment or live school-source behaviour. Cross-source matching, parent/child PWA permissions, recovery decisions, notification rules, queued source writes and real readback remain next milestones. No household data or production database was changed by the tests.

Operational read failures now update source health and append only meaningful failure/recovery transitions without replacing homework facts. Supplementary calendar failures can retain valid primary to-do imports. Removing a configured source retains its assignments/history and marks their runtime projection unconfigured; it does not delete schoolwork. See the [pilot guide](read-only-pilot.md).
