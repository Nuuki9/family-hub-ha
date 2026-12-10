# Implementation roadmap

| Stage | State | Result |
| --- | --- | --- |
| Source/import contracts | Implemented and tested offline | Sparx schema-1 and EduLink to-do/calendar adapters, preserved evidence and normalised imports. |
| Persistent import foundation | Implemented and tested locally | Durable assignment/source identities, meaningful history, family additions, teacher/recognition/book metadata, backups and single-owner worker. |
| HA package/lifecycle | Scaffold; interface tests pass | Family-level setup, private config-volume storage, missing-storage protection and unload. Real HA/config-flow/package validation pending. |
| Live source setup/read transport | Next | Explicit child/source registry bindings, reliable source health, polling/update events and calendar read transport. |
| Matching and completion outbox | Next after source setup | Same-assignment matching, authority, durable operation generations, retry/restart reconciliation and exact EduLink readback. |
| Canonical policy/read API | Pending | Published/practical deadlines, optional/recovery work, scoped requirements, explainable RAG and authenticated child/parent API. |
| PWA and HA projections | Pending in their respective repositories | Responsive family interface, useful HA entities/events/actions and no duplicate mutable data store. |
| Pilot/notifications | Pending | Real-source tests, permissions, actionable notification policies, backup/restore rehearsal and family feedback. |

Product requirements and deferred scope remain in [family-hub](https://github.com/Nuuki9/family-hub). Manual assignment progress, full approval/recovery screens, analytics and later family modules are not introduced by the storage foundation.
