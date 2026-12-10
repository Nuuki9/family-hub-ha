"""Transactional storage. Every method is internal and must run on its owner thread.

This slice stores one canonical assignment per source identity. Linking multiple
sources and source-write queues are separate work; no silent merge is performed.
"""

from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo


SCHEMA_VERSION = 1


class StorageError(RuntimeError):
    """Storage needs attention; never interpret this as an empty homework list."""


class RevisionConflict(ValueError):
    """Caller must reload the assignment before changing family additions."""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp requires timezone")
    return parsed.astimezone(UTC).isoformat(timespec="microseconds")


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def meaningful(record):
    """Source facts, excluding clock-derived status and raw formatting/evidence."""
    return {k: v for k, v in record.items() if k not in ("evidence", "sourceStatus")}


class HomeworkStore:
    def __init__(self, path, *, instance_id, create=False):
        self.path = Path(path)
        self._db = None
        if not isinstance(instance_id, str) or not instance_id:
            raise ValueError("A persistent instance identity is required")
        existed = self.path.exists()
        if not existed and not create:
            raise StorageError("Previously initialised database is missing")
        if not existed:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Avoid replacing another process's database after the existence check.
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
        try:
            self._db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True,
                                       isolation_level=None, timeout=5)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA synchronous=FULL")
            if not existed:
                self._db.executescript((Path(__file__).parent / "storage.sql").read_text())
                self._db.execute("INSERT INTO metadata VALUES (1, ?, ?)", (instance_id, now()))
                self._db.execute("COMMIT")
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise StorageError(f"Unsupported storage version {version}; no automatic reset")
            if self._db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise StorageError("Database integrity check failed")
            if self._db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageError("Database ownership/reference check failed")
            identity = self._db.execute("SELECT instance_id FROM metadata WHERE singleton=1").fetchone()
            if identity is None or identity[0] != instance_id:
                raise StorageError("Database belongs to another Family Hub instance")
        except Exception as error:
            self.close()
            if isinstance(error, StorageError):
                raise
            raise StorageError("Unable to initialise/open homework storage; original file retained") from error

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    @contextmanager
    def transaction(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def register_child(self, child_id, display_name, time_zone="Europe/London"):
        if not child_id or not display_name:
            raise ValueError("Child identity and name are required")
        ZoneInfo(time_zone)
        with self.transaction():
            self._db.execute(
                "INSERT INTO children VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "display_name=excluded.display_name, time_zone=excluded.time_zone",
                (child_id, display_name, time_zone),
            )

    def _event(self, child, scope, assignment, kind, read_at, source_at, payload, actor=None):
        self._db.execute(
            "INSERT INTO history_events (child_id, scope_id, assignment_id, kind, source_observed_at, "
            "read_at, recorded_at, actor_id, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (child, scope, assignment, kind, source_at, read_at, now(), actor, encode(payload)),
        )

    def _quarantine(self, scope, record, reason, read_at):
        digest = fingerprint({"record": record, "reason": reason})
        self._db.execute(
            "INSERT INTO quarantine VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(scope_id, fingerprint) "
            "DO UPDATE SET last_read_at=excluded.last_read_at",
            (scope, digest, reason, encode(record), read_at, read_at),
        )

    def import_source(self, payload, *, binding, read_at, arguments=None):
        """Translate/validate off the HA event loop, then commit the source batch."""
        from .adapters import adapt_edulink, adapt_sparx
        from jsonschema import ValidationError

        adapter = adapt_sparx if binding["system"] == "sparx" else adapt_edulink
        try:
            envelope = adapter(payload, binding=binding, read_at=read_at, **(arguments or {}))
        except (ValidationError, ValueError, TypeError, KeyError):
            raise ValueError("invalid_source_data") from None
        result = self.import_envelope(envelope)
        return {"result": result, "health": envelope["health"], "issues": envelope["issues"],
                "sourceObservedAt": envelope["sourceObservedAt"]}

    def record_source_failure(self, *, binding, read_at, code):
        """Persist an operational failure without changing homework facts."""
        if code not in ("source_unavailable", "invalid_source_data", "source_binding_changed"):
            raise ValueError("Unsupported failure code")
        scope = encode([binding[k] for k in ("system", "connectionId", "learnerId")])
        timestamp = utc(read_at)
        with self.transaction():
            old = self._db.execute("SELECT * FROM source_scopes WHERE id=?", (scope,)).fetchone()
            if old and old["child_id"] != binding["childId"]:
                raise ValueError("Source learner ownership mismatch")
            if old and timestamp < old["last_read_at"]:
                return
            data = json.loads(old["envelope_json"]) if old else {
                "coverage": [], "issues": [], "sourceRevision": None,
            }
            changed = data.get("readError") != code or data.get("health", {}).get("status") != "unavailable"
            data.update(health={"status": "unavailable", "declaredStatus": "unknown"}, readError=code)
            if old:
                self._db.execute("UPDATE source_scopes SET envelope_json=? WHERE id=?", (encode(data), scope))
            else:
                self._db.execute("INSERT INTO source_scopes VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                    (scope, binding["childId"], binding["system"], binding["connectionId"],
                     binding["learnerId"], str(uuid4()), timestamp, encode(data)))
            if changed:
                self._event(binding["childId"], scope, None, "source_read_failed", timestamp, None, {"code":code})

    def import_envelope(self, envelope):
        # Schema reads/imports happen on the database worker, never HA's event loop.
        from .adapters import validate_import

        validate_import(envelope)
        binding = envelope["binding"]
        child = binding["childId"]
        scope = encode([binding[k] for k in ("system", "connectionId", "learnerId")])
        read_at = utc(envelope["readAt"])
        source_at = utc(envelope["sourceObservedAt"]) if envelope["sourceObservedAt"] else None
        batch_id = str(uuid4())
        recorded_at = now()
        result = {"created": 0, "changed": 0, "unchanged": 0, "quarantined": 0, "ignored": False}
        with self.transaction():
            if self._db.execute("SELECT 1 FROM children WHERE id=?", (child,)).fetchone() is None:
                raise ValueError("Register the child before importing its configured source")
            previous = self._db.execute("SELECT * FROM source_scopes WHERE id=?", (scope,)).fetchone()
            if previous and previous["child_id"] != child:
                raise ValueError("Source learner cannot be silently reassigned to another child")
            if previous and (read_at < previous["last_read_at"] or
                             (source_at and previous["last_source_observed_at"] and
                              source_at < previous["last_source_observed_at"])):
                return {**result, "ignored": True, "reason": "out_of_order"}
            # Store current status/coverage, not another copy of the entire input batch.
            scope_data = {k: envelope[k] for k in ("health", "coverage", "issues", "sourceRevision")}
            old_scope = json.loads(previous["envelope_json"]) if previous else None
            self._db.execute(
                "INSERT INTO source_scopes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "batch_id=excluded.batch_id, "
                "last_read_at=excluded.last_read_at, last_source_observed_at=excluded.last_source_observed_at, "
                "envelope_json=excluded.envelope_json",
                (scope, child, binding["system"], binding["connectionId"], binding["learnerId"], batch_id, read_at,
                 source_at or (previous["last_source_observed_at"] if previous else None), encode(scope_data)),
            )
            # Revisions and repeated reads are not meaningful history on their own.
            scope_facts = {k: scope_data[k] for k in ("health", "coverage", "issues")}
            if old_scope is None or scope_facts != {k: old_scope[k] for k in scope_facts}:
                self._event(child, scope, None, "source_scope_observed", read_at, source_at, scope_facts)
            for record in envelope["records"]:
                key = record["sourceKey"]
                identity = record["sourceIdentity"]
                if binding["system"] == "sparx" and source_at is None:
                    self._quarantine(scope, record, "source_observation_time_unknown", read_at)
                    result["quarantined"] += 1
                    continue
                if key is None or identity["basis"] == "unknown" or identity["confidence"] == "unknown":
                    self._quarantine(scope, record, "unusable_identity", read_at)
                    result["quarantined"] += 1
                    continue
                old = self._db.execute("SELECT * FROM source_records WHERE source_key=?", (key,)).fetchone()
                if old and (old["scope_id"] != scope or old["child_id"] != child):
                    raise ValueError("Source record ownership mismatch")
                # Without a new source observation time, a change in revision alone
                # cannot prove that source completion/progress changed. EduLink has
                # no source clock; its later ordered reads remain explicitly unknown-freshness.
                if old and source_at and old["source_observed_at"] == source_at:
                    old_record = json.loads(old["latest_json"])
                    if meaningful(record) != meaningful(old_record):
                        self._quarantine(scope, record, "conflicting_same_source_observation", read_at)
                        result["quarantined"] += 1
                        continue
                if old and not source_at and read_at == old["last_read_at"]:
                    if meaningful(record) != meaningful(json.loads(old["latest_json"])):
                        self._quarantine(scope, record, "conflicting_same_read", read_at)
                        result["quarantined"] += 1
                        continue
                retained = json.loads(old["retained_json"]) if old else {}
                if record["description"]["text"]:
                    retained["description"] = deepcopy(record["description"])
                if record["teacher"]:
                    retained["teacher"] = deepcopy(record["teacher"])
                effective = deepcopy(record)
                for field in ("description", "teacher"):
                    if field in retained and (not effective[field] or
                       (field == "description" and not effective[field]["text"])):
                        effective[field] = retained[field]
                digest = fingerprint(meaningful(effective))
                changed = old is None or digest != old["facts_fingerprint"]
                assignment_id = old["assignment_id"] if old else str(uuid4())
                teacher_id = None
                if effective["teacher"]:
                    name = effective["teacher"]["name"]
                    self._db.execute(
                        "INSERT INTO teachers VALUES (?, ?, ?, 'source_scoped_name') "
                        "ON CONFLICT(scope_id, display_name) DO NOTHING", (str(uuid4()), scope, name),
                    )
                    teacher_id = self._db.execute(
                        "SELECT id FROM teachers WHERE scope_id=? AND display_name=?", (scope, name),
                    ).fetchone()[0]
                projection = {k: effective[k] for k in (
                    "subject", "title", "titleBasis", "workTypes", "description", "publishedDue",
                    "completion", "progress", "teacher", "sourceScope", "supportsCompletionWrite",
                )}
                projection.update(teacherId=teacher_id, sourceKey=key,
                                  identityConfidence=identity["confidence"])
                if old is None:
                    self._db.execute("INSERT INTO assignments VALUES (?, ?, 1, ?, ?, ?)",
                                     (assignment_id, child, encode(projection), recorded_at, recorded_at))
                elif changed:
                    self._db.execute(
                        "UPDATE assignments SET projection_json=?, revision=revision+1, updated_at=? "
                        "WHERE id=? AND child_id=?", (encode(projection), recorded_at, assignment_id, child),
                    )
                incomplete_at = old["last_incomplete_observed_at"] if old else None
                complete_at = old["first_complete_observed_at"] if old else None
                if source_at and record["completion"]["value"] == "incomplete":
                    incomplete_at = source_at
                if source_at and record["completion"]["value"] == "complete" and complete_at is None:
                    complete_at = source_at
                self._db.execute(
                    "INSERT INTO source_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(source_key) DO UPDATE SET latest_json=excluded.latest_json, "
                    "retained_json=excluded.retained_json, facts_fingerprint=excluded.facts_fingerprint, "
                    "batch_id=excluded.batch_id, "
                    "last_read_at=excluded.last_read_at, source_observed_at=excluded.source_observed_at, "
                    "last_incomplete_observed_at=excluded.last_incomplete_observed_at, "
                    "first_complete_observed_at=excluded.first_complete_observed_at",
                    (key, scope, child, assignment_id, encode(record), encode(retained), digest, batch_id,
                     read_at, source_at or (old["source_observed_at"] if old else None), incomplete_at, complete_at),
                )
                if changed:
                    self._event(child, scope, assignment_id,
                                "assignment_imported" if old is None else "source_facts_changed",
                                read_at, source_at, {"sourceKey": key, "facts": meaningful(effective)})
                result["created" if old is None else "changed" if changed else "unchanged"] += 1
            if binding["system"] != "sparx" or source_at is not None:
                for subject in envelope["subjectSnapshots"]:
                    self._store_subject(child, scope, subject, read_at, source_at)
        return result

    def _store_subject(self, child, scope, subject, read_at, source_at):
        identifier = subject["sourceSubjectId"]
        previous = self._db.execute(
            "SELECT * FROM subject_snapshots WHERE scope_id=? AND subject_id=?", (scope, identifier),
        ).fetchone()
        digest = fingerprint(subject)
        self._db.execute(
            "INSERT INTO subject_snapshots VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(scope_id, subject_id) "
            "DO UPDATE SET snapshot_json=excluded.snapshot_json, fingerprint=excluded.fingerprint, "
            "last_read_at=excluded.last_read_at, source_observed_at=excluded.source_observed_at",
            (scope, identifier, encode(subject), digest, read_at, source_at),
        )
        if previous is None or previous["fingerprint"] != digest:
            self._event(child, scope, None, "subject_observed", read_at, source_at, subject)
        # A metadata catalogue, not a claim about reading episodes or completion dates.
        for book in [subject["currentBook"], *subject["recentBooks"]]:
            if book is None:
                continue
            self._db.execute(
                "INSERT INTO book_metadata VALUES (?, ?, ?, ?, ?, ?, 'source_title_author') "
                "ON CONFLICT(scope_id, subject_id, title, author) DO UPDATE SET "
                "description=COALESCE(excluded.description, book_metadata.description)",
                (str(uuid4()), scope, identifier, book["title"], book["author"] or "", book["description"] or None),
            )

    def get_assignment(self, assignment_id, *, child_id):
        row = self._db.execute("SELECT * FROM assignments WHERE id=? AND child_id=?",
                               (assignment_id, child_id)).fetchone()
        if row is None:
            raise KeyError("Assignment not found for child")
        source = json.loads(row["projection_json"])
        addition = self._db.execute(
            "SELECT values_json FROM family_additions WHERE assignment_id=? AND child_id=?",
            (assignment_id, child_id),
        ).fetchone()
        family = json.loads(addition[0]) if addition else {}
        effective = deepcopy(source)
        effective.update(deepcopy(family))
        observation = self._db.execute(
            "SELECT r.last_read_at, r.source_observed_at, r.latest_json, "
            "r.batch_id=s.batch_id AS present, s.envelope_json "
            "FROM source_records r JOIN source_scopes s ON s.id=r.scope_id WHERE r.assignment_id=?",
            (assignment_id,),
        ).fetchone()
        quality = None
        if observation is not None:
            scope_data = json.loads(observation["envelope_json"])
            quality = {"lastReadAt": observation["last_read_at"],
                       "sourceObservedAt": observation["source_observed_at"],
                       "presentInLatestBatch": bool(observation["present"]),
                       "health": scope_data["health"], "coverage": scope_data["coverage"],
                       "latestCompletion": json.loads(observation["latest_json"])["completion"]}
            if not observation["present"] or scope_data["health"]["status"] == "unavailable":
                effective["supportsCompletionWrite"] = False
        return {"id": row["id"], "childId": row["child_id"], "revision": row["revision"],
                "source": source, "family": family, "effective": effective,
                "observation": quality, "createdAt": row["created_at"], "updatedAt": row["updated_at"]}

    def snapshot(self):
        children = [dict(row) for row in self._db.execute("SELECT * FROM children ORDER BY id")]
        return {"storageVersion": SCHEMA_VERSION, "children": [
            {**child, "assignments": self.list_assignments(child_id=child["id"]),
             "subjectSnapshots": self.subject_snapshots(child_id=child["id"])}
            for child in children
        ]}

    def list_assignments(self, *, child_id):
        identifiers = self._db.execute("SELECT id FROM assignments WHERE child_id=? ORDER BY created_at, id",
                                       (child_id,)).fetchall()
        return [self.get_assignment(row[0], child_id=child_id) for row in identifiers]

    def set_family_additions(self, assignment_id, *, child_id, changes, actor_id, expected_revision):
        if not actor_id or not isinstance(changes, dict):
            raise ValueError("Trusted actor and changes are required")
        self._validate_additions(changes)
        with self.transaction():
            assignment = self.get_assignment(assignment_id, child_id=child_id)
            if assignment["revision"] != expected_revision:
                raise RevisionConflict("Assignment changed; reload before applying family changes")
            if changes.get("requiresParentConfirmation") is True:
                record = self._db.execute("SELECT s.system FROM source_records r JOIN source_scopes s "
                                          "ON s.id=r.scope_id WHERE r.assignment_id=?", (assignment_id,)).fetchone()
                if record is None or record[0] != "edulink":
                    raise ValueError("Parent confirmation does not apply to source-managed work")
            family = deepcopy(assignment["family"])
            for field, value in changes.items():
                if value is None:
                    family.pop(field, None)
                else:
                    family[field] = value
            if family == assignment["family"]:
                return assignment
            timestamp = now()
            self._db.execute("INSERT INTO family_additions VALUES (?, ?, ?, ?, ?) "
                             "ON CONFLICT(assignment_id) DO UPDATE SET values_json=excluded.values_json, "
                             "updated_at=excluded.updated_at, actor_id=excluded.actor_id",
                             (assignment_id, child_id, encode(family), timestamp, actor_id))
            self._db.execute("UPDATE assignments SET revision=revision+1, updated_at=? WHERE id=? AND child_id=?",
                             (timestamp, assignment_id, child_id))
            self._event(child_id, None, assignment_id, "family_additions_changed", timestamp, None,
                        {"changes": changes}, actor_id)
            return self.get_assignment(assignment_id, child_id=child_id)

    @staticmethod
    def _validate_additions(changes):
        vocabularies = {"recoveryDecision": ("not_required",),
                        "size": ("small", "medium", "large"),
                        "obligation": ("required", "optional", "unknown"),
                        "deliveryMode": ("online", "offline", "mixed")}
        allowed = {*vocabularies, "title", "description", "note", "plannedFor", "workTypes",
                   "requiresParentConfirmation"}
        if set(changes) - allowed:
            raise ValueError("Unsupported family field; completion/progress are source-owned")
        for field, value in changes.items():
            if value is None:
                continue
            if field in vocabularies and value not in vocabularies[field]:
                raise ValueError(f"Invalid {field}")
            if field == "requiresParentConfirmation" and type(value) is not bool:
                raise ValueError("Parent confirmation must be boolean")
            if field == "workTypes" and (not isinstance(value, list) or
                any(v not in ("revision", "practice", "creation", "reading", "research", "other") for v in value)):
                raise ValueError("Invalid work types")
            if field in ("title", "description", "note", "plannedFor") and not isinstance(value, str):
                raise ValueError(f"Invalid {field}")
            if field == "title" and not value.strip():
                raise ValueError("Title cannot be empty")
            if field == "plannedFor":
                from datetime import date
                date.fromisoformat(value)

    def history(self, *, child_id, assignment_id=None, after_id=0, limit=100):
        if not 1 <= limit <= 200:
            raise ValueError("History page limit must be 1–200")
        query = "SELECT * FROM history_events WHERE child_id=? AND id>?"
        parameters = [child_id, after_id]
        if assignment_id is not None:
            self.get_assignment(assignment_id, child_id=child_id)
            query += " AND assignment_id=?"
            parameters.append(assignment_id)
        query += " ORDER BY id LIMIT ?"
        parameters.append(limit)
        return [{**dict(row), "payload": json.loads(row["payload_json"])}
                for row in self._db.execute(query, parameters)]

    def subject_snapshots(self, *, child_id):
        return [json.loads(row[0]) for row in self._db.execute(
            "SELECT snapshot_json FROM subject_snapshots x JOIN source_scopes s ON s.id=x.scope_id "
            "WHERE s.child_id=? ORDER BY s.id, x.subject_id", (child_id,),
        )]

    def book_catalogue(self, *, child_id):
        return [dict(row) for row in self._db.execute(
            "SELECT b.* FROM book_metadata b JOIN source_scopes s ON s.id=b.scope_id "
            "WHERE s.child_id=? ORDER BY b.title", (child_id,),
        )]

    def backup(self, destination):
        destination = Path(destination)
        temporary = destination.with_name(destination.name + ".tmp-" + str(uuid4()))
        if destination.exists():
            raise FileExistsError("Backup target already exists")
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
            with closing(sqlite3.connect(temporary)) as backup:
                self._db.backup(backup)
                if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or \
                        backup.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise StorageError("Backup verification failed")
            os.chmod(temporary, 0o600)
            # Atomic publication without replacing a destination created meanwhile.
            os.link(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return str(destination)
