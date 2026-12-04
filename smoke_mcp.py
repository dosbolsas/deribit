"""Live synthetic-only MCP integration check for the published v0.4 contracts.

All financial tools are invoked through a fresh stdio MCP session. The source
and the portfolio are hypothetical/public. Never reads an account or trades.
"""
import asyncio
import sys
from pathlib import Path
from datetime import datetime, timezone

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent


async def main():
    params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'server.py'),'--stdio'])
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            init=await session.initialize()
            assert 'get_usage_guide' in init.instructions, init
            tools={t.name:t for t in (await session.list_tools()).tools}
            assert len(tools)==13
            seen=set()

            async def call(name,args=None):
                args=args or {}
                Draft202012Validator(tools[name].inputSchema).validate(args)
                result=await session.call_tool(name,args)
                assert not result.isError,(name,result.content)
                assert result.structuredContent is not None,name
                out=result.structuredContent
                Draft202012Validator(tools[name].outputSchema).validate(out)
                seen.add(name)
                print(f'{name}: structured response validated',flush=True)
                return out

            guide=await call('get_usage_guide')
            assert guide['version']=='0.4.0'
            m=await call('get_market')
            assert m['index']['price']>0
            iv=await call('get_iv_rank')
            assert iv['latest_dvol_index_points']>0
            rv=await call('get_realized_volatility')
            assert rv['windows_days']
            surface=await call('get_volatility_surface',{'min_days':6,'max_days':60,'limit':4})
            assert surface['expiries']
            scan=await call('scan_options',{'side':'put','min_days':6,'max_days':60,
                'min_otm_pct':5,'max_otm_pct':25,'quantity_btc':.1,'limit':10})
            assert scan['rows'],scan['errors']
            # Select an active instrument rather than a fixed date or strike.
            row=min(scan['rows'],key=lambda x:abs(x['days_to_expiry']-21)+abs(x['otm_pct_spot']-15))
            instrument=row['instrument']
            day=row['expiry_utc'][:10]
            chain=await call('get_options_chain',{'expiry':day,'limit':3})
            assert chain['total_strikes']>0
            q=await call('get_option_quote',{'instrument_name':instrument,'quantity_btc':.1})
            assert q['fresh_and_open'] and q['sell_estimate']['full_size_available_in_returned_depth']
            delta=await call('find_by_delta',{'target_delta':-.2,'expiry':day,
                'limit':1,'verify_count':3,'quantity_btc':.1})
            assert delta['verified_count']>0,delta['errors']
            # Existing perp requires equity including marked futures P&L.
            portfolio=[{'instrument_name':instrument,'amount':-.1},
                       {'instrument_name':'BTC-PERPETUAL','amount':10000.}]
            sim=await call('simulate_portfolio',{'balance_btc':2,'balance_kind':'equity',
                'existing_positions':portfolio,'index_shifts':[-.3,0,.5],'include_elp':False})
            assert sim['current']['maintenance_margin_pct'] is not None
            candidates=[{'name':'synthetic put','trades':[{'instrument_name':instrument,'amount':-.1}]},
                        {'name':'synthetic perp','trades':[{'instrument_name':'BTC-PERPETUAL','amount':10000.}]}]
            compare=await call('compare_portfolios',{'balance_btc':2,'balance_kind':'equity',
                'existing_positions':[],'candidates':candidates,'include_elp':False,'index_shifts':[-.3,0,.5]})
            assert all(not c.get('error') for c in compare['candidates']),compare
            stress=await call('stress_portfolio',{'balance_btc':2,'balance_kind':'equity',
                'existing_positions':portfolio,'scenarios':[{'index_shift':-.3,'iv_shift_points':60}],
                'include_margin':True})
            assert len(stress['scenarios'])==2 and all(r['risk_status'] not in ('unknown','margin_not_evaluated') for r in stress['scenarios'])
            local=await call('stress_portfolio',{'balance_btc':2,'balance_kind':'equity',
                'existing_positions':portfolio,'scenarios':[{'index_shift':-.3,'iv_shift_points':60}],
                'include_margin':False})
            assert all(r['risk_status']=='margin_not_evaluated' for r in local['scenarios'])
            screen=await call('screen_income_candidates',{'balance_btc':2,'balance_kind':'equity',
                'existing_positions':[],'candidates':candidates[:1],'max_stress_loss_btc':.1})
            assert len(screen['candidates'])==1 and screen['candidates'][0].get('scenarios'),screen
            assert all(r['risk_status'] not in ('unknown','margin_not_evaluated') for r in screen['candidates'][0]['scenarios'])
            assert seen==set(tools),set(tools)-seen
            print('All 13 live MCP contracts validated, using synthetic positions only.',flush=True)


if __name__=='__main__':
    asyncio.run(main())
