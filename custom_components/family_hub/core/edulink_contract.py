"""Check an EduLink to-do response and demonstrate safe subject enrichment.

This is an offline source-contract/mapping check, not a running HA adapter.
The caller explicitly supplies the to-do entity and its same-child sensor rows.
"""

from collections import Counter
from datetime import date
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker, ValidationError


ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "contracts/edulink-todo-v1.schema.json").read_text())
Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


def split_summary(summary):
    """Parse the inspected upstream format, preserving colons in the activity."""
    subject, separator, title = summary.partition(": ")
    if not separator or not subject.strip() or not title.strip():
        return None, summary
    return subject.strip(), title.strip()


def map_items(response, *, todo_entity, attribute_rows=()):
    VALIDATOR.validate(response)
    items = response[todo_entity]["items"]
    uids = [item["uid"] for item in items]
    if len(set(uids)) != len(uids):
        raise ValueError("Duplicate to-do UID in one source scope")
    open_keys = Counter(
        (item["summary"], item.get("due"))
        for item in items
        if item["status"] == "needs_action"
    )
    attributes = {}
    for row in attribute_rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("subject", "activity", "due")):
            continue
        key = (f"{row['subject']}: {row['activity']}", row["due"])
        attributes.setdefault(key, []).append(row)
    results = []
    for item in items:
        if item.get("due"):
            date.fromisoformat(item["due"])
        subject, title = split_summary(item["summary"])
        basis = "formatted_todo_summary" if subject is not None else "unresolved"
        key = (item["summary"], item.get("due"))
        matches = attributes.get(key, [])
        if item["status"] == "needs_action" and len(matches) == 1 and open_keys[key] == 1:
            subject, title = matches[0]["subject"], matches[0]["activity"]
            basis = "structured_sensor_attribute"
        results.append({
            "source": "edulink",
            "sourceEntity": todo_entity,
            "sourceUid": item["uid"],
            "sourceSummary": item["summary"],
            "sourceSubject": subject,
            "title": title,
            "subjectBasis": basis,
            "sourceCompletion": "complete" if item["status"] == "completed" else "incomplete",
            "completionBasis": "source_todo_flag_not_independent_verification",
            "actualCompletedAt": None,
            "completionActor": None,
            "publishedDueDate": item.get("due"),
            "description": item.get("description"),
            "sourceObservedAt": None,
        })
    return results


