"""MCP discovery, typed boundary validation and fresh-chat contract regressions.

No network calls or real portfolio data. Prompt cases are a manual evaluation
rubric; these tests check tool/schema/argument/output contracts, not LLM choices.
"""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import TypeAdapter, ValidationError

import agent_guide
import server
import tool_contracts as tc

ROOT = Path(__file__).resolve().parent
EXPECTED = {
    'get_usage_guide', 'get_market', 'get_option_quote', 'scan_options',
    'get_iv_rank', 'get_realized_volatility', 'get_options_chain',
    'get_volatility_surface', 'find_by_delta', 'simulate_portfolio',
    'compare_portfolios', 'stress_portfolio', 'screen_income_candidates',
}
P = 'BTC-25DEC26-45000-P'


def market_fixture():
    return {
        'source':'synthetic fixture', 'index':{
            'index_name':'btc_usd','price':50000.,'retrieved_at_utc':'2026-12-04T00:00:00Z',
            'source_url':'https://www.deribit.com/example',
        },
        'perpetual':{
            'instrument_name':'BTC-PERPETUAL','state':'open','best_bid_price':49999.,
            'best_ask_price':50000.,'mark_price':50000.,'index_price':50000.,
            'current_funding':-.0003,'funding_8h':-.0003,'open_interest':10000.,'stats':{},
        },
        'exchange_timestamp_utc':'2026-12-04T00:00:00Z',
        'retrieved_at_utc':'2026-12-04T00:00:00Z',
        'source_url':'https://www.deribit.com/example','note':'synthetic only',
        'future_additive_field':'preserved',
    }


class InputContracts(unittest.TestCase):
    def test_signed_units_and_strict_nested_schema(self):
        for name, amount in [(P,-.1),('BTC-PERPETUAL',10000),('BTC-PERPETUAL',-10000)]:
            p=tc.Position.model_validate({'instrument_name':name,'amount':amount})
            self.assertEqual(p.model_dump(),{'instrument_name':name,'amount':amount})
        for row in [
            {'instrument_name':P,'amount':.05},
            {'instrument_name':'BTC-PERPETUAL','amount':1},
            {'instrument_name':P,'amount':0},
            {'instrument_name':P,'amount':True},
            {'instrument_name':P,'amount':'-1'},
            {'instrument_name':'BTC_USDC-25DEC26-45000-P','amount':1},
            {'instrument_name':P,'amount':1,'unexpected':'field'},
        ]:
            with self.subTest(row=row), self.assertRaises(ValidationError):
                tc.Position.model_validate(row)

    def test_date_delta_and_shock(self):
        self.assertEqual(TypeAdapter(tc.Expiry).validate_python('2026-12-25'),'2026-12-25')
        for d in ['20261225','2026-02-30','25DEC26']:
            with self.assertRaises(ValidationError):
                TypeAdapter(tc.Expiry).validate_python(d)
        for d in [0,.001,1,float('nan')]:
            with self.assertRaises(ValidationError):
                TypeAdapter(tc.TargetDelta).validate_python(d)
        self.assertEqual(tc.Shock(index_shift=-.3,iv_shift_points=60).model_dump(),
                         {'index_shift':-.3,'iv_shift_points':60.})
        with self.assertRaises(ValidationError):
            tc.Shock(index_shift=-30,iv_shift_points=60)

    def test_candidate_shape_and_bounds(self):
        c={'name':'example','trades':[{'instrument_name':P,'amount':-.1}]}
        self.assertEqual(tc.Candidate.model_validate(c).model_dump(),c)
        for bad in [{'name':'','trades':c['trades']},{'name':'x','trades':[]},
                    {'name':'x','trades':c['trades'],'extra':1}]:
            with self.assertRaises(ValidationError):
                tc.Candidate.model_validate(bad)
        with self.assertRaises(ValidationError):
            TypeAdapter(tc.ScreenCandidates).validate_python([c]*4)

    def test_no_loss_of_additive_output_fields(self):
        out=tc.MarketResult.model_validate(market_fixture()).model_dump(mode='json')
        self.assertEqual(out['future_additive_field'],'preserved')
        self.assertEqual(out['index']['price'],50000.)
        self.assertEqual(out['perpetual']['funding_8h'],-.0003)

    def test_screen_refuses_invalid_pass(self):
        with self.assertRaises(ValidationError):
            tc.ScreenCandidate(name='bad',passes_screen=True,rejection_reasons=[])


class MCPContracts(unittest.IsolatedAsyncioTestCase):
    async def test_all_tools_have_documented_input_and_output_schemas(self):
        tools={t.name:t for t in await server.mcp.list_tools()}
        self.assertEqual(set(tools),EXPECTED)
        for name,t in tools.items():
            with self.subTest(name=name):
                self.assertTrue(t.description)
                self.assertIsNotNone(t.outputSchema)
                Draft202012Validator.check_schema(t.inputSchema)
                Draft202012Validator.check_schema(t.outputSchema)
                self.assertTrue(t.annotations.readOnlyHint)
                self.assertFalse(t.annotations.destructiveHint)
                for prop, field in t.inputSchema.get('properties',{}).items():
                    self.assertTrue(field.get('description') or
                        any(arm.get('description') for arm in field.get('anyOf',[])),
                        (name,prop,field))
        schema=tools['simulate_portfolio'].inputSchema
        self.assertEqual(schema['$defs']['Position']['additionalProperties'],False)
        self.assertIn('amount',schema['$defs']['Position']['required'])
        self.assertIn('USD notional',schema['$defs']['Position']['properties']['amount']['description'])

    async def test_all_documented_examples_match_discovered_schemas(self):
        tools={t.name:t for t in await server.mcp.list_tools()}
        data=json.loads((ROOT/'agent_eval_cases.json').read_text())
        cases=data['cases']
        self.assertGreaterEqual(len(cases),12)
        for case in cases:
            self.assertTrue(case['prompt'] and case['expect'])
            for call in case['example_calls']:
                with self.subTest(case=case['id'],tool=call['tool']):
                    Draft202012Validator(tools[call['tool']].inputSchema).validate(call['arguments'])
        guide=agent_guide.usage_guide()
        for example in guide.examples:
            Draft202012Validator(tools[example.tool].inputSchema).validate(example.arguments)
        for step in guide.workflow:
            self.assertLessEqual(set(step.tools),set(tools))

    async def test_mcp_transport_discovery_guide_and_bad_input(self):
        # A fresh stdio client has no conversation context, and calls the real
        # transport rather than importing a tool's implementation directly.
        params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'server.py'),'--stdio'])
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as session:
                init=await session.initialize()
                self.assertIn('get_usage_guide',init.instructions or '')
                discovery=await session.list_tools()
                tools={t.name:t for t in discovery.tools}
                self.assertEqual(set(tools),EXPECTED)
                result=await session.call_tool('get_usage_guide',{})
                self.assertFalse(result.isError,result)
                self.assertIsNotNone(result.structuredContent)
                Draft202012Validator(tools['get_usage_guide'].outputSchema).validate(result.structuredContent)
                self.assertEqual(result.structuredContent['version'],'0.4.0')
                invalid=[
                    ('get_option_quote',{'instrument_name':'BTC_USDC-25DEC26-45000-P'}),
                    ('simulate_portfolio',{'balance_btc':2,'existing_positions':[{'instrument_name':'BTC-PERPETUAL','amount':1}]}),
                    ('stress_portfolio',{'balance_btc':2,'existing_positions':[],'scenarios':[{'index_shift':-30,'iv_shift_points':60}]}),
                ]
                for name,args in invalid:
                    with self.subTest(tool=name):
                        error=await session.call_tool(name,args)
                        self.assertTrue(error.isError,error)

    async def test_mocked_mcp_output_retains_structure_and_units(self):
        with patch.object(server.market,'market_snapshot',return_value=market_fixture()) as fn:
            result=await server.mcp.call_tool('get_market',{})
        fn.assert_called_once()
        # FastMCP's structured result is (unstructured content, structured dict).
        self.assertIsInstance(result,tuple)
        structured=result[1]
        self.assertEqual(structured['future_additive_field'],'preserved')
        self.assertEqual(structured['perpetual']['funding_8h'],-.0003)

    async def test_typed_inputs_reach_unchanged_engine(self):
        # Exercise the MCP boundary; a sentinel exception prevents any HTTP call.
        sentinel=RuntimeError('synthetic engine sentinel')
        with patch.object(server.position_builder,'simulate_portfolio',side_effect=sentinel) as fn:
            with self.assertRaises(Exception):
                await server.mcp.call_tool('simulate_portfolio',{
                    'balance_btc':2,'balance_kind':'equity',
                    'existing_positions':[{'instrument_name':'BTC-PERPETUAL','amount':10000}],
                })
        fn.assert_called_once()
        args=fn.call_args.args
        self.assertEqual(args[:4],(2.,[{'instrument_name':'BTC-PERPETUAL','amount':10000.}],'equity','s:pm'))


if __name__=='__main__':
    unittest.main()
