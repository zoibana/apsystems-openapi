from __future__ import annotations
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .const import DOMAIN, DEFAULT_BASE_URL, DEFAULT_SCAN_INTERVAL, MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL
from .api import APSClient
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

STEP_USER_DATA_SCHEMA = vol.Schema({
    vol.Required("app_id"): str,
    vol.Required("app_secret"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    vol.Required("sid", description="System ID as shown in EMA"): str,
    vol.Optional("base_url", default=DEFAULT_BASE_URL): str,
    vol.Optional("auto_scan_interval", default=True): bool,  # auto-size to stay under quota
    vol.Optional("scan_interval", default=DEFAULT_SCAN_INTERVAL): vol.All(int, vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)),  # 1 to 2 hours
    vol.Optional("sunrise_offset", default=0): vol.All(int, vol.Range(min=0, max=120)),  # minutes after sunrise
    vol.Optional("sunset_offset", default=30): vol.All(int, vol.Range(min=0, max=120)),  # minutes after sunset
})

class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=STEP_USER_DATA_SCHEMA,
            )
        session = async_get_clientsession(self.hass)
        client = APSClient(
            app_id=user_input["app_id"],
            app_secret=user_input["app_secret"],
            sid=user_input["sid"],
            base_url=user_input["base_url"] or DEFAULT_BASE_URL,
            session=session,
        )
        try:
            summary = await client.get_system_summary()
            if summary.get("code") != 0:
                return self.async_show_form(step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors={"base": "auth"})
        except Exception:
            return self.async_show_form(step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors={"base": "cannot_connect"})

        await self.async_set_unique_id(f"{user_input['sid']}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"APsystems {user_input['sid']}", data=user_input)

    @staticmethod
    def async_get_options_flow(config_entry):
        return APSOptionsFlow()


class APSOptionsFlow(config_entries.OptionsFlow):
    """Options flow to adjust scan intervals and focus inverter."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        schema = vol.Schema({
            vol.Optional("auto_scan_interval", default=current.get("auto_scan_interval", True)): bool,
            vol.Optional("scan_interval", default=max(MIN_SCAN_INTERVAL, current.get("scan_interval", DEFAULT_SCAN_INTERVAL))): vol.All(
                int, vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
            ),
        })
        return self.async_show_form(step_id="init", data_schema=schema)
