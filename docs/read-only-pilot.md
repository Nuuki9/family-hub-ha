# Read-only pilot: HA Core 2026.12.0

Package version: 0.2.0. Tested locally against actual Home Assistant Core 2026.12.0 using synthetic source providers. The school portals and household HA instance were not contacted by these tests. This is a data-validation pilot, not the finished homework dashboard.

## Install the pilot code

1. Commit/push the reviewed changes in this repository first. GitHub/HACS must have the 0.2.0 package; the earlier storage-only version cannot connect sources.
2. Add `https://github.com/Nuuki9/family-hub-ha` to HACS as an Integration custom repository, then download/update it. Confirm that `custom_components/family_hub/manifest.json` reports version 0.2.0.
3. Restart Home Assistant, then add **Family Hub** under Settings → Devices & services.

Manual alternative: copy the complete `custom_components/family_hub` folder into HA's persistent configuration directory, preserving its `core/storage.sql`, `contracts`, translations and other files. In HA Container this is the directory mounted as `/config`. Restart HA after the copy. Runtime data is stored separately under `/config/family_hub/<entry_id>`, not inside the replaceable component folder.

An earlier storage-only Family Hub entry can be kept. After updating/restarting, use its Configure action and add a child. Its existing instance identity/database are retained. Do not delete the integration or its database to get the new source form.

## Source setup

For each child, enter the display name/time zone and select the existing source entities:

| Source | Select |
| --- | --- |
| Sparx | Its **Homework data status** sensor, exposing `data_role: homework_snapshot`, schema 1 and a config-entry ID. This is the status sensor, not a due/progress sensor. The source must provide `sparx_parent.get_snapshot`. |
| EduLink | The child's homework to-do list. |
| EduLink history/teachers | The same child's homework calendar. Recommended; the to-do list remains the primary source. |

For the calendar, enable **Show submitted homework in the calendar** in the existing EduLink integration options. Family Hub reads that setting; it does not change it. If completed calendar items are hidden, the pilot reports partial historical coverage. The source's recent-past retention limit still applies.

The form verifies source ownership through the HA registry/device metadata. It rejects an EduLink calendar belonging to another child. The native EduLink learner prefix uses the reviewed integration's device-identifier format; an unrecognised format is rejected rather than guessed. Source credentials/parent portal links are never entered into Family Hub.

Configure → Add/Edit child supports additional children. Editing preserves the child's canonical ID and previously imported assignment IDs. Removing a source from a child's configuration retains its historical data and marks its records `sourceConfigured: false`; no source records or homework are deleted. Changing to an entirely different source identity is not an automatic assignment merge.

## Inspect the result

The integration creates one Family Hub diagnostic device with:

- **Data status:** Imported, Partially imported or Unavailable.
- **Stored assignments:** retained source-backed assignments, including history. This is not an outstanding-work count; cross-source matching is not applied yet.
- **Source errors:** currently unavailable/invalid source reads.
- **Read source data:** re-read existing source caches. It does not force a school-portal refresh or change any homework.

The source snapshots are re-read every five minutes, with source-state changes also requesting an import. The small Data status sensor has `data_role: family_hub_snapshot`, config-entry/schema metadata and a `snapshot_revision` that changes for meaningful data/health changes, not every unchanged cache read. Registry IDs preserve bindings across entity renames; the next event or periodic refresh resolves the current name.

As an HA administrator, open Developer Tools → Actions, choose **Family Hub: Get homework snapshot**, select the Family Hub config entry and run it. The action is `family_hub.get_snapshot`, input `config_entry_id`, and returns the cached committed projection. The full response is admin-only; trusted HA internal automations can also call it. Downloadable integration diagnostics contain only operational counts/codes, not schoolwork, names or source identifiers.

Check the returned data:

1. `read_only` is true and `source_writes_enabled` is false.
2. Each selected source has a read result and its own health/warnings. A successful import is not proof of a new school fetch.
3. Sparx Reader is mapped to English/reading, with provider completion and informational percentage/SRP kept separate. XP/levels, Gold/streak and current/recent books remain under subject snapshots.
4. EduLink records have published dates, completion and available instructions, with teacher enrichment/history from the calendar. The exclusive calendar end date is not used as the deadline.
5. Historical incomplete work is retained as evidence; it is not automatically treated as actionable catch-up or completed.

The sanitised test data yields 22 stored records (3 Sparx plus 19 EduLink). Live counts may differ. EduLink source freshness remains unknown because its current public views lack a school-fetch timestamp. Sparx older catch-up coverage remains unknown. **Imported means the configured data was read, not that the child is done for now or that all historical work is known.**

## Failure behaviour

- A failed source read preserves existing assignments and records an operational failure. Repeated identical failures do not flood history.
- A missing/malformed calendar can fall back to valid current to-do data and report partial coverage; bad calendar records are not imported.
- Invalid source schema versions are rejected and reported with a fixed code, without logging the schoolwork payload.
- A missing/corrupt/wrong-instance/unsupported-version database fails setup instead of creating an empty family. Preserve the original file and resolve the storage issue; backup/restore UI is not implemented yet.
- School-source failure and storage failure remain distinct. Full snapshot requests are refused if the storage/coordinator update itself fails.

## Next milestone

Validate this output against the real source views. Then implement source matching and canonical policies, practical deadlines/RAG, and only subsequently a durable EduLink completion outbox/readback. Listo's transport/evidence contract, parent/child PWA permissions, notifications and household UI remain separate work. This pilot has no completion actions, gaming/free-time rules, or notification delivery.

See [HACS custom repositories](https://hacs.dev/docs/faq/custom_repositories/) and the [implementation roadmap](roadmap.md).

## Homework view preview

The admin snapshot now includes a `homeworkView` for each child. It groups
assignments and supplies a reason for the workload signal. The trial workload
rule is amber for four or more pending assignments through the next four
calendar days. A finish-by date tomorrow also triggers amber. The view leaves
a clear signal unconfirmed while source coverage is incomplete.

The preview uses explicit family metadata for optional work, revision labels
and a decision that missed work is no longer required. There is no HA editing
screen in this slice. For the December example, the agreed family annotations
are Spanish and History as revision, the Art competition as optional, and
the older Religious Education booklet as closed without completion.
