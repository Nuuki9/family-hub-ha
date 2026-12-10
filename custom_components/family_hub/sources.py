"""Read existing HA source interfaces; never access their private caches."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from homeassistant.components.calendar import CalendarEntity
from homeassistant.components.calendar.const import DATA_COMPONENT as CALENDAR_COMPONENT
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import device_registry as dr, entity_registry as er


class SourceError(ValueError):
    """A safe error code, without provider responses or schoolwork in logs."""


def selected_reference(hass, entity_id, domain, platform):
    registered = er.async_get(hass).async_get(entity_id)
    if (registered is None or registered.domain != domain or registered.platform != platform
            or not registered.config_entry_id or not registered.device_id):
        raise SourceError("invalid_source_entity")
    entry = hass.config_entries.async_get_entry(registered.config_entry_id)
    if entry is None or entry.domain != platform:
        raise SourceError("invalid_source_entry")
    return {"registry_id": registered.id, "entry_id": entry.entry_id, "device_id": registered.device_id}


def resolve_reference(hass, reference, domain, platform):
    registered = er.async_get(hass).async_get(reference["registry_id"])
    if (registered is None or registered.domain != domain or registered.platform != platform
            or registered.config_entry_id != reference["entry_id"]
            or registered.device_id != reference["device_id"]):
        raise SourceError("source_binding_changed")
    return registered.entity_id


def require_available(hass, entity_id):
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        raise SourceError("source_unavailable")
    return state


def child_settings(hass, values, *, child_id):
    name = values.get("child_name", "").strip()
    if not name:
        raise SourceError("child_name_required")
    zone = values.get("time_zone", hass.config.time_zone)
    try:
        ZoneInfo(zone)
    except (ValueError, KeyError):
        raise SourceError("invalid_time_zone") from None
    sources = []
    if selected := values.get("sparx_status_entity"):
        reference = selected_reference(hass, selected, "sensor", "sparx_parent")
        state = hass.states.get(selected)
        if (state is None or state.attributes.get("data_role") != "homework_snapshot"
                or state.attributes.get("schema_version") != 1
                or state.attributes.get("config_entry_id") != reference["entry_id"]):
            raise SourceError("invalid_sparx_status")
        sources.append({"system": "sparx", "entry_id": reference["entry_id"],
                        "learner_id": reference["device_id"], "status": reference})
    todo_id, calendar_id = values.get("edulink_todo_entity"), values.get("edulink_calendar_entity")
    if calendar_id and not todo_id:
        raise SourceError("edulink_todo_required")
    if todo_id:
        todo = selected_reference(hass, todo_id, "todo", "edulink")
        device = dr.async_get(hass).async_get(todo["device_id"])
        # Isolated compatibility rule for the reviewed EduLink device identifier:
        # establishment_id + '_' + numeric native learner ID. Never use a name.
        learners = {value.rsplit("_", 1)[-1] for domain, value in device.identifiers
                    if domain == "edulink" and "_" in value and value.rsplit("_", 1)[-1].isdecimal()} if device else set()
        if len(learners) != 1:
            raise SourceError("edulink_learner_unknown")
        source = {"system": "edulink", "entry_id": todo["entry_id"],
                  "learner_id": learners.pop(), "todo": todo}
        if calendar_id:
            calendar = selected_reference(hass, calendar_id, "calendar", "edulink")
            if calendar["entry_id"] != todo["entry_id"] or calendar["device_id"] != todo["device_id"]:
                raise SourceError("edulink_child_mismatch")
            source["calendar"] = calendar
        sources.append(source)
    if not sources:
        raise SourceError("source_required")
    return {"id": child_id, "name": name, "time_zone": zone, "sources": sources}


def validate_children(children):
    ids, scopes = set(), set()
    for child in children:
        if child["id"] in ids:
            raise SourceError("duplicate_child")
        ids.add(child["id"])
        for source in child["sources"]:
            scope = (source["system"], source["entry_id"], source["learner_id"])
            if scope in scopes:
                raise SourceError("source_already_mapped")
            scopes.add(scope)


def binding_for(child, source):
    return {"system": source["system"], "connectionId": source["entry_id"],
            "childId": child["id"], "learnerId": source["learner_id"]}


def tracked_entities(hass, source):
    result = []
    for key, domain, platform in (("status", "sensor", "sparx_parent"),
                                   ("todo", "todo", "edulink"), ("calendar", "calendar", "edulink")):
        if key in source:
            try:
                result.append(resolve_reference(hass, source[key], domain, platform))
            except SourceError:
                pass
    return result


def _calendar_event(event):
    def endpoint(value):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise SourceError("unexpected_calendar_precision")
        return {"date": value.isoformat()}
    return {"start": endpoint(event.start), "end": endpoint(event.end),
            "summary": event.summary, "description": event.description,
            "uid": event.uid, "status": event.status, "location": event.location}


async def read_source(hass, child, source, read_at):
    if source["system"] == "sparx":
        entity_id = resolve_reference(hass, source["status"], "sensor", "sparx_parent")
        state = require_available(hass, entity_id)
        if (state.attributes.get("data_role") != "homework_snapshot"
                or state.attributes.get("config_entry_id") != source["entry_id"]
                or state.attributes.get("schema_version") != 1):
            raise SourceError("invalid_sparx_status")
        if not hass.services.has_service("sparx_parent", "get_snapshot"):
            raise SourceError("source_action_unavailable")
        payload = await hass.services.async_call("sparx_parent", "get_snapshot",
            {"config_entry_id": source["entry_id"]}, blocking=True, return_response=True)
        return payload, {}, []

    todo_id = resolve_reference(hass, source["todo"], "todo", "edulink")
    require_available(hass, todo_id)
    payload = await hass.services.async_call("todo", "get_items",
        {"entity_id": todo_id, "status": ["needs_action", "completed"]},
        blocking=True, return_response=True)
    arguments = {"todo_entity": todo_id, "time_zone": child["time_zone"]}
    warnings = []
    if "calendar" in source:
        try:
            calendar_id = resolve_reference(hass, source["calendar"], "calendar", "edulink")
            require_available(hass, calendar_id)
            component = hass.data.get(CALENDAR_COMPONENT)
            calendar = component.get_entity(calendar_id) if component else None
            if not isinstance(calendar, CalendarEntity) or not calendar.available:
                raise SourceError("calendar_unavailable")
            local_day = read_at.astimezone(ZoneInfo(child["time_zone"])).date()
            start = datetime.combine(local_day - timedelta(days=30), time(), ZoneInfo(child["time_zone"]))
            end = datetime.combine(local_day + timedelta(days=90), time(), ZoneInfo(child["time_zone"]))
            events = await calendar.async_get_events(hass, start, end)
            source_entry = hass.config_entries.async_get_entry(source["entry_id"])
            arguments.update(
                calendar_response={"entity_id": calendar_id, "events": [_calendar_event(e) for e in events]},
                calendar_entity=calendar_id,
                calendar_range={"start": start.isoformat(), "end": end.isoformat()},
                calendar_show_submitted=source_entry.options.get("calendar_show_submitted", False),
            )
            if not arguments["calendar_show_submitted"]:
                warnings.append("calendar_completed_items_filtered")
        except Exception:
            # Keep current to-do data usable when supplementary history fails.
            warnings.append("calendar_unavailable")
    return payload, arguments, warnings
