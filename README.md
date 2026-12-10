# Family Hub for Home Assistant

Integration-owned homework data for the Family Hub project. The separate [family-hub repository](https://github.com/Nuuki9/family-hub) holds the PWA and product/cross-system design.

**Version 0.2.0 is a read-only data-validation pilot.** It connects existing Sparx/EduLink HA interfaces to transactional SQLite storage and exposes small diagnostic entities plus an admin-only snapshot action. Setup/import/reload and source/error handling are tested against real HA Core 2026.12.0 with synthetic providers. No household deployment or GitHub release is performed by this change.

Start with the [read-only pilot guide](docs/read-only-pilot.md). This is not the finished homework app: cross-source matching, practical deadlines/RAG, completion writes, PWA API, Listo and notifications remain pending.

## Implemented

- Versioned source/import contracts and sanitised fixtures.
- Integration-owned SQLite, separate from Recorder, with permanent assignment IDs and source-scoped identities.
- Repeated imports preserve IDs/revisions and avoid duplicate meaningful history.
- Separate family additions/overrides survive source edits and database reopening.
- Progress/metadata history, source health/coverage and quarantined uncertain/conflicting observations.
- Scoped teacher records; subject recognition and book observations; a provisional book metadata catalogue that preserves richer descriptions.
- A bounded database worker owning one SQLite connection on its own thread.
- Verified SQLite backups and explicit errors for missing/corrupt/wrong-instance/unsupported-schema storage.
- Child/source setup and options, registry-backed bindings, five-minute/event-triggered cached imports, partial-data/error handling and redacted operational diagnostics.
- A Family Hub status/count/error device, source-read button and admin-only `family_hub.get_snapshot` response action. No source-write actions.

The HA domain is `family_hub`. Its future deployment stores data at `<config>/family_hub/<entry_id>/homework.sqlite3`, inside HA's persistent config volume. No separate backend/database server is introduced.

## Development checks

Use Python 3.14 with an isolated environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests
```

The lightweight suite has 69 checks: 32 adapter/contract, 28 persistent-store, 6 worker and 3 lifecycle-interface checks. Store/worker checks use actual temporary SQLite files and threads.

A separate suite has 20 tests on real HA Core 2026.12.0, matching the target instance version. It exercises real loader/config/options flows, entity/service registration, source transports, permissions, failures and reloads; its source providers are sanitised stand-ins. It does not contact school portals or a household HA instance. Run it in a separate environment:

```sh
python3 -m venv .venv-ha
.venv-ha/bin/python -m pip install -r requirements-ha-test.txt
.venv-ha/bin/python -m pytest tests/ha -q
```

Both suites are configured in CI. A remote CI result is only available after the workflow is pushed/run.

Try persistent imports with synthetic data:

```sh
.venv/bin/python tools/import_snapshot.py tests/fixtures/sparx-import-v1.json \
  --database /tmp/family-hub-demo/homework.sqlite3 \
  --instance-id demo-instance --child-name 'Example Student' --create

# Same command again: unchanged records, no duplicate assignments/history.
.venv/bin/python tools/import_snapshot.py tests/fixtures/sparx-import-v1.json \
  --database /tmp/family-hub-demo/homework.sqlite3 \
  --instance-id demo-instance --child-name 'Example Student'
```

`--create` explicitly permits a fresh database; without it, missing storage is an error. Reusing a different instance identity is an error. Fixture read times are simulated observation clocks, not live school fetches. The command makes no network requests.

## Boundaries and next work

See [persistence behaviour](docs/persistence.md) and [implementation roadmap](docs/roadmap.md). This repository is now the runtime source of truth; the old tools/SQL in family-hub remain design/reference material.

Full parent/child PWA role mapping is not implemented. The current full-data action requires HA admin access; repository methods remain internal trusted calls with child-scoped ownership checks. No source-write actions or unauthenticated ingestion endpoints exist. Diagnostic counts are not workload/priority/all-clear signals. Publish/push the pilot code before installing it through HACS; the guide also covers manual installation.

Keep school exports, credentials and runtime databases outside Git. Examples in `tests/fixtures` use synthetic child/source/teacher identifiers and book metadata. Persistent files, private exports and development environments are ignored.
