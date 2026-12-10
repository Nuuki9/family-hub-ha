from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.family_hub.diagnostics import async_get_config_entry_diagnostics

@pytest.mark.asyncio
async def test_real_ha_setup_import_snapshot_and_reload(hass, providers, family_factory):
    entry = await family_factory()
    data = entry.runtime_data.coordinator.data
    assert data["data_status"] == "imported", data["sources"]
    assert len(data["children"][0]["assignments"]) == 22
    assert data["source_writes_enabled"] is False
    snapshot = await hass.services.async_call("family_hub","get_snapshot",
        {"config_entry_id":entry.entry_id},blocking=True,return_response=True)
    assert len(snapshot["children"][0]["assignments"]) == 22
    ids = {a["id"] for a in data["children"][0]["assignments"]}
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert {a["id"] for a in entry.runtime_data.coordinator.data["children"][0]["assignments"]} == ids


@pytest.mark.asyncio
async def test_real_ha_flow_rejects_no_source(hass):
    form = await hass.config_entries.flow.async_init("family_hub",context={"source":"user"})
    result = await hass.config_entries.flow.async_configure(form["flow_id"],
        {"child_name":"Example Student","time_zone":"Europe/London"})
    assert result["errors"]["base"] == "source_required"


@pytest.mark.asyncio
async def test_pilot_creates_operational_entities_and_refresh_is_read_only(hass, providers, family_factory):
    entry = await family_factory()
    registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    states = {e.unique_id.rsplit(entry.entry_id+"_",1)[-1]:hass.states.get(e.entity_id) for e in registered}
    assert states["data_status"].state == "imported"
    assert states["stored_assignments"].state == "22"
    assert states["source_errors"].state == "0"
    button = states["refresh"]
    await hass.services.async_call("button","press",{"entity_id":button.entity_id},blocking=True)
    await hass.async_block_till_done()
    assert set(providers["calls"]) == {("sparx_parent","get_snapshot"),("todo","get_items")}


@pytest.mark.asyncio
async def test_non_admin_cannot_read_full_snapshot(hass, providers, family_factory, monkeypatch):
    entry = await family_factory()
    monkeypatch.setattr(hass,"auth",SimpleNamespace(async_get_user=AsyncMock(
        return_value=SimpleNamespace(is_admin=False))),raising=False)
    with pytest.raises(Unauthorized):
        await hass.services.async_call("family_hub","get_snapshot",{"config_entry_id":entry.entry_id},
            blocking=True,return_response=True,context=Context(user_id="not-an-admin"))


@pytest.mark.asyncio
async def test_source_outage_preserves_records_and_reports_failure(hass, providers, family_factory):
    entry = await family_factory()
    coordinator = entry.runtime_data.coordinator
    ids = {a["id"] for a in coordinator.data["children"][0]["assignments"]}
    hass.states.async_set(providers["status"].entity_id,"unavailable")
    await coordinator.async_refresh()
    assert coordinator.data["data_status"] == "partial"
    assert {a["id"] for a in coordinator.data["children"][0]["assignments"]} == ids
    source = next(s for s in coordinator.data["sources"] if s["source"] == "sparx")
    assert source["errorCode"] == "source_unavailable"


@pytest.mark.asyncio
async def test_schema_failure_does_not_leak_work_into_diagnostics(hass, providers, family_factory):
    entry = await family_factory()
    providers["sparx"].update(schema_version=99, child="PRIVATE LEARNER NAME")
    await entry.runtime_data.coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass,entry)
    serialised = json.dumps(report)
    assert "PRIVATE LEARNER NAME" not in serialised
    assert "Example Student" not in serialised
    assert "Teacher A" not in serialised
    assert entry.data["children"][0]["id"] not in serialised
    assert report["data_status"] == "partial"
    assert any(s["error_code"] == "invalid_source_data" for s in report["sources"])
    assert report["stored_assignments"] == 22


@pytest.mark.asyncio
async def test_bad_calendar_is_rejected_but_valid_todo_still_imports(hass, providers, family_factory):
    providers["calendar_object"].events[0]["uid"] = "other-child_123"
    entry = await family_factory()
    data = entry.runtime_data.coordinator.data
    assert len(data["children"][0]["assignments"]) == 8
    assert data["data_status"] == "partial"
    edu = next(s for s in data["sources"] if s["source"] == "edulink")
    assert "calendar_rejected" in edu["warnings"]


@pytest.mark.asyncio
async def test_missing_calendar_does_not_block_current_assignments(hass, providers, family_factory):
    hass.states.async_set(providers["calendar"].entity_id,"unavailable")
    entry = await family_factory()
    data = entry.runtime_data.coordinator.data
    assert len(data["children"][0]["assignments"]) == 8
    assert data["data_status"] == "partial"


@pytest.mark.asyncio
async def test_foreign_child_calendar_cannot_be_configured(hass, providers):
    device = dr.async_get(hass).async_get_or_create(config_entry_id=providers["edulink_entry"].entry_id,
        identifiers={("edulink","school_67890")},name="Other Child")
    calendar = er.async_get(hass).async_get_or_create("calendar","edulink","school_67890_homework",
        config_entry=providers["edulink_entry"],device_id=device.id,suggested_object_id="other_homework")
    form = await hass.config_entries.flow.async_init("family_hub",context={"source":"user"})
    result = await hass.config_entries.flow.async_configure(form["flow_id"],{
        "child_name":"Example Student","time_zone":"Europe/London",
        "edulink_todo_entity":providers["todo"].entity_id,"edulink_calendar_entity":calendar.entity_id})
    assert result["errors"]["base"] == "edulink_child_mismatch"


@pytest.mark.asyncio
async def test_registry_rename_preserves_binding_and_assignment_ids(hass, providers, family_factory):
    entry = await family_factory()
    coordinator = entry.runtime_data.coordinator
    ids = {a["id"] for a in coordinator.data["children"][0]["assignments"]}
    old_id = providers["todo"].entity_id
    renamed = er.async_get(hass).async_update_entity(old_id,new_entity_id="todo.renamed_homework")
    hass.states.async_remove(old_id)
    hass.states.async_set(renamed.entity_id,"2")
    await coordinator.async_refresh()
    assert coordinator.data["data_status"] == "imported"
    assert {a["id"] for a in coordinator.data["children"][0]["assignments"]} == ids


@pytest.mark.asyncio
async def test_source_status_event_imports_new_progress(hass, providers, family_factory):
    entry = await family_factory(both=False)
    providers["clock"]["now"] += timedelta(minutes=2)
    providers["sparx"]["observed_at"] = providers["clock"]["now"].isoformat()
    assignment = providers["sparx"]["subjects"][2]["assignments"][0]
    assignment.update(reported_percent=60,display_percent=60)
    old = hass.states.get(providers["status"].entity_id)
    hass.states.async_set(old.entity_id,"fresh",{**old.attributes,"snapshot_revision":"new"})
    await hass.async_block_till_done()
    records = entry.runtime_data.coordinator.data["children"][0]["assignments"]
    science = next(a for a in records if a["source"]["subject"]["id"] == "science")
    assert science["source"]["progress"]["reportedPercent"] == 60


@pytest.mark.asyncio
async def test_options_add_child_and_edit_keep_existing_identity(hass, providers, family_factory, second_sparx):
    entry = await family_factory()
    original_child = entry.data["children"][0]["id"]
    original_ids = {a["id"] for a in entry.runtime_data.coordinator.data["children"][0]["assignments"]}
    options = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(options["flow_id"],{"next_step_id":"add_child"})
    result = await hass.config_entries.options.async_configure(form["flow_id"],{
        "child_name":"Other Example Student","time_zone":"Europe/London","sparx_status_entity":second_sparx.entity_id})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert len(entry.runtime_data.coordinator.data["children"]) == 2
    original = next(c for c in entry.runtime_data.coordinator.data["children"] if c["id"] == original_child)
    assert {a["id"] for a in original["assignments"]} == original_ids
    options = await hass.config_entries.options.async_init(entry.entry_id)
    select = await hass.config_entries.options.async_configure(options["flow_id"],{"next_step_id":"edit_child"})
    form = await hass.config_entries.options.async_configure(select["flow_id"],{"child_id":original_child})
    result = await hass.config_entries.options.async_configure(form["flow_id"],{
        "child_name":"Renamed Student","time_zone":"Europe/London","sparx_status_entity":providers["status"].entity_id,
        "edulink_todo_entity":providers["todo"].entity_id,"edulink_calendar_entity":providers["calendar"].entity_id})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    original = next(c for c in entry.runtime_data.coordinator.data["children"] if c["id"] == original_child)
    assert original["display_name"] == "Renamed Student"
    assert {a["id"] for a in original["assignments"]} == original_ids


@pytest.mark.asyncio
async def test_options_reject_mapping_one_provider_to_two_children(hass, providers, family_factory):
    entry = await family_factory()
    options = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(options["flow_id"],{"next_step_id":"add_child"})
    result = await hass.config_entries.options.async_configure(form["flow_id"],{
        "child_name":"Other Example Student","time_zone":"Europe/London","sparx_status_entity":providers["status"].entity_id})
    assert result["errors"]["base"] == "source_already_mapped"


@pytest.mark.asyncio
async def test_all_sources_unavailable_never_appears_as_empty_success(hass, providers, family_factory):
    entry = await family_factory()
    hass.states.async_set(providers["status"].entity_id,"unavailable")
    hass.states.async_set(providers["todo"].entity_id,"unavailable")
    await entry.runtime_data.coordinator.async_refresh()
    data = entry.runtime_data.coordinator.data
    assert data["data_status"] == "unavailable"
    assert len(data["children"][0]["assignments"]) == 22
    assert data["requiresSourceRefresh"] is True


@pytest.mark.asyncio
async def test_filtered_calendar_history_is_explicit(hass, providers, family_factory):
    hass.config_entries.async_update_entry(providers["edulink_entry"],options={"calendar_show_submitted":False})
    entry = await family_factory()
    data = entry.runtime_data.coordinator.data
    assert data["data_status"] == "partial"
    edu = next(s for s in data["sources"] if s["source"] == "edulink")
    assert "calendar_completed_items_filtered" in edu["warnings"]


@pytest.mark.asyncio
async def test_removing_source_keeps_history_but_marks_records_unconfigured(hass, providers, family_factory):
    entry = await family_factory()
    child_id = entry.data["children"][0]["id"]
    options = await hass.config_entries.options.async_init(entry.entry_id)
    select = await hass.config_entries.options.async_configure(options["flow_id"],{"next_step_id":"edit_child"})
    form = await hass.config_entries.options.async_configure(select["flow_id"],{"child_id":child_id})
    result = await hass.config_entries.options.async_configure(form["flow_id"],{
        "child_name":"Example Student","time_zone":"Europe/London",
        "edulink_todo_entity":providers["todo"].entity_id,"edulink_calendar_entity":providers["calendar"].entity_id})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    data = entry.runtime_data.coordinator.data
    assert len(data["sources"]) == 1
    assignments = data["children"][0]["assignments"]
    assert len(assignments) == 22
    inactive = [a for a in assignments if not a["observation"]["sourceConfigured"]]
    assert len(inactive) == 3


@pytest.mark.asyncio
async def test_real_ha_missing_database_refuses_to_recreate(hass, providers, family_factory):
    from pathlib import Path
    entry = await family_factory()
    assert entry.data["storage_initialized"] is True
    assert await hass.config_entries.async_unload(entry.entry_id)
    database = Path(hass.config.path("family_hub",entry.entry_id,"homework.sqlite3"))
    database.unlink()
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not database.exists()


@pytest.mark.asyncio
async def test_second_family_instance_is_rejected(hass, providers, family_factory):
    await family_factory()
    result = await hass.config_entries.flow.async_init("family_hub",context={"source":"user"})
    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"


@pytest.mark.asyncio
async def test_snapshot_revision_ignores_unchanged_reads_but_tracks_progress(hass, providers, family_factory):
    entry = await family_factory()
    coordinator = entry.runtime_data.coordinator
    revision = coordinator.data["snapshot_revision"]
    providers["clock"]["now"] += timedelta(minutes=1)
    await coordinator.async_refresh()
    assert coordinator.data["snapshot_revision"] == revision
    providers["clock"]["now"] += timedelta(minutes=1)
    providers["sparx"]["observed_at"] = providers["clock"]["now"].isoformat()
    providers["sparx"]["subjects"][2]["assignments"][0].update(reported_percent=60,display_percent=60)
    await coordinator.async_refresh()
    assert coordinator.data["snapshot_revision"] != revision
    entities = er.async_entries_for_config_entry(er.async_get(hass),entry.entry_id)
    status = next(e for e in entities if e.unique_id.endswith("_data_status"))
    assert hass.states.get(status.entity_id).attributes["snapshot_revision"] == coordinator.data["snapshot_revision"]


@pytest.mark.asyncio
async def test_conflicting_calendar_and_todo_are_reported_as_partial(hass, providers, family_factory):
    providers["todo_items"][0]["status"] = "needs_action"
    entry = await family_factory()
    data = entry.runtime_data.coordinator.data
    assert data["data_status"] == "partial"
    edu = next(s for s in data["sources"] if s["source"] == "edulink")
    assert "todo_calendar_conflict" in edu["warnings"]
    record = next(a for a in data["children"][0]["assignments"]
                  if a["source"]["publishedDue"]["date"] == "2026-12-10")
    assert record["source"]["completion"]["value"] == "incomplete"
