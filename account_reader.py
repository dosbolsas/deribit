"""Private BTC account reads: fixed GET allowlist, local credentials, no token storage.

This module is deliberately NOT imported by the public MCP server.
Run only through the separate stdio-only private account entrypoint.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import stat
import time
from datetime import datetime, timezone
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

BASE = 'https://www.deribit.com'
SUMMARY_URI = '/api/v2/private/get_account_summary?currency=BTC&extended=false'
POSITIONS_URI = '/api/v2/private/get_positions?currency=BTC'
ALLOWED = frozenset((SUMMARY_URI, POSITIONS_URI))
CREDENTIAL_FILE = '/etc/deribit-account/credentials.json'
OPTION = re.compile(r'^BTC-\d{1,2}[A-Z]{3}\d{2}-\d+(?:D\d+)?-[CP]$')
FUTURE = re.compile(r'^BTC-(?:PERPETUAL|\d{1,2}[A-Z]{3}\d{2})$')
# Avoid request headers and payloads in HTTP client diagnostics.
for logger in ('httpx', 'httpcore'):
    logging.getLogger(logger).setLevel(logging.WARNING)


class AccountError(RuntimeError):
    """Only sanitized errors reach the MCP client."""


def now_utc():
    return datetime.now(timezone.utc).isoformat()


def credentials():
    """Root-owned regular file; group-readable, never world-readable/writable."""
    try:
        fd = os.open(CREDENTIAL_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, 'r', encoding='utf-8') as f:
            s = os.fstat(f.fileno())
            if (not stat.S_ISREG(s.st_mode) or s.st_uid != 0
                    or s.st_mode & (stat.S_IWGRP | stat.S_IRWXO)
                    or s.st_size > 8192):
                raise ValueError('insecure credentials file')
            obj = json.load(f)
        if not isinstance(obj, dict) or set(obj) != {'client_id','client_secret'}:
            raise ValueError('invalid credentials')
        cid, secret = obj['client_id'], obj['client_secret']
        if (not isinstance(cid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',cid)
                or not isinstance(secret,str) or not 1<=len(secret)<=4096):
            raise ValueError('invalid credentials')
        return cid, secret
    except (OSError,ValueError,TypeError):
        raise AccountError('Private credential file missing, unreadable or insecure. Check VPS configuration; never paste credentials into chat.') from None


def signed_header(uri, client_id, secret, timestamp, nonce):
    """Deribit's REST HMAC formula; empty GET body, exact URI/query string."""
    if uri not in ALLOWED:
        raise AccountError('Private endpoint is not allowed.')
    message = f'{timestamp}\n{nonce}\nGET\n{uri}\n\n'.encode('utf-8')
    sig = hmac.new(secret.encode('utf-8'),message,hashlib.sha256).hexdigest()
    return f'deri-hmac-sha256 id={client_id},ts={timestamp},nonce={nonce},sig={sig}'


def private_get(client, uri, key):
    if uri not in ALLOWED:
        raise AccountError('Private endpoint is not allowed.')
    timestamp=int(time.time()*1000)
    nonce=secrets.token_hex(16)
    auth=signed_header(uri,*key,timestamp,nonce)
    try:
        response=client.get(BASE+uri,headers={'Authorization':auth,'Accept':'application/json','Cache-Control':'no-store'})
        if response.status_code in (401,403):
            raise AccountError('Deribit denied account read; verify key scope, IP allowlist and VPS clock.')
        if response.status_code==429:
            raise AccountError('Deribit account read rate limited; retry later.')
        response.raise_for_status()
        payload=response.json()
    except (httpx.HTTPError,ValueError):
        # Do not expose raw requests, headers, response body, or upstream messages.
        raise AccountError('Deribit private read unavailable; check network, API permissions and clock.') from None
    if not isinstance(payload,dict) or 'error' in payload or 'result' not in payload:
        raise AccountError('Deribit rejected or returned an invalid account read. Verify account:read and trade:read scopes, key IP allowlist and VPS clock.')
    return payload['result'],now_utc()


def number(obj,key,required=False):
    x=obj.get(key)
    if isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x):
        return float(x)
    if required:
        raise AccountError('Deribit returned missing or invalid required account data.')
    return None


class PrivateOutput(BaseModel):
    # Never carry through undocumented upstream fields or identifiers.
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class AccountSummary(PrivateOutput):
    currency: Literal['BTC']='BTC'
    source_url: str=BASE+SUMMARY_URI
    retrieved_at_utc: str
    balance_btc: float=Field(description='Actual exchange-reported BTC balance; not necessarily equity or available funds.')
    equity_btc: float=Field(description='Actual marked BTC equity including position value/P&L; do not add marks again.')
    available_funds_btc: float
    margin_balance_btc: float
    initial_margin_btc: float
    maintenance_margin_btc: float
    initial_margin_utilization_pct: float | None=Field(description='Calculated IM / margin balance x 100; null when margin balance is nonpositive.')
    maintenance_margin_utilization_pct: float | None
    margin_model: str | None=Field(description='Reported Deribit margin model, not changed by this tool.')
    portfolio_margining_enabled: bool | None
    cross_collateral_enabled: bool | None
    total_pl_btc: float | None
    session_upl_btc: float | None
    session_rpl_btc: float | None
    options_value_btc: float | None
    options_delta: float | None
    delta_total: float | None
    options_gamma: float | None
    options_vega: float | None
    options_theta: float | None
    note: str='Exchange-reported current BTC account metrics for the API-key account. Ratios are calculated, not liquidation forecasts. Cross-collateral values may aggregate other currencies. No account IDs or credentials returned.'


class PositionRow(PrivateOutput):
    instrument_name: str
    kind: str
    direction: Literal['buy','sell','zero']
    size_as_reported: float
    signed_amount: float=Field(description='Direction-normalized signed position quantity. Negative short, positive long. Read amount_unit before use.')
    amount_unit: Literal['BTC_option','USD_notional','unknown']
    supported_by_spm_simulator: bool=Field(description='Instrument type supported only; not a claim that the entire account is suitable for hypothetical modeling.')
    price_unit: Literal['BTC_per_contract','USD','unknown']
    average_price: float | None
    mark_price: float | None
    index_price_usd: float | None
    size_currency_btc: float | None
    floating_profit_loss_btc: float | None
    realized_profit_loss_btc: float | None
    total_profit_loss_btc: float | None
    initial_margin_btc: float | None
    maintenance_margin_btc: float | None
    open_orders_margin_btc: float | None
    delta: float | None
    gamma: float | None
    vega: float | None
    theta: float | None
    estimated_liquidation_price_usd: float | None=Field(description='Only when supplied by Deribit; often absent for portfolio margin. Not inferred from a missing field.')


class AccountPositions(PrivateOutput):
    currency: Literal['BTC']='BTC'
    source_url: str=BASE+POSITIONS_URI
    retrieved_at_utc: str
    positions: list[PositionRow]
    unsupported_instruments: list[str]
    note: str='Open positions returned for BTC currency of the API-key account, not all currencies or subaccounts. No open-order inventory. Perpetual/future size is USD notional; BTC option size is underlying BTC notional. Unsupported instruments are not omitted.'


class AccountSnapshot(PrivateOutput):
    summary: AccountSummary
    positions: AccountPositions
    note: str='Two sequential reads, not an atomic account snapshot. Actual exchange metrics are distinct from experimental Position Builder outputs. Never automatically forward private positions/equity to the public plugin or experimental risk API; obtain explicit permission first. Full hypothetical modeling may be inappropriate with unsupported instruments, other collateral, open orders or unmodeled liabilities.'


def optional_bool(obj,key):
    v=obj.get(key)
    return v if isinstance(v,bool) else None


def summary_from(raw, stamp):
    if not isinstance(raw,dict) or raw.get('currency')!='BTC':
        raise AccountError('Invalid BTC account summary.')
    bal=number(raw,'balance',True)
    eq=number(raw,'equity',True)
    available=number(raw,'available_funds',True)
    margin=number(raw,'margin_balance',True)
    im=number(raw,'initial_margin',True)
    mm=number(raw,'maintenance_margin',True)
    if min(im,mm)<0:
        raise AccountError('Deribit returned invalid margin values.')
    model=raw.get('margin_model')
    # Preserve only known documented-style values, not arbitrary response strings.
    if not isinstance(model,str) or not re.fullmatch(r'(?:segregated|cross)_(?:pm|sm)',model):
        model=None
    return AccountSummary(retrieved_at_utc=stamp,balance_btc=bal,equity_btc=eq,available_funds_btc=available,
        margin_balance_btc=margin,initial_margin_btc=im,maintenance_margin_btc=mm,
        initial_margin_utilization_pct=im/margin*100 if margin>0 else None,
        maintenance_margin_utilization_pct=mm/margin*100 if margin>0 else None,
        margin_model=model,portfolio_margining_enabled=optional_bool(raw,'portfolio_margining_enabled'),
        cross_collateral_enabled=optional_bool(raw,'cross_collateral_enabled'),
        total_pl_btc=number(raw,'total_pl'),session_upl_btc=number(raw,'session_upl'),
        session_rpl_btc=number(raw,'session_rpl'),options_value_btc=number(raw,'options_value'),
        options_delta=number(raw,'options_delta'),delta_total=number(raw,'delta_total'),
        options_gamma=number(raw,'options_gamma'),options_vega=number(raw,'options_vega'),
        options_theta=number(raw,'options_theta'))


def positions_from(raw, stamp):
    if not isinstance(raw,list):
        raise AccountError('Invalid BTC positions response.')
    rows=[]
    for p in raw:
        if not isinstance(p,dict):
            raise AccountError('Invalid BTC position row.')
        name,kind,direction=p.get('instrument_name'),p.get('kind'),p.get('direction')
        if (not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.+\-]{1,160}',name)
                or kind not in ('future','option','future_combo','option_combo','spot')
                or direction not in ('buy','sell','zero')):
            raise AccountError('Invalid instrument or direction in BTC positions response.')
        size=number(p,'size',True)
        if (direction=='zero' and size!=0) or (direction=='buy' and size<0):
            raise AccountError('Inconsistent signed position direction.')
        if size==0:
            continue
        amount=abs(size)*(-1 if direction=='sell' else 1)
        is_option=kind=='option' and OPTION.fullmatch(name) is not None
        is_future=kind=='future' and FUTURE.fullmatch(name) is not None
        supported=is_option or (is_future and name=='BTC-PERPETUAL')
        rows.append(PositionRow(instrument_name=name,kind=kind,direction=direction,size_as_reported=size,
            signed_amount=amount,amount_unit='BTC_option' if is_option else 'USD_notional' if is_future else 'unknown',
            supported_by_spm_simulator=supported,price_unit='BTC_per_contract' if is_option else 'USD' if is_future else 'unknown',
            average_price=number(p,'average_price'),mark_price=number(p,'mark_price'),index_price_usd=number(p,'index_price'),
            size_currency_btc=number(p,'size_currency') if is_future else None,
            floating_profit_loss_btc=number(p,'floating_profit_loss'),realized_profit_loss_btc=number(p,'realized_profit_loss'),
            total_profit_loss_btc=number(p,'total_profit_loss'),initial_margin_btc=number(p,'initial_margin'),
            maintenance_margin_btc=number(p,'maintenance_margin'),open_orders_margin_btc=number(p,'open_orders_margin'),
            delta=number(p,'delta'),gamma=number(p,'gamma'),vega=number(p,'vega'),theta=number(p,'theta'),
            estimated_liquidation_price_usd=number(p,'estimated_liquidation_price') if is_future else None))
    return AccountPositions(retrieved_at_utc=stamp,positions=rows,
        unsupported_instruments=[p.instrument_name for p in rows if not p.supported_by_spm_simulator])


def read_account(include_summary=True,include_positions=True):
    key=credentials()
    # No redirect, proxy from environment, raw HTTP logging, or persistent token.
    with httpx.Client(timeout=httpx.Timeout(12.,connect=5.),follow_redirects=False,trust_env=False) as client:
        summary=summary_from(*private_get(client,SUMMARY_URI,key)) if include_summary else None
        positions=positions_from(*private_get(client,POSITIONS_URI,key)) if include_positions else None
    return summary,positions
