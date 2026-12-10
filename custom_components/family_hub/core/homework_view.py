"""Project imported homework into a read-only planning view."""

from datetime import datetime, time, timedelta
import json
from zoneinfo import ZoneInfo


def homework_view(child, now, *, workload_count=4, workload_days=4):
    """Apply trial calendar-day rules using the child's local time."""
    local_now = now.astimezone(ZoneInfo(child["time_zone"]))
    today = local_now.date()
    view = {key: [] for key in ("toDo", "completed", "needsCheck", "optional", "closedUncompleted")}
    urgent = []
    tomorrow = []
    upcoming = []
    for assignment in child["assignments"]:
        task = assignment["effective"]
        system = json.loads(task["sourceKey"])[0]
        due = task["publishedDue"]
        finish = None
        if due:
            zone = ZoneInfo(due["timeZone"])
            deadline = datetime.fromisoformat(due["at"]).astimezone(zone) if due["at"] else None
            day = deadline.date() if deadline else datetime.fromisoformat(due["date"]).date()
            # Trial assumption: a school-morning deadline needs the prior evening.
            if system == "edulink" or (deadline and deadline.time() < time(9)):
                day -= timedelta(days=1)
                deadline = None
            finish = {"date": day.isoformat(), "at": deadline.isoformat() if deadline else None,
                      "timeZone": due["timeZone"]}
        item = {"id": assignment["id"], "source": system, "title": task["title"],
                "subject": task["subject"], "workTypes": task["workTypes"],
                "publishedDue": due, "finishBy": finish}
        completion = task["completion"]["value"]
        observation = assignment["observation"]
        if completion == "complete":
            group, reason = "completed", "source_complete"
        elif task.get("recoveryDecision") == "not_required":
            group, reason = "closedUncompleted", "parent_resolved"
        elif task.get("obligation") == "optional":
            group, reason = "optional", "optional_work"
        elif (completion == "unknown" or not observation["presentInLatestBatch"]
              or not observation.get("sourceConfigured", True)
              or observation["health"]["status"] in ("stale", "unavailable")):
            group, reason = "needsCheck", "source_needs_review"
        elif task["sourceScope"] == "calendar_only" or not finish:
            group, reason = "needsCheck", "confirm_remaining_work"
        else:
            group, reason = "toDo", "upcoming_work"
            days = (day - now.astimezone(zone).date()).days
            if days <= 0:
                urgent.append(item["id"])
                reason = "finish_due_or_passed"
            elif days == 1:
                tomorrow.append(item["id"])
                reason = "finish_tomorrow"
            if 0 <= (day - today).days <= workload_days:
                upcoming.append(item["id"])
        view[group].append({**item, "reason": reason})

    view["toDo"].sort(key=lambda item: (
        item["finishBy"]["date"], item["finishBy"]["at"] is None,
        item["finishBy"]["at"] or "", item["id"],
    ))
    if urgent:
        status, reason, ids = "red", "finish_due_or_passed", urgent
    elif tomorrow:
        status, reason, ids = "amber", "finish_tomorrow", tomorrow
    elif len(upcoming) >= workload_count:
        status, reason, ids = "amber", "upcoming_workload", upcoming
    else:
        status, reason, ids = "check_needed", "parent_review_or_coverage", []
    view["signal"] = {"status": status, "reason": reason, "assignmentIds": ids}
    return view
