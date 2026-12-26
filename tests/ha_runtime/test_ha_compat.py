"""Compatibility checks with actual Home Assistant and its installed validators.

Run in HA Core 2026.12.3's official container with networking disabled.
Synthetic entry and mock update boundary; no physical Tuya devices.
"""
from __future__ import annotations

import copy
import importlib
import json
import unittest
from unittest.mock import AsyncMock, patch
from homeassistant.const import __version__ as HA_VERSION

from custom_components.localtuya import config_flow as cf
from custom_components.localtuya import diagnostics, key_safety
from custom_components.localtuya.const import PLATFORMS
from test_safe_edit import fixture, device_submit, OLD, NEW, ID


def new_flow():
    dev, entry, cloud, hass = fixture()
    hass.config_entries.async_get_known_entry.return_value = entry
    handler = cf.LocalTuyaOptionsFlowHandler(entry)
    handler.hass = hass
    handler.handler = entry.entry_id
    handler.flow_id = "synthetic-flow"
    return handler, dev, entry, cloud, hass


class RealHA(unittest.IsolatedAsyncioTestCase):
    def test_exact_core_version_and_import_every_platform(self):
        self.assertEqual(HA_VERSION, "2026.12.3")
        for platform in PLATFORMS:
            module = importlib.import_module(f"custom_components.localtuya.{platform}")
            self.assertTrue(callable(module.flow_schema))

    async def test_real_schema_default_key_and_entity_selection(self):
        flow, dev, entry, cloud, hass = new_flow()
        form = await flow.async_step_edit_device({"selected_device": ID})
        schema = form["data_schema"]
        defaults = {str(k.schema): k.default() for k in schema.schema if callable(k.default)}
        self.assertEqual(defaults["local_key"], "")
        self.assertEqual(defaults["entities"], ["2: Keep switch", "3: Keep contact"])
        validated = schema(device_submit(dev))
        self.assertEqual(validated["local_key"], "")
        self.assertEqual(validated["entities"], ["2: Keep switch", "3: Keep contact"])
        self.assertEqual(entry.data["devices"][ID]["local_key"], OLD)
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_real_forms_preserve_entity_identity_metadata(self):
        flow, dev, entry, cloud, hass = new_flow()
        before = copy.deepcopy(entry.data)
        form = await flow.async_step_edit_device({"selected_device": ID})
        validated = form["data_schema"](device_submit(dev))
        switch_form = await flow.async_step_configure_device(validated)
        switch_input = switch_form["data_schema"]({
            "friendly_name": "Keep switch",
            "current": "2 (value: False)",
            "restore_on_reconnect": False,
            "is_passive_entity": False,
        })
        binary_form = await flow.async_step_configure_entity(switch_input)
        self.assertEqual(entry.data, before)
        binary_input = binary_form["data_schema"]({
            "friendly_name": "Keep contact", "state_on": "True", "state_off": "False"
        })
        await flow.async_step_configure_entity(binary_input)
        actual = entry.data["devices"][ID]
        self.assertEqual(actual["local_key"], OLD)
        self.assertEqual(actual["entities"][0]["current"], 2)
        self.assertEqual(actual["entities"][0]["custom_metadata"], "untouched")
        self.assertEqual(actual["entities"][1], dev["entities"][1])
        self.assertEqual([x["id"] for x in actual["entities"]], [2,3])
        hass.config_entries.async_update_entry.assert_called_once()

    async def test_live_schema_can_clear_wrong_current_dp(self):
        flow, dev, entry, cloud, hass = new_flow()
        form = await flow.async_step_edit_device({"selected_device": ID})
        switch = await flow.async_step_configure_device(form["data_schema"](device_submit(dev)))
        data = switch["data_schema"]({
            "friendly_name": "Keep switch", "current": cf.UNSET_DP,
            "restore_on_reconnect": False, "is_passive_entity": False,
        })
        binary = await flow.async_step_configure_entity(data)
        await flow.async_step_configure_entity(binary["data_schema"]({
            "friendly_name":"Keep contact","state_on":"True","state_off":"False",
        }))
        self.assertNotIn("current", entry.data["devices"][ID]["entities"][0])

    async def test_real_form_keeps_binding_not_in_cached_dps(self):
        flow, dev, entry, cloud, hass = new_flow()
        entry.data["devices"][ID]["entities"][0]["current"] = 99
        form = await flow.async_step_edit_device({"selected_device": ID})
        switch = await flow.async_step_configure_device(form["data_schema"](device_submit(dev)))
        defaults = {str(k.schema): k.default() for k in switch["data_schema"].schema if callable(k.default)}
        self.assertEqual(defaults["current"], cf.KEEP_DP)
        data = switch["data_schema"]({
            "friendly_name": "Keep switch", "restore_on_reconnect": False,
            "is_passive_entity": False,
        })
        self.assertEqual(data["current"], cf.KEEP_DP)
        binary = await flow.async_step_configure_entity(data)
        await flow.async_step_configure_entity(binary["data_schema"]({
            "friendly_name":"Keep contact","state_on":"True","state_off":"False",
        }))
        self.assertEqual(entry.data["devices"][ID]["entities"][0]["current"], 99)

    async def test_readonly_diagnostics_on_real_import(self):
        dev, entry, cloud, hass = fixture()
        original = copy.deepcopy(cloud.device_list)
        result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(cloud.device_list, original)
        self.assertNotIn(OLD, json.dumps(result))
        self.assertNotIn(NEW, json.dumps(result))

    async def test_failed_real_key_probe_does_not_save(self):
        flow, dev, entry, cloud, hass = new_flow()
        form = await flow.async_step_edit_device({"selected_device": ID})
        with patch.object(cf, "async_probe_local_key", new=AsyncMock(return_value=False)) as probe:
            result = await flow.async_step_configure_device(form["data_schema"](device_submit(dev, local_key=NEW)))
        self.assertEqual(result["errors"]["base"], "invalid_auth")
        probe.assert_awaited_once()
        hass.config_entries.async_update_entry.assert_not_called()
        self.assertEqual(entry.data["devices"][ID]["local_key"], OLD)
