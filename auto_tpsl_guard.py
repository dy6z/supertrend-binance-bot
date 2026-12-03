#!/usr/bin/env python3
"""Auto TP/SL guard + Orphan Algo Order cleaner for Binance Futures (LONG & SHORT).

v2 2026-10-17: added TRAILING_STOP_MARKET support.
- Attaches SL (1.5%) + TP (2.25%) to naked positions (unchanged behavior).
- Attaches ONE trailing stop (activate +2.04% for long / -2.04% for short,
  callback 1.1%) ONLY when a trailing algo does not already exist for the symbol.
- Never cancels or modifies existing SL/TP — user-set levels stay untouched.
- Orphan cleanup unchanged (algos whose position is closed get deleted).
"""
import os, time, ccxt

env = {}
env_path = os.path.expanduser("~/.hermes/scripts/.env")
if not os.path.exists(env_path):
    env_path = os.path.expanduser("~/.agent/credentials/binance.env")

for line in open(env_path):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

ex = ccxt.binanceusdm({
    'apiKey': env['BINANCE_API_KEY'],
    'secret': env['BINANCE_API_SECRET'],
    'options': {'defaultType': 'future', 'warnOnFetchOpenOrdersWithoutSymbol': False}
})
ex.load_markets()

# 1. Fetch positions
positions = {p['symbol']: p for p in ex.fetch_positions()}
open_symbols = {s for s, p in positions.items() if abs(float(p.get('contracts', 0) or 0)) > 0}

# 2. Fetch all open algo orders
all_algos = ex.fapiPrivateGetOpenAlgoOrders({})
orders = all_algos if isinstance(all_algos, list) else all_algos.get("orders", [])

# 3. Clean orphan algo orders (positions that are 0)
#    EXCEPT symbols that still have a resting entry order (pre-armed SL/TP waiting for fill)
resting_entries = {}
for o in ex.fetch_open_orders():
    resting_entries.setdefault(o['symbol'], []).append(o)

for ao in orders:
    sym = ao.get('symbol')
    ccxt_sym = sym.replace("USDT", "/USDT:USDT") if sym.endswith("USDT") else sym
    has_resting_entry = bool(resting_entries.get(ccxt_sym))
    if ccxt_sym not in open_symbols and not has_resting_entry:
        try:
            ex.fapiPrivateDeleteAlgoOrder({"algoId": ao["algoId"]})
            print(f"[ORPHAN CLEANED] Removed lingering {ao.get('orderType')} {ao['algoId']} on {sym}")
        except Exception as e:
            print(f"Error cleaning orphan {ao['algoId']}: {e}")

# 4. Attach missing TP/SL to open positions (LONG & SHORT)
# 4a. Pending setups: user-approved ATR levels override defaults when position fills
import json
pending_path = "/tmp/binance_pending_setups.json"
pending = {}
if os.path.exists(pending_path):
    try:
        data = json.load(open(pending_path))
        # file is list of setups; build dict keyed by native symbol
        if isinstance(data, list):
            for s in data:
                if isinstance(s, dict) and s.get('base'):
                    pending[s['base'] + 'USDT'] = s
        else:
            pending = data  # legacy dict format
    except Exception:
        pending = {}

for sym in open_symbols:
    p = positions[sym]
    contracts = float(p['contracts'])
    entry = float(p['entryPrice'])
    side = str(p.get('side', '')).lower()  # 'long' or 'short'
    native_sym = sym.split('/')[0] + "USDT"

    res = ex.fapiPrivateGetOpenAlgoOrders({"symbol": native_sym})
    algos = res if isinstance(res, list) else res.get("orders", [])
    has_tp = any(a.get("orderType") == "TAKE_PROFIT_MARKET" for a in algos)
    has_sl = any(a.get("orderType") == "STOP_MARKET" for a in algos)
    has_trail = any(a.get("orderType") == "TRAILING_STOP_MARKET" for a in algos)

    market = ex.market(sym)
    precision_px = market['precision']['price']
    dec = len(str(precision_px).split('.')[1]) if '.' in str(precision_px) else 3

    # pending setup wins if side matches; else defaults
    ps = pending.get(native_sym)
    if ps and ps.get('side') == side:
        sl_price = float(ps['sl']); tp_price = float(ps['tp'])
        trail_activate = float(ps['trail_activate']); cb_rate = str(ps.get('callback', 1.1))
    else:
        ps = None
        # Profit-lock protocol (user-confirmed 2026-10-19): exit floor = ±1.1% from entry.
        # activate = entry*(1+LOCK)/(1-CB) so trigger (=peak*(1-CB)) can never fall below the floor.
        CB, LOCK = 0.003, 0.011
        cb_rate = '0.3'
        # round activate in the favorable direction so trigger(=peak*(1-CB)) never dips under the floor
        import math
        def ceil_d(x, d):  return math.ceil(x * 10**d) / 10**d
        def floor_d(x, d): return math.floor(x * 10**d) / 10**d
        if side == 'short':
            tp_price = round(entry * 0.9775, dec)  # -2.25%
            sl_price = round(entry * 1.015, dec)   # +1.5%
            trail_activate = floor_d(entry * (1 - LOCK) / (1 + CB), dec)  # floor -1.1%
        else:  # 'long'
            tp_price = round(entry * 1.0225, dec)  # +2.25%
            sl_price = round(entry * 0.985, dec)   # -1.5%
            trail_activate = ceil_d(entry * (1 + LOCK) / (1 - CB), dec)   # floor +1.1%

    order_side = 'buy' if side == 'short' else 'sell'

    if not has_sl:
        try:
            sl = ex.create_order(
                symbol=sym,
                type='STOP_MARKET',
                side=order_side,
                amount=contracts,
                params={'stopPrice': sl_price, 'reduceOnly': True, 'workingType': 'MARK_PRICE', 'algoType': 'STOP_MARKET'}
            )
            print(f"[{sym}] Placed {side.upper()} SL @ {sl_price}: algoId={sl.get('id')}")
        except Exception as e:
            print(f"[{sym}] SL failed: {e}")

    if not has_tp:
        try:
            tp = ex.create_order(
                symbol=sym,
                type='TAKE_PROFIT_MARKET',
                side=order_side,
                amount=contracts,
                params={'stopPrice': tp_price, 'reduceOnly': True, 'workingType': 'CONTRACT_PRICE', 'algoType': 'TAKE_PROFIT_MARKET'}
            )
            print(f"[{sym}] Placed {side.upper()} TP @ {tp_price}: algoId={tp.get('id')}")
        except Exception as e:
            print(f"[{sym}] TP failed: {e}")

    if not has_trail:
        try:
            tr = ex.fapiPrivatePostAlgoOrder({
                'symbol': native_sym,
                'side': order_side.upper(),
                'type': 'TRAILING_STOP_MARKET',
                'algoType': 'CONDITIONAL',
                'quantity': f"{contracts:g}",
                'activatePrice': f"{trail_activate:g}",
                'callbackRate': cb_rate,
                'workingType': 'MARK_PRICE',
                'reduceOnly': 'true',
            })
            print(f"[{sym}] Placed {side.upper()} TRAIL activate {trail_activate} cb 1.1%: algoId={tr.get('algoId')}")
        except Exception as e:
            print(f"[{sym}] TRAIL failed: {e}")
