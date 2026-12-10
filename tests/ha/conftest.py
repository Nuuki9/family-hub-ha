"""Real HA Core with synthetic source providers; no household/portal access."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import json
import logging
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
import pytest_asyncio

from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.calendar.const import DATA_COMPONENT
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.util import dt as dt_util


FIXTURES = Path(__file__).parents[1] / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text())


@pytest_asyncio.fixture
async def hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await async_load_base_functionality(hass)
    try:
        yield hass
    finally:
        for entry in hass.config_entries.async_entries("family_hub"):
            if entry.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_stop(force=True)


def provider_entry(hass, domain, *, options=None, suffix="one"):
    entry = ConfigEntry(version=1, minor_version=1, domain=domain, title="Synthetic provider",
        data={}, options=options or {}, source="user", unique_id=domain+suffix,
        discovery_keys=MappingProxyType({}), subentries_data=(), state=ConfigEntryState.LOADED)
    # Only source providers are stand-ins. Family Hub uses the real flow/loader.
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


class HomeworkCalendar(CalendarEntity):
    _attr_available = True

    def __init__(self, events):
        self.events = events

    async def async_get_events(self, hass, start_date, end_date):
        result = []
        for raw in self.events:
            event = CalendarEvent(start=date.fromisoformat(raw["start"]["date"]),
                end=date.fromisoformat(raw["end"]["date"]), summary=raw["summary"],
                description=raw["description"], uid=raw["uid"])
            if event.start_datetime_local < end_date and event.end_datetime_local > start_date:
                result.append(event)
        return result


@pytest.fixture
def providers(hass, monkeypatch):
    clock = {"now":datetime(2026,12,10,17,tzinfo=UTC)}
    monkeypatch.setattr("custom_components.family_hub.coordinator.dt_util",
                        SimpleNamespace(utcnow=lambda:clock["now"]))
    registry, devices = er.async_get(hass), dr.async_get(hass)
    sparx = provider_entry(hass, "sparx_parent")
    edulink = provider_entry(hass, "edulink", options={"calendar_show_submitted":True})
    sx_device = devices.async_get_or_create(config_entry_id=sparx.entry_id,
        identifiers={("sparx_parent","synthetic-child")}, name="Example Student")
    edu_device = devices.async_get_or_create(config_entry_id=edulink.entry_id,
        identifiers={("edulink","school_12345")}, name="Example Student")
    status = registry.async_get_or_create("sensor","sparx_parent","snapshot-status",
        config_entry=sparx, device_id=sx_device.id, suggested_object_id="sparx_snapshot")
    todo = registry.async_get_or_create("todo","edulink","school_12345_homework_todo",
        config_entry=edulink, device_id=edu_device.id, suggested_object_id="example_homework")
    calendar = registry.async_get_or_create("calendar","edulink","school_12345_homework",
        config_entry=edulink, device_id=edu_device.id, suggested_object_id="example_homework")
    raw_sparx = load("sparx-snapshot-v1.json")
    raw_sparx.update(config_entry_id=sparx.entry_id,
                     observed_at=(clock["now"]-timedelta(minutes=30)).isoformat())
    todo_items = load("edulink-todo-v1.json")["todo.child_example_homework"]["items"]
    events = load("edulink-calendar-v1.json")["events"]
    for event in events:
        event["uid"] = event["uid"].replace("learner-example_", "12345_", 1)
    calendar_object = HomeworkCalendar(events)
    component = EntityComponent(logging.getLogger(__name__),"calendar",hass)
    component._entities[calendar.entity_id] = calendar_object
    hass.data[DATA_COMPONENT] = component
    calls = []
    snapshots = {sparx.entry_id:raw_sparx}

    async def get_sparx(call):
        calls.append(("sparx_parent","get_snapshot"))
        return deepcopy(snapshots[call.data["config_entry_id"]])

    async def get_todo(call):
        calls.append(("todo","get_items"))
        current_id = registry.async_get(todo.id).entity_id
        assert call.data["entity_id"] == current_id
        assert set(call.data["status"]) == {"needs_action","completed"}
        return {current_id:{"items":deepcopy(todo_items)}}

    hass.services.async_register("sparx_parent","get_snapshot",get_sparx,supports_response=SupportsResponse.ONLY)
    hass.services.async_register("todo","get_items",get_todo,supports_response=SupportsResponse.ONLY)
    hass.states.async_set(status.entity_id,"fresh",{"data_role":"homework_snapshot","schema_version":1,
        "config_entry_id":sparx.entry_id,"snapshot_revision":"initial"})
    hass.states.async_set(todo.entity_id,"2")
    hass.states.async_set(calendar.entity_id,"off")
    return {"sparx_entry":sparx,"edulink_entry":edulink,"status":status,"todo":todo,"calendar":calendar,
            "sparx":raw_sparx,"todo_items":todo_items,"calendar_object":calendar_object,"calls":calls,
            "clock":clock,"snapshots":snapshots}


async def create_family(hass, providers, *, both=True):
    result = await hass.config_entries.flow.async_init("family_hub", context={"source":"user"})
    values = {"child_name":"Example Student","time_zone":"Europe/London",
              "sparx_status_entity":providers["status"].entity_id}
    if both:
        values.update(edulink_todo_entity=providers["todo"].entity_id,
                      edulink_calendar_entity=providers["calendar"].entity_id)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], values)
    await hass.async_block_till_done()
    assert result["type"] == "create_entry", result
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED, entry.state
    return entry


@pytest.fixture
def family_factory(hass, providers):
    async def create(**kwargs):
        return await create_family(hass, providers, **kwargs)
    return create


@pytest.fixture
def second_sparx(hass, providers):
    entry = provider_entry(hass, "sparx_parent", suffix="two")
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id,
        identifiers={("sparx_parent","synthetic-child-two")}, name="Other Example Student")
    status = er.async_get(hass).async_get_or_create("sensor","sparx_parent","snapshot-status-two",
        config_entry=entry, device_id=device.id, suggested_object_id="sparx_snapshot_two")
    raw = deepcopy(providers["sparx"])
    raw.update(config_entry_id=entry.entry_id, child="Other Example Student")
    providers["snapshots"][entry.entry_id] = raw
    hass.states.async_set(status.entity_id,"fresh",{"data_role":"homework_snapshot","schema_version":1,
        "config_entry_id":entry.entry_id,"snapshot_revision":"initial-two"})
    return status
