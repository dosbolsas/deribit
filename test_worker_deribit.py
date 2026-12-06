"""Contract parity, discovery, and account routing for the combined Deribit module."""
import unittest
from unittest.mock import patch

import account_reader
import private_server
import server
import worker_deribit_backend as backend
from test_account_reader import SUMMARY, POSITIONS


class WorkerDeribitTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_tool_contracts_match_existing_plugins(self):
        originals = await server.mcp.list_tools() + await private_server.mcp.list_tools()
        combined = {tool.name: tool for tool in await backend.mcp.list_tools()}
        self.assertEqual(set(combined), {tool.name for tool in originals})
        for original in originals:
            with self.subTest(tool=original.name):
                tool = combined[original.name]
                self.assertEqual(tool.inputSchema, original.inputSchema)
                self.assertEqual(tool.outputSchema, original.outputSchema)
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertFalse(tool.annotations.destructiveHint)

    async def test_guide_uses_combined_catalog_without_reading_account(self):
        with patch.object(account_reader, 'read_account', side_effect=AssertionError):
            _, guide = await backend.mcp.call_tool('get_usage_guide', {})
        names = {'deribit_' + tool.name for tool in await backend.mcp.list_tools()}
        for step in guide['workflow']:
            self.assertTrue(set(step['tools']).issubset(names))
        for example in guide['examples']:
            self.assertIn(example['tool'], names)
        self.assertTrue(any(step['tools'][0] == 'deribit_get_account_snapshot'
                            for step in guide['workflow']))
        self.assertIn('permission', ' '.join(guide['limitations']))

    async def test_snapshot_uses_original_private_reader(self):
        fixture = (account_reader.summary_from(SUMMARY, 'test'),
                   account_reader.positions_from(POSITIONS, 'test'))
        with patch.object(account_reader, 'read_account', return_value=fixture) as read:
            _, snapshot = await backend.mcp.call_tool('get_account_snapshot', {})
        read.assert_called_once_with(True, True)
        self.assertEqual(snapshot['summary']['equity_btc'], 2.)
        self.assertEqual(snapshot['positions']['positions'][0]['signed_amount'], -.5)
