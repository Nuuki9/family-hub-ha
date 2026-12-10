"""Read-only imports and committed projections."""

import asyncio
from copy import deepcopy
from datetime import timedelta
import logging
import json

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .core.store import fingerprint
from .sources import SourceError, binding_for, read_source, tracked_entities, validate_children


_LOGGER = logging.getLogger(__name__)


class FamilyHubCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass, entry, worker, children):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=timedelta(minutes=5))
        validate_children(children)
        self.worker = worker
        self.children = deepcopy(children)
        self._unsub_states = None
        self._tracked = set()
        self._import_lock = asyncio.Lock()
        self._stopped = False

    async def async_initialize(self):
        for child in self.children:
            await self.worker.call("register_child", child["id"], child["name"], child["time_zone"])
        await self.async_config_entry_first_refresh()

    @callback
    def _state_changed(self, event):
        self.hass.async_create_task(self.async_request_refresh(), "Family Hub source update")

    @callback
    def _watch(self, entities):
        if entities == self._tracked:
            return
        if self._unsub_states:
            self._unsub_states()
        self._tracked = entities
        self._unsub_states = async_track_state_change_event(self.hass, list(entities), self._state_changed) if entities else None

    async def _async_update_data(self):
        async with self._import_lock:
            if self._stopped:
                return self.data or {}
            return await self._async_read_data()

    async def _async_read_data(self):
        states, tracked = [], set()
        for child in self.children:
            for source in child["sources"]:
                tracked.update(tracked_entities(self.hass, source))
                read_at = dt_util.utcnow()
                binding = binding_for(child, source)
                status = {"childId": child["id"], "source": source["system"],
                          "readAt": read_at.isoformat(), "readState": "unavailable", "warnings": []}
                try:
                    async with asyncio.timeout(10):
                        payload, arguments, warnings = await read_source(self.hass, child, source, read_at)
                    try:
                        imported = await self.worker.call("import_source", payload, binding=binding,
                            read_at=read_at.isoformat(), arguments=arguments)
                    except (ValueError, TypeError, KeyError):
                        if source["system"] != "edulink" or "calendar_response" not in arguments:
                            raise
                        arguments = {k: v for k, v in arguments.items() if not k.startswith("calendar_")}
                        imported = await self.worker.call("import_source", payload, binding=binding,
                            read_at=read_at.isoformat(), arguments=arguments)
                        warnings.append("calendar_rejected")
                    if imported["result"]["quarantined"] or imported["result"]["ignored"]:
                        warnings.append("observations_need_review")
                    if any(i["code"] in ("todo_calendar_conflict", "unrecognised_calendar_suffix")
                           for i in imported["issues"]):
                        warnings.append("source_views_need_review")
                    if source["system"] == "sparx" and any(
                        s["data_status"] != "fresh" or s["quality_warnings"] for s in payload["subjects"]
                    ):
                        warnings.append("subject_data_needs_attention")
                    if imported["health"]["status"] in ("stale", "unavailable") or (
                        source["system"] == "sparx" and imported["health"]["status"] == "unknown"
                    ):
                        warnings.append("source_not_fresh")
                    status.update(readState="partial" if warnings else "ok", health=imported["health"],
                                  sourceObservedAt=imported["sourceObservedAt"],
                                  warnings=sorted(set(warnings + [i["code"] for i in imported["issues"]])))
                except Exception as error:
                    # Exception text can contain an entire invalid school record.
                    if isinstance(error, SourceError):
                        code = "source_binding_changed" if str(error) == "source_binding_changed" else "source_unavailable"
                    elif isinstance(error, (ValueError, TypeError, KeyError)):
                        code = "invalid_source_data"
                    else:
                        code = "source_unavailable"
                    await self.worker.call("record_source_failure", binding=binding,
                                           read_at=read_at.isoformat(), code=code)
                    status.update(errorCode=code, health={"status":"unavailable", "declaredStatus":"unknown"})
                states.append(status)
        self._watch(tracked)
        projection = await self.worker.call("snapshot")
        configured = {tuple(binding_for(child, source)[k] for k in
                      ("system", "connectionId", "childId", "learnerId"))
                      for child in self.children for source in child["sources"]}
        for child in projection["children"]:
            for assignment in child["assignments"]:
                active = tuple(json.loads(assignment["source"]["sourceKey"])[:4]) in configured
                assignment["observation"]["sourceConfigured"] = active
                if not active:
                    assignment["effective"]["supportsCompletionWrite"] = False
        if not states:
            data_status = "not_configured"
        elif all(s["readState"] == "unavailable" for s in states):
            data_status = "unavailable"
        elif any(s["readState"] != "ok" for s in states):
            data_status = "partial"
        else:
            data_status = "imported"
        revision_input = {"data_status":data_status, "children":[
            {"id":c["id"], "name":c["display_name"], "time_zone":c["time_zone"],
             "assignments":[{"id":a["id"], "revision":a["revision"],
                "present":a["observation"]["presentInLatestBatch"],
                "configured":a["observation"]["sourceConfigured"],
                "health":a["observation"]["health"], "coverage":a["observation"]["coverage"]}
                for a in c["assignments"]], "subjects":c["subjectSnapshots"]}
            for c in projection["children"]],
            "sources":[{k:v for k,v in s.items() if k != "readAt"} for s in states]}
        return {**projection, "schema_version": 1, "snapshot_revision":fingerprint(revision_input), "read_only": True,
                "matching_applied": False, "source_writes_enabled": False,
                "requiresSourceRefresh": any(s["readState"] == "unavailable" or
                    s["health"]["status"] in ("stale", "unavailable") or
                    (s["source"] == "sparx" and s["health"]["status"] == "unknown") for s in states),
                "data_status": data_status, "sources": states}

    async def async_stop(self):
        self._stopped = True
        if self._unsub_states:
            self._unsub_states()
            self._unsub_states = None
        await self.async_shutdown()
        async with self._import_lock:
            pass
