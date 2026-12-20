"""Integration-facing tests with HA 2026.11 and synthetic EMA responses."""
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    import homeassistant  # noqa: F401
except ImportError as exc:
    raise unittest.SkipTest("Install Home Assistant 2026.11+ to run HA-facing tests") from exc

from custom_components import apsystems_openapi as integration
from custom_components.apsystems_openapi import sensor


class SensorTests(unittest.IsolatedAsyncioTestCase):
    async def test_qs2_entity_setup_and_reads(self):
        inv = {"uid": "sample", "type": "QS2", "eid": "shared"}
        coordinator = SimpleNamespace(data={
            "inverters": [inv], "inverter_energy": {"sample": {
                "dc_p1": [10], "dc_p2": [20], "dc_p3": [30], "dc_p4": [40],
                "dc_v4": [31.5], "dc_i3": [2.4], "ac_p": [100],
            }}, "inverter_energy_date": "2026-12-20",
            "summary": {"code": 0, "data": {"lifetime": "123.4"}},
        })
        hass = SimpleNamespace(data={integration.DOMAIN: {"entry": {"coordinator": coordinator}}})
        entry = SimpleNamespace(entry_id="entry", data={"sid": "test"})
        add = MagicMock()
        await sensor.async_setup_entry(hass, entry, add)
        entities = {e.unique_id: e for e in add.call_args.args[0]}
        self.assertEqual(len([key for key in entities if "dc_" in key]), 12)
        self.assertEqual(entities["test_inverter_sample_dc_power_ch4"].native_value, 40)
        self.assertEqual(entities["test_inverter_sample_dc_voltage_ch4"].native_value, 31.5)
        self.assertEqual(entities["test_inverter_sample_dc_current_ch3"].native_value, 2.4)
        self.assertEqual(entities["test_inverter_sample_power"].native_value, 100)
        self.assertEqual(entities["test_total_energy"].native_value, 123.4)
        coordinator.data["summary"]["data"]["lifetime"] = "0"
        self.assertEqual(entities["test_total_energy"].native_value, 123.4)


class FakeCoordinator:
    def __init__(self, _hass, _logger, *, update_method, **kwargs):
        self.update_method = update_method
        self.update_interval = kwargs["update_interval"]
        self.data = None

    async def async_config_entry_first_refresh(self):
        self.data = await self.update_method()

    def async_set_updated_data(self, data):
        self.data = data


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_summary_each_hour_only_and_final_at_night(self):
        client = MagicMock()
        client.get_system_summary = AsyncMock(return_value={
            "code": 0, "data": {"lifetime": "123.4", "today": "1.2"}})
        client.get_inverters = AsyncMock(return_value={"code": 0, "data": [
            {"eid": "shared", "inverter": [{"uid": "sample", "type": "QS2"}]}]})
        client.get_system_energy_hourly = AsyncMock(return_value={"code": 0, "data": [0, 1.2]})
        client.get_inverter_energy = AsyncMock(return_value={"code": 0, "data": {"dc_p4": [20]}})
        hass = SimpleNamespace(config=SimpleNamespace(latitude=52.37),
            data={}, config_entries=SimpleNamespace(async_forward_entry_setups=AsyncMock()))
        entry = MagicMock()
        entry.data = {"sid": "test", "app_id": "id", "app_secret": "fake"}
        entry.options = {}
        entry.entry_id = "entry"
        current = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)

        def sun(_hass, event, date):
            return datetime.combine(date, datetime.min.time(), timezone.utc).replace(
                hour=8 if event == "sunrise" else 16)

        with (patch.object(integration, "APSClient", return_value=client),
              patch.object(integration, "DataUpdateCoordinator", FakeCoordinator),
              patch.object(integration, "async_get_clientsession"),
              patch.object(integration, "persistent_notification"),
              patch.object(integration, "get_astral_event_date", side_effect=sun),
              patch.object(integration, "now", side_effect=lambda: current)):
            self.assertTrue(await integration.async_setup_entry(hass, entry))
            coordinator = hass.data[integration.DOMAIN]["entry"]["coordinator"]
            self.assertEqual(coordinator.data["inverters"][0]["uid"], "sample")
            self.assertEqual(client.get_system_summary.await_count, 1)
            self.assertEqual(client.get_system_energy_hourly.await_count, 1)
            self.assertEqual(client.get_inverter_energy.await_count, 1)
            current = current.replace(hour=13)
            coordinator.data = await coordinator.update_method()
            self.assertEqual(client.get_system_summary.await_count, 2)
            self.assertEqual(client.get_system_energy_hourly.await_count, 1)
            self.assertEqual(client.get_inverter_energy.await_count, 1)
            current = current.replace(hour=17)
            coordinator.data = await coordinator.update_method()
            self.assertEqual(client.get_system_summary.await_count, 3)
            self.assertEqual(client.get_system_energy_hourly.await_count, 2)
            current = current.replace(hour=18)
            coordinator.data = await coordinator.update_method()
            self.assertEqual(client.get_system_summary.await_count, 3)
            self.assertEqual(client.get_inverter_energy.await_count, 1)
