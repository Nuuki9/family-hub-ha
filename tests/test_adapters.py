"""Meaningful boundary checks for the offline adapter/core interface."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from jsonschema import ValidationError

from custom_components.family_hub.core.adapters import (
    adapt_edulink, adapt_sparx, calendar_suffix, source_key, validate_import,
)


ROOT = Path(__file__).resolve().parents[1]
CLOCK = "2026-12-10T17:00:00+00:00"
RANGE = {"start": "2026-11-10T00:00:00Z", "end": "2027-01-10T00:00:00Z"}


def load_example(name):
    return json.loads((ROOT / "tests/fixtures" / name).read_text())


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.todo = load_example("edulink-todo-v1.json")
        self.calendar = load_example("edulink-calendar-v1.json")
        self.edu_binding = load_example("edulink-binding-v1.json")
        self.sparx = load_example("sparx-snapshot-v1.json")
        self.sparx_binding = load_example("sparx-binding-v1.json")

    def edulink(self, **options):
        arguments = dict(
            binding=self.edu_binding, read_at=CLOCK, todo_entity="todo.child_example_homework",
            calendar_response=self.calendar, calendar_entity="calendar.child_example_homework",
            calendar_range=RANGE, calendar_show_submitted=True,
        )
        arguments.update(options)
        return adapt_edulink(self.todo, **arguments)

    def sparx_import(self, **options):
        arguments = dict(binding=self.sparx_binding, read_at=CLOCK)
        arguments.update(options)
        return adapt_sparx(self.sparx, **arguments)

    def reader(self):
        return self.sparx["subjects"][1]["assignments"][0]

    def codes(self, result):
        return {issue["code"] for issue in result["issues"]}

    def test_current_and_past_calendar_link_without_duplicates(self):
        result = self.edulink()
        self.assertEqual(len(result["records"]), 19)
        self.assertEqual(sum(r["supportsCompletionWrite"] for r in result["records"]), 5)
        self.assertEqual(sum(r["completion"]["value"] == "complete" for r in result["records"]), 16)
        self.assertTrue(all(r["teacher"] is not None for r in result["records"]))

    def test_todo_only_keeps_current_records_and_unknown_coverage(self):
        result = self.edulink(calendar_response=None)
        self.assertEqual(len(result["records"]), 5)
        self.assertEqual(result["health"]["status"], "unknown")
        self.assertIsNone(result["sourceObservedAt"])
        self.assertIn("older_catch_up_unknown", self.codes(result))

    def test_identity_scoped_by_child_connection_learner_subject(self):
        baseline = source_key(self.sparx_binding, "maths", "0001")
        for field in ("connectionId", "childId", "learnerId"):
            other = {**self.sparx_binding, field: "other"}
            self.assertNotEqual(baseline, source_key(other, "maths", "0001"))
        self.assertNotEqual(baseline, source_key(self.sparx_binding, "science", "0001"))
        self.assertNotEqual(baseline, source_key(self.sparx_binding, "maths", "1"))

    def test_same_title_does_not_merge_distinct_uids(self):
        item = deepcopy(self.todo["todo.child_example_homework"]["items"][0])
        item["uid"] = "distinct-id"
        self.todo["todo.child_example_homework"]["items"].append(item)
        self.assertEqual(len(self.edulink()["records"]), 20)

    def test_wrong_learner_calendar_rejected(self):
        self.calendar["events"][0]["uid"] = "other_" + self.calendar["events"][0]["uid"]
        with self.assertRaisesRegex(ValueError, "configured learner"):
            self.edulink()

    def test_wrong_calendar_entity_rejected(self):
        self.calendar["entity_id"] = "calendar.someone_else"
        with self.assertRaisesRegex(ValueError, "calendar entity"):
            self.edulink()

    def test_duplicate_calendar_uid_rejected(self):
        self.calendar["events"].append(deepcopy(self.calendar["events"][0]))
        with self.assertRaisesRegex(ValueError, "Duplicate calendar"):
            self.edulink()

    def test_date_or_state_conflict_retains_todo_and_both_observations(self):
        event = self.calendar["events"][0]
        event["start"]["date"] = "2026-12-12"
        event["end"]["date"] = "2026-12-13"
        event["description"] = "Changed instructions\nSet by Teacher Z\nNot submitted"
        result = self.edulink()
        record = result["records"][0]
        self.assertEqual(record["publishedDue"]["date"], "2026-12-10")
        self.assertEqual(record["completion"]["value"], "complete")
        self.assertIn("three tasks", record["description"]["text"])
        self.assertEqual(record["evidence"]["calendarEvent"]["description"], event["description"])
        self.assertIn("todo_calendar_conflict", self.codes(result))

    def test_calendar_null_status_does_not_override_submission_text(self):
        result = self.edulink()
        self.assertIsNone(result["records"][5]["evidence"]["calendarEvent"]["status"])
        self.assertEqual(result["records"][5]["completion"]["value"], "complete")

    def test_past_unsubmitted_is_review_not_write_or_false_completion(self):
        result = self.edulink()
        record = result["records"][6]
        self.assertEqual(record["sourceScope"], "calendar_only")
        self.assertEqual(record["completion"]["value"], "incomplete")
        self.assertFalse(record["supportsCompletionWrite"])
        self.assertTrue(any(i["sourceKey"] == record["sourceKey"] and
                            i["code"] == "calendar_only_recovery_needs_review" for i in result["issues"]))
        self.assertNotIn("recoveryAvailability", record)

    def test_unknown_calendar_status_does_not_guess_completion(self):
        self.calendar["events"][5]["description"] = "Set by Teacher F\nUnexpected label"
        result = self.edulink()
        record = result["records"][5]
        self.assertEqual(record["completion"]["value"], "unknown")
        self.assertIsNone(record["teacher"])
        self.assertIsNone(record["description"]["text"])
        self.assertIn("unrecognised_calendar_suffix", self.codes(result))

    def test_teacher_only_from_generated_suffix_not_signature(self):
        teacher, completion, body, recognised = calendar_suffix(
            "Instructions\nSet by a name within the instructions\nSigned Teacher B\nSet by Teacher A\nSubmitted"
        )
        self.assertEqual(teacher, "Teacher A")
        self.assertIn("Set by a name within the instructions", body)
        self.assertTrue(recognised)
        self.assertEqual(completion, "complete")

    def test_missing_historical_description_is_explicit(self):
        record = self.edulink()["records"][5]
        self.assertIsNone(record["description"]["text"])
        self.assertEqual(record["description"]["coverage"], "missing")
        self.assertNotIn("Set by", record["title"])

    def test_submitted_setting_unknown_means_partial_coverage(self):
        result = self.edulink(calendar_show_submitted=None)
        self.assertEqual(result["coverage"][-1]["status"], "partial")
        self.assertIn("calendar_completed_coverage_unknown_or_filtered", self.codes(result))

    def test_empty_calendar_does_not_complete_or_remove_current_work(self):
        self.calendar["events"] = []
        result = self.edulink()
        self.assertEqual(len(result["records"]), 5)
        self.assertEqual(sum(r["completion"]["value"] == "incomplete" for r in result["records"]), 2)
        self.assertIn("older_catch_up_unknown", self.codes(result))

    def test_calendar_range_end_is_exclusive(self):
        with self.assertRaisesRegex(ValueError, "outside requested window"):
            self.edulink(calendar_range={"start": "2026-11-10T00:00:00Z", "end": "2026-12-15T00:00:00Z"})

    def test_published_date_is_start_not_exclusive_end(self):
        self.assertEqual(self.edulink()["records"][0]["publishedDue"], {
            "date": "2026-12-10", "at": None, "timeZone": "Europe/London", "precision": "date",
        })

    def test_title_colon_preserved_and_unknown_subject_retained(self):
        result = self.edulink()
        self.assertEqual(result["records"][17]["title"], "Example booklet 4: Further tasks")
        self.todo["todo.child_example_homework"]["items"][0]["summary"] = "New School Subject: Task"
        result = self.edulink(calendar_response=None)
        self.assertIsNone(result["records"][0]["subject"]["id"])
        self.assertEqual(result["records"][0]["sourceSubject"]["name"], "New School Subject")
        self.assertIn("unmapped_subject", self.codes(result))

    def test_sparx_reader_maps_to_english_without_losing_source(self):
        result = self.sparx_import()
        reader = result["records"][1]
        self.assertEqual(reader["sourceSubject"]["id"], "reader")
        self.assertEqual(reader["subject"]["id"], "english")
        self.assertEqual(reader["workTypes"], ["reading"])
        self.assertEqual(reader["sourceIdentity"]["confidence"], "low")
        self.assertIn("provisional_identity", self.codes(result))

    def test_sparx_completion_and_overreading_stay_separate(self):
        self.reader().update(reported_percent=100, display_percent=212.3, display_basis="srp_ratio",
                             completion="complete", status="complete", reading_points={"earned":637,"target":300})
        reader = self.sparx_import()["records"][1]
        self.assertEqual(reader["completion"]["value"], "complete")
        self.assertEqual(reader["progress"]["displayPercent"], 212.3)
        self.assertEqual(reader["progress"]["reportedPercent"], 100)
        self.assertFalse(reader["supportsCompletionWrite"])

    def test_source_explicit_incomplete_wins_over_100_percent(self):
        self.reader().update(reported_percent=100, display_percent=100, completion="incomplete",
                             completion_basis="provider_status", status="due")
        self.assertEqual(self.sparx_import()["records"][1]["completion"]["value"], "incomplete")

    def test_unknown_completion_not_inferred_from_srp(self):
        self.reader().update(reported_percent=None, display_percent=None, display_basis=None,
                             completion=None, completion_basis=None, status="unknown",
                             reading_points={"earned":637,"target":300})
        self.assertEqual(self.sparx_import()["records"][1]["completion"]["value"], "unknown")

    def test_recognition_books_and_lower_bound_streak_preserved(self):
        subject = self.sparx_import()["subjectSnapshots"][1]
        self.assertTrue(subject["recognition"]["star_streak"]["at_least"])
        self.assertFalse(subject["recognition"]["star_observations"]["2026-12-17"]["final"])
        self.assertEqual(subject["currentBook"]["progress_percent"], 50)
        self.assertIsNotNone(subject["currentBook"]["description"])
        self.assertIsNone(subject["recentBooks"][0]["description"])
        self.assertNotIn("completedAt", subject["currentBook"])

    def test_freshness_expires_without_advancing_observation_time(self):
        result = self.sparx_import(read_at="2026-12-11T17:00:00Z")
        self.assertEqual(result["health"]["status"], "stale")
        self.assertEqual(result["sourceObservedAt"], self.sparx["observed_at"])

    def test_subject_unknown_and_older_catchup_unknown_remain_visible(self):
        self.sparx["subjects"][0]["data_status"] = "unknown"
        result = self.sparx_import()
        self.assertEqual(result["subjectSnapshots"][0]["dataStatus"], "unknown")
        self.assertTrue(all(c["status"] == "unknown" for c in result["coverage"] if c["scope"] == "older_catch_up"))

    def test_wrong_sparx_entry_rejected(self):
        self.sparx["config_entry_id"] = "somebody-elses-entry"
        with self.assertRaisesRegex(ValueError, "configured HA entry"):
            self.sparx_import()

    def test_unidentifiable_assignment_quarantinable_not_assigned_new_identity(self):
        self.reader().update(assignment_id=None, identity_basis="unknown", identity_confidence="unknown")
        result = self.sparx_import()
        self.assertIsNone(result["records"][1]["sourceKey"])
        self.assertIn("unusable_identity", self.codes(result))

    def test_repeated_import_is_deterministic_and_does_not_mutate_source(self):
        before = deepcopy((self.todo, self.calendar, self.sparx))
        self.assertEqual(self.edulink(), self.edulink())
        self.assertEqual(self.sparx_import(), self.sparx_import())
        self.assertEqual((self.todo, self.calendar, self.sparx), before)

    def test_no_fabricated_completion_times_actor_or_planning(self):
        for result in (self.edulink(), self.sparx_import()):
            for record in result["records"]:
                self.assertIsNone(record["completion"]["actualCompletedAt"])
                self.assertIsNone(record["completion"]["actor"])
                self.assertNotIn("practicalDeadline", record)
                self.assertNotIn("id", record)

    def test_unknown_import_version_rejected(self):
        result = self.edulink()
        result["schemaVersion"] = 2
        with self.assertRaises(ValidationError):
            validate_import(result)

    def test_import_validation_rejects_display_based_false_completion(self):
        result = self.sparx_import()
        result["records"][1]["completion"]["value"] = "complete"
        result["records"][1]["progress"]["displayPercent"] = 100
        with self.assertRaisesRegex(ValueError, "reported percentage"):
            validate_import(result)

    def test_import_validation_requires_source_time_for_freshness(self):
        result = self.edulink()
        result["health"]["status"] = "fresh"
        with self.assertRaisesRegex(ValueError, "source observation time"):
            validate_import(result)


if __name__ == "__main__":
    unittest.main()
