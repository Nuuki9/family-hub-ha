"""Configure child/source mappings using existing HA entities."""

from copy import deepcopy
from uuid import uuid4

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .const import DOMAIN
from .sources import SourceError, child_settings, resolve_reference, validate_children


def configured_children(entry):
    return deepcopy(entry.options.get("children", entry.data.get("children", [])))


def _schema(hass, defaults=None):
    defaults = defaults or {}
    def field(name, required=False, default=None):
        value = defaults.get(name, default)
        cls = vol.Required if required else vol.Optional
        if not required and value is not None:
            return cls(name, description={"suggested_value":value})
        return cls(name, default=value) if value is not None else cls(name)
    return vol.Schema({
        field("child_name", True): selector.TextSelector(),
        field("time_zone", True, hass.config.time_zone): selector.TextSelector(),
        field("sparx_status_entity"): selector.EntitySelector(selector.EntitySelectorConfig(
            domain="sensor", integration="sparx_parent")),
        field("edulink_todo_entity"): selector.EntitySelector(selector.EntitySelectorConfig(
            domain="todo", integration="edulink")),
        field("edulink_calendar_entity"): selector.EntitySelector(selector.EntitySelectorConfig(
            domain="calendar", integration="edulink")),
    })


def _defaults(hass, child):
    values = {"child_name":child["name"], "time_zone":child["time_zone"]}
    for source in child["sources"]:
        for key, field, domain, platform in (
            ("status","sparx_status_entity","sensor","sparx_parent"),
            ("todo","edulink_todo_entity","todo","edulink"),
            ("calendar","edulink_calendar_entity","calendar","edulink"),
        ):
            if key in source:
                try:
                    values[field] = resolve_reference(hass, source[key], domain, platform)
                except SourceError:
                    pass
    return values


class FamilyHubConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return FamilyHubOptionsFlow()

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            try:
                child = child_settings(self.hass, user_input, child_id=str(uuid4()))
                return self.async_create_entry(title="Family Hub", data={
                    "instance_id": str(uuid4()), "storage_initialized": False, "children":[child],
                })
            except SourceError as error:
                errors["base"] = str(error)
        return self.async_show_form(step_id="user", data_schema=_schema(self.hass, user_input), errors=errors)


class FamilyHubOptionsFlow(config_entries.OptionsFlow):
    def __init__(self):
        self._editing_id = None

    async def async_step_init(self, user_input=None):
        if not configured_children(self.config_entry):
            return await self.async_step_add_child()
        return self.async_show_menu(step_id="init", menu_options=["add_child", "edit_child"])

    async def async_step_add_child(self, user_input=None):
        self._editing_id = None
        return await self._child_form("add_child", user_input)

    async def async_step_edit_child(self, user_input=None):
        children = configured_children(self.config_entry)
        if user_input is not None:
            self._editing_id = user_input["child_id"]
            return await self.async_step_child()
        return self.async_show_form(step_id="edit_child", data_schema=vol.Schema({
            vol.Required("child_id"): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value":c["id"],"label":c["name"]} for c in children])),
        }))

    async def async_step_child(self, user_input=None):
        return await self._child_form("child", user_input)

    async def _child_form(self, step_id, user_input):
        children = configured_children(self.config_entry)
        old = next((c for c in children if c["id"] == self._editing_id), None)
        errors = {}
        if user_input is not None:
            try:
                child = child_settings(self.hass, user_input, child_id=self._editing_id or str(uuid4()))
                updated = [child if c["id"] == child["id"] else c for c in children]
                if old is None:
                    updated.append(child)
                validate_children(updated)
                return self.async_create_entry(title="", data={"children":updated})
            except SourceError as error:
                errors["base"] = str(error)
        defaults = user_input if user_input is not None else _defaults(self.hass, old) if old else None
        return self.async_show_form(step_id=step_id, data_schema=_schema(self.hass, defaults), errors=errors)
