"""Live connectivity check independent of the MCP SDK."""
import json
from market import market_snapshot, scan_chain, get_quote

if __name__ == '__main__':
    print(json.dumps(market_snapshot(), indent=2))
    result = scan_chain(chain='inverse', side='put', min_days=6, max_days=35, limit=3)
    print(json.dumps(result, indent=2))
    if result['rows']:
        print(json.dumps(get_quote(result['rows'][0]['instrument'], 5.0), indent=2))
    else:
        raise SystemExit('No matching quotes; inspect errors and filters above.')
