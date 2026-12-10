# Family Hub for Home Assistant

Integration-owned homework data for the Family Hub project. The separate [family-hub repository](https://github.com/Nuuki9/family-hub) holds the PWA and product/cross-system design.

**Development foundation, not yet ready for a family pilot.** Current code provides validated offline Sparx/EduLink adapters, transactional SQLite storage and an HA setup/unload scaffold. It does not yet connect live sources, create dashboard entities, expose the PWA API, match assignments across sources or write completions back to EduLink. No release is published by this change.

## Implemented

- Versioned source/import contracts and sanitised fixtures.
- Integration-owned SQLite, separate from Recorder, with permanent assignment IDs and source-scoped identities.
- Repeated imports preserve IDs/revisions and avoid duplicate meaningful history.
- Separate family additions/overrides survive source edits and database reopening.
- Progress/metadata history, source health/coverage and quarantined uncertain/conflicting observations.
- Scoped teacher records; subject recognition and book observations; a provisional book metadata catalogue that preserves richer descriptions.
- A bounded database worker owning one SQLite connection on its own thread.
- Verified SQLite backups and explicit errors for missing/corrupt/wrong-instance/unsupported-schema storage.

The HA domain is `family_hub`. Its future deployment stores data at `<config>/family_hub/<entry_id>/homework.sqlite3`, inside HA's persistent config volume. No separate backend/database server is introduced.

## Development checks

Use Python 3.14 with an isolated environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests
```

The current suite has 66 checks: 32 adapter/contract, 25 persistent-store, 6 worker and 3 lifecycle-interface checks. Store/worker checks use actual temporary SQLite files and threads. HA lifecycle checks use interface doubles, not a real HA installation. A live/pinned HA setup test, config-flow validation and packaging validation remain before deployment.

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

Role/user mapping is not implemented. Repository methods are internal trusted calls with child-scoped ownership checks, not a public API or a substitute for authorisation. No source-write actions or unauthenticated ingestion endpoints exist in this slice. HACS/manifest files establish the package layout for later deployment; they do not indicate pilot readiness.

Keep school exports, credentials and runtime databases outside Git. Examples in `tests/fixtures` use synthetic child/source/teacher identifiers and book metadata. Persistent files, private exports and development environments are ignored.
