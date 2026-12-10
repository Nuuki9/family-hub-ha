"""Download operational counts only; schoolwork/configuration are excluded."""


async def async_get_config_entry_diagnostics(hass, entry):
    runtime = entry.runtime_data
    data = runtime.coordinator.data if runtime.coordinator else runtime.projection
    storage_available = runtime.coordinator is None or runtime.coordinator.last_update_success
    return {"schema_version":1, "read_only":True, "source_writes_enabled":False,
            "storage_available":storage_available,
            "data_status":data.get("data_status", "not_configured") if storage_available else "unavailable",
            "children_count":len(data["children"]),
            "stored_assignments":sum(len(c["assignments"]) for c in data["children"]),
            "sources":[{"source":s["source"], "read_state":s["readState"],
                        "health":s["health"], "error_code":s.get("errorCode"),
                        "warnings":s["warnings"]} for s in data.get("sources", [])]}
