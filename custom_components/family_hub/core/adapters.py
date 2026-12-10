"""Offline reference adapters for Family Hub import contract v1.

No HA connection, persistence, matching, policy evaluation or source writes.
Validate source fixtures, translate them, then validate the common envelope.
"""

from copy import deepcopy
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator, FormatChecker

from .edulink_contract import map_items, split_summary
from .sparx_contract import freshness_as_of, instant, validate as validate_sparx


ROOT = Path(__file__).resolve().parent.parent
IMPORT_SCHEMA = json.loads(
    (ROOT / "contracts/homework-import-v1.schema.json").read_text()
)
Draft202012Validator.check_schema(IMPORT_SCHEMA)
IMPORT_VALIDATOR = Draft202012Validator(IMPORT_SCHEMA, format_checker=FormatChecker())

SUBJECTS = {
    "Maths": ("maths", "Maths"),
    "Science": ("science", "Science"),
    "English": ("english", "English"),
    "Reader": ("english", "English"),
    "Spanish": ("spanish", "Spanish"),
    "Religious Education": ("religious_education", "Religious Education"),
    "History": ("history", "History"),
    "Design and Technology": ("design_and_technology", "Design and Technology"),
    "Art and Design / Art": ("art_and_design_art", "Art and Design / Art"),
    "Citizenship": ("citizenship", "Citizenship"),
    "Information and Communication Technology": (
        "information_and_communication_technology", "Information and Communication Technology"
    ),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def subject_for(label, aliases=None):
    mapping = SUBJECTS if aliases is None else aliases
    match = mapping.get(label)
    return {
        "id": match[0] if match else None,
        "name": match[1] if match else label,
        "basis": "configured_alias" if match else "unmapped_source_label",
    }


def source_key(binding, subject_scope, identifier):
    if identifier is None:
        return None
    # A JSON tuple avoids delimiter collisions. This is NOT a canonical assignment ID.
    return json.dumps(
        [binding[k] for k in ("system", "connectionId", "childId", "learnerId")]
        + [subject_scope, identifier],
        ensure_ascii=False, separators=(",", ":"),
    )


def envelope(binding, read_at):
    instant(read_at)
    require(set(binding) == {"system", "connectionId", "childId", "learnerId"},
            "Binding requires system, connectionId, childId and learnerId")
    require(all(isinstance(v, str) and v.strip() for v in binding.values()),
            "Binding identifiers must be nonempty strings")
    require(binding["system"] in ("sparx", "edulink"), "Unsupported source")
    return {
        "schemaVersion": 1,
        "binding": deepcopy(binding),
        "readAt": read_at,
        "sourceObservedAt": None,
        "sourceRevision": None,
        "health": {"status": "unknown", "declaredStatus": "unknown"},
        "coverage": [],
        "records": [],
        "subjectSnapshots": [],
        "issues": [],
    }


def issue(result, code, key=None):
    result["issues"].append({"code": code, "sourceKey": key})


def due_information(day, zone, at=None):
    ZoneInfo(zone)
    if day is None:
        require(at is None, "Timed deadline requires a local date")
        return None
    date.fromisoformat(day)
    if at is not None:
        require(instant(at).astimezone(ZoneInfo(zone)).date().isoformat() == day,
                "Deadline timestamp/local date mismatch")
    return {"date": day, "at": at, "timeZone": zone,
            "precision": "datetime" if at is not None else "date"}


def empty_record(binding, subject_scope, identifier, native_id, basis, confidence):
    return {
        "sourceKey": source_key(binding, subject_scope, identifier),
        "sourceIdentity": {
            "assignmentId": identifier, "nativeAssignmentId": native_id,
            "subjectScope": subject_scope, "basis": basis, "confidence": confidence,
        },
        "sourceScope": "current",
        "sourceSubject": {"id": None, "name": None},
        "subject": {"id": None, "name": None, "basis": "unmapped_source_label"},
        "title": None,
        "titleBasis": "unknown",
        "workTypes": [],
        "description": {"text": None, "coverage": "missing", "basis": "unknown"},
        "publishedDue": None,
        "completion": {"value": "unknown", "basis": "unknown",
                       "actualCompletedAt": None, "actor": None},
        "progress": None,
        "teacher": None,
        "supportsCompletionWrite": False,
        "completionTracking": "source",
        "sourceStatus": None,
        "evidence": {},
    }


def validate_import(result):
    IMPORT_VALIDATOR.validate(result)
    instant(result["readAt"])
    if result["sourceObservedAt"]:
        instant(result["sourceObservedAt"])
    if result["health"]["status"] == "fresh":
        require(result["sourceObservedAt"] is not None, "Fresh import needs a source observation time")
    keys = [r["sourceKey"] for r in result["records"] if r["sourceKey"] is not None]
    require(len(set(keys)) == len(keys), "Duplicate source record key")
    for record in result["records"]:
        identity = record["sourceIdentity"]
        expected = source_key(result["binding"], identity["subjectScope"], identity["assignmentId"])
        require(record["sourceKey"] == expected, "Source key does not match binding/identity")
        if identity["basis"] == "provider":
            require(identity["nativeAssignmentId"] is not None, "Provider identity needs native ID")
        if record["supportsCompletionWrite"]:
            require(result["binding"]["system"] == "edulink" and record["sourceScope"] == "current",
                    "Only current EduLink records support this completion interface")
        if record["publishedDue"]:
            due = record["publishedDue"]
            require(due_information(due["date"], due["timeZone"], due["at"]) == due,
                    "Inconsistent deadline precision")
        completion = record["completion"]
        if completion["basis"] == "reported_percent":
            reported = (record["progress"] or {}).get("reportedPercent")
            require(reported is not None, "Percentage completion needs reported progress")
            require(completion["value"] == ("complete" if reported >= 100 else "incomplete"),
                    "Completion contradicts source reported percentage")
        if completion["basis"] == "unknown":
            require(completion["value"] == "unknown", "Known completion needs an evidence basis")
    return result


def adapt_sparx(snapshot, *, binding, read_at, aliases=None):
    result = envelope(binding, read_at)
    require(binding["system"] == "sparx", "Wrong adapter binding")
    validate_sparx(snapshot)
    require(snapshot["config_entry_id"] == binding["connectionId"],
            "Snapshot does not belong to the configured HA entry")
    result["sourceObservedAt"] = snapshot["observed_at"]
    result["sourceRevision"] = snapshot["snapshot_revision"]
    declared = snapshot["data_status"]
    status = freshness_as_of(snapshot, instant(read_at))
    if declared == "unavailable":
        status = "unavailable"
    elif declared == "stale":
        status = "stale"
    elif declared == "unknown":
        status = "unknown"
    result["health"] = {"status": status, "declaredStatus": declared}
    if status != "fresh":
        issue(result, "source_not_fresh")
    for source_subject in snapshot["subjects"]:
        subject_id = source_subject["subject_id"]
        subject = subject_for(source_subject["subject_name"], aliases)
        # Reader mapping is a source-key rule, not a title guess.
        if subject_id == "reader":
            subject = {"id": "english", "name": "English", "basis": "sparx_reader_rule"}
        subject_snapshot = {
            "sourceSubjectId": subject_id,
            "sourceSubjectName": source_subject["subject_name"],
            "subject": subject,
            "dataStatus": source_subject["data_status"],
            "recognition": deepcopy(source_subject["recognition"]),
            "currentBook": deepcopy(source_subject["current_book"]),
            "recentBooks": deepcopy(source_subject["recent_books"]),
            "qualityWarnings": deepcopy(source_subject["quality_warnings"]),
            "observedOverdueCount": source_subject["observed_overdue_count"],
        }
        result["subjectSnapshots"].append(subject_snapshot)
        result["coverage"].append({
            "scope": "current", "sourceSubjectId": subject_id,
            "status": source_subject["coverage"]["current"],
            "range": None,
        })
        result["coverage"].append({"scope": "older_catch_up", "sourceSubjectId": subject_id,
                                   "status": "unknown", "range": None})
        issue(result, "older_catch_up_unknown")
        for assignment in source_subject["assignments"]:
            identifier = (assignment["native_assignment_id"] if assignment["identity_basis"] == "provider"
                          else assignment["assignment_id"])
            record = empty_record(binding, subject_id, identifier,
                                  assignment["native_assignment_id"], assignment["identity_basis"],
                                  assignment["identity_confidence"])
            record.update(
                sourceScope=assignment["role"],
                sourceSubject={"id": subject_id, "name": source_subject["subject_name"]},
                subject=subject,
                title=f"{subject['name'] or source_subject['subject_name']} homework",
                titleBasis="display_fallback",
                workTypes=["reading"] if subject_id == "reader" else [],
                publishedDue=due_information(assignment["due_date"], assignment["due_timezone"], assignment["due_at"]),
                sourceStatus=assignment["status"],
            )
            record["description"] = {
                "text": assignment["instructions"],
                "coverage": "present" if assignment["instructions"] else "missing",
                "basis": "sparx_instructions",
            }
            record["completion"].update(value=assignment["completion"] or "unknown",
                                          basis=assignment["completion_basis"] or "unknown")
            record["progress"] = {
                "reportedPercent": assignment["reported_percent"],
                "displayPercent": assignment["display_percent"],
                "displayBasis": assignment["display_basis"],
                "readingPoints": deepcopy(assignment["reading_points"]),
            }
            record["evidence"] = {"assignment": deepcopy(assignment),
                                  "subjectDataStatus": source_subject["data_status"]}
            if assignment["identity_basis"] != "provider":
                issue(result, "provisional_identity", record["sourceKey"])
            if identifier is None:
                issue(result, "unusable_identity", None)
            if subject["id"] is None:
                issue(result, "unmapped_subject", record["sourceKey"])
            result["records"].append(record)
    return validate_import(result)


def calendar_suffix(description):
    """Recognise only the generated trailing teacher/status lines.

    Keep the original description as evidence even when parsing succeeds.
    """
    if not isinstance(description, str):
        return None, "unknown", None, False
    lines = description.rstrip().splitlines()
    status = lines[-1] if lines and lines[-1] in ("Submitted", "Not submitted") else None
    if status is None:
        return None, "unknown", None, False
    teacher = None
    cut = len(lines) - 1
    if cut and lines[cut - 1].startswith("Set by ") and lines[cut - 1][7:].strip():
        teacher = lines[cut - 1][7:].strip()
        cut -= 1
    body = "\n".join(lines[:cut]).strip() or None
    completion = "complete" if status == "Submitted" else "incomplete"
    return teacher, completion, body, True


def adapt_edulink(todo_response, *, binding, read_at, todo_entity,
                  calendar_response=None, calendar_entity=None, calendar_range=None,
                  calendar_show_submitted=None, attribute_rows=(), time_zone="Europe/London",
                  aliases=None):
    result = envelope(binding, read_at)
    require(binding["system"] == "edulink", "Wrong adapter binding")
    ZoneInfo(time_zone)
    mapped = map_items(todo_response, todo_entity=todo_entity, attribute_rows=attribute_rows)
    result["coverage"] = [
        {"scope": "current", "sourceSubjectId": None, "status": "observed", "range": None},
        {"scope": "older_catch_up", "sourceSubjectId": None, "status": "unknown", "range": None},
    ]
    issue(result, "source_freshness_unknown")
    issue(result, "older_catch_up_unknown")
    records = {}
    for item in mapped:
        record = empty_record(binding, None, item["sourceUid"], item["sourceUid"], "provider", "high")
        record.update(
            sourceSubject={"id": None, "name": item["sourceSubject"]},
            subject=subject_for(item["sourceSubject"], aliases),
            title=item["title"], titleBasis=item["subjectBasis"],
            publishedDue=due_information(item["publishedDueDate"], time_zone),
            supportsCompletionWrite=True, completionTracking="manual",
            sourceStatus="completed" if item["sourceCompletion"] == "complete" else "needs_action",
        )
        record["description"] = {"text": item["description"],
                                 "coverage": "present" if item["description"] else "missing",
                                 "basis": "todo_description"}
        record["completion"].update(value=item["sourceCompletion"], basis="todo_flag")
        record["evidence"] = {"todoEntity": todo_entity, "todoSummary": item["sourceSummary"],
                              "todoUid": item["sourceUid"]}
        records[item["sourceUid"]] = record
    if calendar_response is not None:
        require(calendar_entity is not None and calendar_response.get("entity_id") == calendar_entity,
                "Unexpected calendar entity")
        require(calendar_range is not None and set(calendar_range) == {"start", "end"},
                "Calendar read requires explicit queried range")
        require(instant(calendar_range["start"]) < instant(calendar_range["end"]), "Invalid calendar range")
        require(calendar_show_submitted is None or type(calendar_show_submitted) is bool,
                "Calendar submitted setting must be true, false or unknown")
        result["coverage"].append({
            "scope": "calendar_window", "sourceSubjectId": None,
            "status": "observed" if calendar_show_submitted is True else "partial",
            "range": deepcopy(calendar_range),
        })
        if calendar_show_submitted is not True:
            issue(result, "calendar_completed_coverage_unknown_or_filtered")
        prefix = binding["learnerId"] + "_"
        seen = set()
        require(isinstance(calendar_response.get("events"), list), "Calendar events must be a list")
        for event in calendar_response["events"]:
            uid = event.get("uid")
            require(isinstance(uid, str) and uid.startswith(prefix) and len(uid) > len(prefix),
                    "Calendar UID does not belong to the configured learner")
            require(uid not in seen, "Duplicate calendar UID")
            seen.add(uid)
            native_id = uid[len(prefix):]
            require(isinstance(event.get("summary"), str), "Calendar summary must be a string")
            start = event.get("start", {}).get("date")
            end = event.get("end", {}).get("date")
            require(start is not None and end is not None, "Expected all-day EduLink calendar event")
            require(date.fromisoformat(end) == date.fromisoformat(start) + timedelta(days=1),
                    "Unexpected calendar all-day duration")
            event_start = datetime.combine(date.fromisoformat(start), time(), ZoneInfo(time_zone))
            event_end = datetime.combine(date.fromisoformat(end), time(), ZoneInfo(time_zone))
            require(event_end > instant(calendar_range["start"]) and
                    event_start < instant(calendar_range["end"]), "Event outside requested window")
            teacher, completion, body, recognised = calendar_suffix(event.get("description"))
            existing = native_id in records
            if existing:
                record = records[native_id]
                conflicts = (
                    record["evidence"]["todoSummary"] != event["summary"] or
                    (record["publishedDue"] or {}).get("date") != start or
                    (completion != "unknown" and completion != record["completion"]["value"])
                )
                if conflicts:
                    issue(result, "todo_calendar_conflict", record["sourceKey"])
            else:
                subject_name, title = split_summary(event["summary"])
                record = empty_record(binding, None, native_id, native_id, "provider", "high")
                record.update(
                    sourceScope="calendar_only",
                    sourceSubject={"id": None, "name": subject_name},
                    subject=subject_for(subject_name, aliases),
                    title=title, titleBasis="formatted_calendar_summary" if subject_name else "unresolved",
                    publishedDue=due_information(start, time_zone), completionTracking="manual",
                    sourceStatus="Submitted" if completion == "complete" else
                                 "Not submitted" if completion == "incomplete" else None,
                )
                record["completion"].update(value=completion,
                                              basis="calendar_suffix" if recognised else "unknown")
                record["description"] = {"text": body, "coverage": "present" if body else "missing",
                                         "basis": "calendar_body" if recognised else "unknown"}
                if completion != "complete":
                    issue(result, "calendar_only_recovery_needs_review", record["sourceKey"])
                records[native_id] = record
            if teacher:
                record["teacher"] = {"name": teacher, "nativeId": None, "basis": "calendar_suffix"}
            if not recognised:
                issue(result, "unrecognised_calendar_suffix", record["sourceKey"])
            record["evidence"].update(calendarEntity=calendar_entity, calendarUid=uid,
                                      calendarEvent=deepcopy(event))
    for record in records.values():
        if record["subject"]["id"] is None:
            issue(result, "unmapped_subject", record["sourceKey"])
        result["records"].append(record)
    return validate_import(result)


