from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from custom_components.family_hub.core.adapters import source_key
from custom_components.family_hub.core.store import HomeworkStore, RevisionConflict, StorageError


FIXTURES = Path(__file__).parent / "fixtures"
CHILD = "child-example"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def later(envelope):
    result = deepcopy(envelope)
    result["readAt"] = "2026-12-10T17:10:00Z"
    if result["sourceObservedAt"] is not None:
        result["sourceObservedAt"] = "2026-12-10T16:00:00Z"
    result["sourceRevision"] = "later-opaque-revision"
    return result


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="family-hub-store-")
        self.path = Path(self.directory.name) / "homework.sqlite3"
        self.store = HomeworkStore(self.path, instance_id="instance-test", create=True)
        self.store.register_child(CHILD, "Example Student")
        self.sparx = fixture("sparx-import-v1.json")
        self.edulink = fixture("edulink-import-v1.json")

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def assignments(self):
        return self.store.list_assignments(child_id=CHILD)

    def history(self):
        return self.store.history(child_id=CHILD, limit=200)

    def by_key(self, key):
        return next(a for a in self.assignments() if a["source"]["sourceKey"] == key)

    def test_repeated_import_retains_ids_revisions_and_one_initial_history(self):
        self.assertEqual(self.store.import_envelope(self.sparx)["created"], 3)
        initial = self.assignments()
        events = self.history()
        self.assertEqual(self.store.import_envelope(self.sparx)["unchanged"], 3)
        self.assertEqual(self.assignments(), initial)
        self.assertEqual(self.history(), events)

    def test_real_database_restart_retains_family_additions_and_history(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"title": "Our title", "size": "large", "note": "Ask for help"},
            actor_id="parent-example", expected_revision=assignment["revision"])
        before = self.assignments()
        history = self.history()
        self.store.close()
        self.store = HomeworkStore(self.path, instance_id="instance-test")
        self.store.import_envelope(self.edulink)
        self.assertEqual(self.assignments(), before)
        self.assertEqual(self.history(), history)

    def test_source_edit_preserves_family_override_and_original_identity(self):
        self.store.import_envelope(self.edulink)
        key = self.edulink["records"][0]["sourceKey"]
        assignment = self.by_key(key)
        self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"title": "Family title", "size": "large", "obligation": "optional"},
            actor_id="parent-example", expected_revision=assignment["revision"])
        update = later(self.edulink)
        update["records"][0]["title"] = "Teacher edited the title"
        self.store.import_envelope(update)
        current = self.by_key(key)
        self.assertEqual(current["id"], assignment["id"])
        self.assertEqual(current["source"]["title"], "Teacher edited the title")
        self.assertEqual(current["effective"]["title"], "Family title")
        self.assertEqual(current["effective"]["size"], "large")
        self.assertEqual(current["effective"]["obligation"], "optional")

    def test_clear_override_restores_latest_source_value(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        changed = self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"title": "Family title"}, actor_id="parent", expected_revision=1)
        cleared = self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"title": None}, actor_id="parent", expected_revision=changed["revision"])
        self.assertEqual(cleared["effective"]["title"], cleared["source"]["title"])
        self.assertEqual(cleared["family"], {})

    def test_same_family_change_is_not_another_revision_or_event(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        first = self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"note": "Remember the booklet"}, actor_id="parent", expected_revision=1)
        events = self.history()
        second = self.store.set_family_additions(assignment["id"], child_id=CHILD,
            changes={"note": "Remember the booklet"}, actor_id="parent", expected_revision=first["revision"])
        self.assertEqual(first, second)
        self.assertEqual(events, self.history())

    def test_conflicting_family_revision_is_rejected(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        with self.assertRaises(RevisionConflict):
            self.store.set_family_additions(assignment["id"], child_id=CHILD,
                changes={"note": "Stale edit"}, actor_id="parent", expected_revision=0)
        self.assertEqual(self.by_key(assignment["source"]["sourceKey"])["family"], {})

    def test_progress_change_and_regression_are_retained_without_poll_noise(self):
        self.store.import_envelope(self.sparx)
        update = later(self.sparx)
        update["records"][2]["progress"].update(reportedPercent=60, displayPercent=60)
        self.assertEqual(self.store.import_envelope(update)["changed"], 1)
        self.store.import_envelope(update)
        regression = later(update)
        regression.update(readAt="2026-12-10T18:10:00Z", sourceObservedAt="2026-12-10T18:00:00Z")
        regression["records"][2]["progress"].update(reportedPercent=40, displayPercent=40)
        self.store.import_envelope(regression)
        events = [e for e in self.history() if e["kind"] == "source_facts_changed"]
        self.assertEqual([e["payload"]["facts"]["progress"]["reportedPercent"] for e in events], [60, 40])

    def test_older_source_snapshot_cannot_reopen_or_regress_progress(self):
        newer = later(self.sparx)
        newer["records"][2]["progress"].update(reportedPercent=100, displayPercent=100)
        newer["records"][2]["completion"]["value"] = "complete"
        self.store.import_envelope(newer)
        before = self.assignments()
        old = deepcopy(self.sparx)
        old["readAt"] = "2026-12-10T19:00:00Z"  # A recent read of an older cache.
        result = self.store.import_envelope(old)
        self.assertTrue(result["ignored"])
        self.assertEqual(self.assignments(), before)

    def test_same_observation_conflicting_facts_are_quarantined(self):
        self.store.import_envelope(self.sparx)
        update = deepcopy(self.sparx)
        update["readAt"] = "2026-12-10T17:10:00Z"
        update["records"][2]["progress"].update(reportedPercent=60, displayPercent=60)
        result = self.store.import_envelope(update)
        self.assertEqual(result["quarantined"], 1)
        self.assertEqual(self.by_key(update["records"][2]["sourceKey"])["source"]["progress"]["reportedPercent"], 40)

    def test_revision_and_clock_status_changes_do_not_create_progress_history(self):
        self.store.import_envelope(self.sparx)
        events = self.history()
        update = deepcopy(self.sparx)
        update["sourceRevision"] = "local-time-transition-not-a-source-fetch"
        update["records"][0]["sourceStatus"] = "overdue"
        self.store.import_envelope(update)
        self.assertEqual(self.history(), events)

    def test_missing_source_clock_preserves_facts_but_records_unavailable_health(self):
        self.store.import_envelope(self.sparx)
        update = deepcopy(self.sparx)
        update.update(readAt="2026-12-10T17:10:00Z", sourceObservedAt=None)
        update["health"] = {"status": "unavailable", "declaredStatus": "unavailable"}
        update["records"][0]["title"] = "Untrusted cached replacement"
        result = self.store.import_envelope(update)
        self.assertEqual(result["quarantined"], 3)
        current = self.by_key(update["records"][0]["sourceKey"])
        self.assertNotEqual(current["source"]["title"], "Untrusted cached replacement")
        self.assertEqual(current["observation"]["health"]["status"], "unavailable")

    def test_empty_feed_preserves_work_and_disables_write_capability(self):
        self.store.import_envelope(self.edulink)
        update = later(self.edulink)
        update["records"] = []
        self.store.import_envelope(update)
        self.assertEqual(len(self.assignments()), 19)
        self.assertTrue(all(not a["observation"]["presentInLatestBatch"] for a in self.assignments()))
        self.assertTrue(all(not a["effective"]["supportsCompletionWrite"] for a in self.assignments()))
        self.assertEqual(sum(a["source"]["completion"]["value"] == "incomplete" for a in self.assignments()), 3)

    def test_past_transition_does_not_erase_saved_description_or_teacher(self):
        self.store.import_envelope(self.edulink)
        update = later(self.edulink)
        record = update["records"][0]
        record.update(sourceScope="calendar_only", supportsCompletionWrite=False, teacher=None)
        record["description"] = {"text": None, "coverage": "missing", "basis": "calendar_body"}
        before = self.by_key(record["sourceKey"])
        self.store.import_envelope(update)
        after = self.by_key(record["sourceKey"])
        self.assertEqual(after["source"]["description"], before["source"]["description"])
        self.assertEqual(after["source"]["teacherId"], before["source"]["teacherId"])
        self.assertFalse(after["effective"]["supportsCompletionWrite"])

    def test_book_catalogue_deduplicates_current_recent_and_preserves_description(self):
        self.store.import_envelope(self.sparx)
        books = self.store.book_catalogue(child_id=CHILD)
        self.assertEqual(len(books), 3)
        adventure = next(b for b in books if b["title"] == "Example Adventure")
        self.assertIsNotNone(adventure["description"])
        update = later(self.sparx)
        reader = update["subjectSnapshots"][1]
        reader["currentBook"]["description"] = None
        reader["currentBook"]["progress_percent"] = 75
        self.store.import_envelope(update)
        current = next(b for b in self.store.book_catalogue(child_id=CHILD) if b["id"] == adventure["id"])
        self.assertEqual(current["description"], adventure["description"])
        self.assertNotIn("completedAt", current)

    def test_recognition_and_book_observations_survive_assignment_rollover(self):
        self.store.import_envelope(self.sparx)
        update = later(self.sparx)
        update["records"] = []
        update["subjectSnapshots"][1]["recognition"]["total_srp"] = 9900
        self.store.import_envelope(update)
        snapshots = self.store.subject_snapshots(child_id=CHILD)
        reader = next(s for s in snapshots if s["sourceSubjectId"] == "reader")
        self.assertEqual(reader["recognition"]["total_srp"], 9900)
        self.assertTrue(reader["recognition"]["star_streak"]["at_least"])
        self.assertEqual(len(self.assignments()), 3)

    def test_canonical_ids_are_distinct_from_source_keys(self):
        self.store.import_envelope(self.sparx)
        for assignment in self.assignments():
            self.assertNotEqual(assignment["id"], assignment["source"]["sourceKey"])
        reader = self.by_key(self.sparx["records"][1]["sourceKey"])
        self.assertEqual(reader["source"]["identityConfidence"], "low")

    def test_unusable_identity_is_deduplicated_in_quarantine(self):
        update = deepcopy(self.sparx)
        update["records"][0]["sourceIdentity"].update(assignmentId=None, nativeAssignmentId=None,
                                                       basis="unknown", confidence="unknown")
        update["records"][0]["sourceKey"] = None
        self.assertEqual(self.store.import_envelope(update)["quarantined"], 1)
        self.assertEqual(self.store.import_envelope(update)["quarantined"], 1)
        self.assertEqual(len(self.assignments()), 2)
        self.assertEqual(self.store._db.execute("SELECT count(*) FROM quarantine").fetchone()[0], 1)

    def test_batch_failure_rolls_back_assignments_history_and_subjects(self):
        self.store._db.execute("CREATE TRIGGER injected_failure BEFORE INSERT ON subject_snapshots "
                               "BEGIN SELECT RAISE(ABORT, 'injected write failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.import_envelope(self.sparx)
        self.assertEqual(self.assignments(), [])
        self.assertEqual(self.history(), [])
        self.assertEqual(self.store._db.execute("SELECT count(*) FROM source_scopes").fetchone()[0], 0)

    def test_unregistered_or_reassigned_child_is_rejected(self):
        self.store.import_envelope(self.sparx)
        update = later(self.sparx)
        update["binding"]["childId"] = "child-other"
        for record in update["records"]:
            record["sourceKey"] = source_key(update["binding"], record["sourceIdentity"]["subjectScope"],
                                              record["sourceIdentity"]["assignmentId"])
        with self.assertRaisesRegex(ValueError, "Register the child"):
            self.store.import_envelope(update)
        self.store.register_child("child-other", "Other Child")
        with self.assertRaisesRegex(ValueError, "reassigned"):
            self.store.import_envelope(update)

    def test_child_scoped_reads_and_family_changes_do_not_leak(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        self.assertEqual(self.store.list_assignments(child_id="child-other"), [])
        with self.assertRaises(KeyError):
            self.store.get_assignment(assignment["id"], child_id="child-other")
        with self.assertRaises(KeyError):
            self.store.set_family_additions(assignment["id"], child_id="child-other", changes={"note":"x"},
                                            actor_id="parent", expected_revision=1)

    def test_parent_confirmation_cannot_apply_to_sparx(self):
        self.store.import_envelope(self.sparx)
        assignment = self.assignments()[0]
        with self.assertRaisesRegex(ValueError, "source-managed"):
            self.store.set_family_additions(assignment["id"], child_id=CHILD,
                changes={"requiresParentConfirmation":True}, actor_id="parent", expected_revision=1)

    def test_family_additions_cannot_manually_override_source_completion(self):
        self.store.import_envelope(self.edulink)
        assignment = self.assignments()[0]
        with self.assertRaisesRegex(ValueError, "source-owned"):
            self.store.set_family_additions(assignment["id"], child_id=CHILD,
                changes={"completion":"complete"}, actor_id="parent", expected_revision=1)

    def test_backup_is_consistent_reopenable_and_does_not_overwrite_existing_file(self):
        self.store.import_envelope(self.sparx)
        backup = Path(self.directory.name) / "snapshot.sqlite3"
        self.store.backup(backup)
        with self.assertRaises(FileExistsError):
            self.store.backup(backup)
        restored = HomeworkStore(backup, instance_id="instance-test")
        try:
            self.assertEqual(restored.list_assignments(child_id=CHILD), self.assignments())
        finally:
            restored.close()

    def test_missing_database_and_wrong_identity_fail_without_reset(self):
        missing = Path(self.directory.name) / "missing.sqlite3"
        with self.assertRaises(StorageError):
            HomeworkStore(missing, instance_id="instance-test")
        self.assertFalse(missing.exists())
        with self.assertRaisesRegex(StorageError, "another Family Hub"):
            HomeworkStore(self.path, instance_id="wrong-instance")

    def test_corrupt_or_future_schema_is_preserved_and_rejected(self):
        corrupt = Path(self.directory.name) / "corrupt.sqlite3"
        corrupt.write_bytes(b"not a database")
        with self.assertRaises(StorageError):
            HomeworkStore(corrupt, instance_id="instance-test", create=True)
        self.assertEqual(corrupt.read_bytes(), b"not a database")
        self.store._db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(StorageError, "Unsupported storage"):
            HomeworkStore(self.path, instance_id="instance-test", create=True)
        self.assertEqual(self.store._db.execute("PRAGMA user_version").fetchone()[0], 99)

    def test_read_failure_is_deduplicated_and_recovery_retains_assignment_identity(self):
        self.store.import_envelope(self.edulink)
        assignment = self.by_key(self.edulink["records"][0]["sourceKey"])
        self.store.record_source_failure(binding=self.edulink["binding"],
            read_at="2026-12-10T17:01:00Z", code="source_unavailable")
        self.store.record_source_failure(binding=self.edulink["binding"],
            read_at="2026-12-10T17:02:00Z", code="source_unavailable")
        failed = self.by_key(self.edulink["records"][0]["sourceKey"])
        self.assertEqual(failed["id"], assignment["id"])
        self.assertFalse(failed["effective"]["supportsCompletionWrite"])
        self.assertEqual(len([e for e in self.history() if e["kind"] == "source_read_failed"]), 1)
        self.store.import_envelope(later(self.edulink))
        recovered = self.by_key(self.edulink["records"][0]["sourceKey"])
        self.assertEqual(recovered["id"], assignment["id"])
        self.assertTrue(recovered["effective"]["supportsCompletionWrite"])

    def test_older_failure_does_not_replace_successful_source_status(self):
        self.store.import_envelope(self.sparx)
        self.store.record_source_failure(binding=self.sparx["binding"],
            read_at="2026-12-10T16:59:00Z", code="source_unavailable")
        assignment = self.by_key(self.sparx["records"][0]["sourceKey"])
        self.assertEqual(assignment["observation"]["health"]["status"], "fresh")

    def test_import_source_validates_without_retaining_invalid_school_data_in_error(self):
        snapshot = fixture("sparx-snapshot-v1.json")
        snapshot.update(schema_version=99, child="PRIVATE CHILD DATA")
        with self.assertRaisesRegex(ValueError, "^invalid_source_data$"):
            self.store.import_source(snapshot,binding=self.sparx["binding"],read_at=self.sparx["readAt"])
        self.assertEqual(self.assignments(), [])


if __name__ == "__main__":
    unittest.main()
