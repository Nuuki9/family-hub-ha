"""Validate Sparx source snapshots, not a running HA integration.

Run with a JSON snapshot path, or --self-test for contract boundary cases.
Requires the development dependency in requirements-design.txt.
"""

from datetime import datetime, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator, FormatChecker, ValidationError


ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "contracts/sparx-snapshot-v1.schema.json").read_text())
Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.tzinfo is not None, "Timestamp requires timezone")
    return parsed


def validate(snapshot):
    VALIDATOR.validate(snapshot)
    seen_subjects = set()
    if snapshot["observed_at"]:
        instant(snapshot["observed_at"])
    if snapshot["data_status"] == "fresh":
        require(snapshot["observed_at"] is not None, "Fresh snapshot needs observation time")
        require(snapshot["snapshot_revision"] is not None, "Fresh snapshot needs revision")
    for subject in snapshot["subjects"]:
        key = subject["subject_id"]
        require(key not in seen_subjects, "Duplicate subject")
        seen_subjects.add(key)
        seen_assignments = set()
        coverage = subject["coverage"]["current"]
        if coverage == "no_current_homework":
            require(not subject["assignments"], "No-current scope contains an assignment")
        if coverage == "observed":
            require(bool(subject["assignments"]), "Observed scope has no assignment records")
        for assignment in subject["assignments"]:
            identifier = assignment["assignment_id"]
            if identifier is not None:
                require(identifier not in seen_assignments, "Duplicate assignment in one source scope")
                seen_assignments.add(identifier)
            basis = assignment["identity_basis"]
            if basis == "provider":
                require(bool(assignment["native_assignment_id"]), "Provider identity needs native ID")
            if basis == "due_date":
                require(assignment["due_date"] is not None, "Date identity needs due date")
                require(assignment["identity_confidence"] != "high", "Date identity cannot be high confidence")
            reported = assignment["reported_percent"]
            completion = assignment["completion"]
            completion_basis = assignment["completion_basis"]
            if completion_basis == "reported_percent":
                require(reported is not None, "Percentage-based completion needs reported percentage")
                expected = "complete" if reported >= 100 else "incomplete"
                require(completion == expected, "Completion contradicts reported percentage")
            elif completion_basis == "provider_status":
                require(completion in ("complete", "incomplete"), "Provider status needs a known decision")
            else:
                require(completion is None and reported is None, "Unknown completion has unhandled source facts")
            if completion == "complete":
                require(assignment["status"] == "complete", "Completed work has an inconsistent status")
            elif completion is None:
                require(assignment["status"] == "unknown", "Unknown completion has an asserted status")
            else:
                require(assignment["status"] != "complete", "Incomplete work marked complete")
            expected_display = reported
            expected_basis = "reported_percent" if reported is not None else None
            points = assignment["reading_points"]
            if key == "reader" and reported is not None and reported >= 100 and points and points["target"] > 0:
                ratio = round(points["earned"] / points["target"] * 100, 1)
                if ratio > reported:
                    expected_display, expected_basis = ratio, "srp_ratio"
            require(assignment["display_percent"] == expected_display, "Display violates Reader/reporting contract")
            require(assignment["display_basis"] == expected_basis, "Display basis contradicts displayed value")
            zone = ZoneInfo(assignment["due_timezone"])
            if assignment["due_at"] is not None:
                due = instant(assignment["due_at"])
                require(assignment["due_precision"] == "time", "Timed deadline has wrong precision")
                require(due.astimezone(zone).date().isoformat() == assignment["due_date"], "Deadline local date mismatch")
            elif assignment["due_date"] is not None:
                require(assignment["due_precision"] == "date", "Date-only deadline has wrong precision")
            else:
                require(assignment["due_precision"] is None, "Unknown deadline has asserted precision")
        count = subject["observed_overdue_count"]
        if count is not None:
            require(count == sum(a["status"] == "overdue" for a in subject["assignments"]), "Observed overdue count mismatch")
    return snapshot


def freshness_as_of(snapshot, now):
    """A saved fresh flag is not a permanent freshness lease."""
    if not snapshot["observed_at"]:
        return "unknown"
    age = now - instant(snapshot["observed_at"])
    if age < timedelta(minutes=-5):
        return "unknown"
    if age >= timedelta(hours=24) or snapshot["data_status"] != "fresh":
        return "stale"
    return "fresh"


