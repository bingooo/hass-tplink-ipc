"""Regression tests for lens mask polling."""

import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from homeassistant.exceptions import HomeAssistantError

from custom_components.tplink_ipc.api import TPIPCApiError, TPLinkIPCApiClient
from custom_components.tplink_ipc.switch import LensMaskSwitch


class TestLensMaskSwitch(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(spec=TPLinkIPCApiClient, base_url="http://camera.test")
        entry = SimpleNamespace(unique_id="test", title="Test Camera")
        self.switch = LensMaskSwitch(self.client, entry)
        self.switch.hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)

    async def test_first_read_can_fail_until_camera_is_online(self):
        self.client.get_lens_mask_status.side_effect = [
            TPIPCApiError("offline"),
            TPIPCApiError("still offline"),
            True,
        ]
        with self.assertLogs("custom_components.tplink_ipc.switch", "INFO") as logs:
            for _ in range(2):
                await self.switch.async_update()
                self.assertFalse(self.switch.available)
                self.assertTrue(self.switch.should_poll)

            await self.switch.async_update()
        self.assertEqual(len(logs.records), 2)
        self.assertTrue(self.switch.available)
        self.assertTrue(self.switch.is_on)

    async def test_recovery_reads_current_state_after_disconnect(self):
        self.client.get_lens_mask_status.side_effect = [
            True,
            TPIPCApiError("timeout"),
            False,
        ]
        await self.switch.async_update()
        self.assertTrue(self.switch.is_on)
        await self.switch.async_update()
        self.assertFalse(self.switch.available)
        self.assertIsNone(self.switch.is_on)
        await self.switch.async_update()
        self.assertTrue(self.switch.available)
        self.assertFalse(self.switch.is_on)

    async def test_failed_command_still_reports_an_error(self):
        self.client.set_lens_mask_on.side_effect = TPIPCApiError("offline")
        with self.assertRaises(HomeAssistantError):
            await self.switch.async_turn_on()
        self.client.set_lens_mask_on.assert_called_once_with()
