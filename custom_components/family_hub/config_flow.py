"""Create one family-level integration instance; source setup follows later."""

from uuid import uuid4

from homeassistant import config_entries
import voluptuous as vol

from .const import DOMAIN


class FamilyHubConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Family Hub", data={
                "instance_id": str(uuid4()), "storage_initialized": False,
            })
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))
