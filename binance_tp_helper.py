#!/usr/bin/env python3
"""
Helper function to place TP order with proper tick size and verification
Used by watchdog and executor
"""

def place_tp_order(binance_request, symbol, side, entry, qty, target_pct=0.02):
    """
    Place TP algo order with proper rounding and verification
    
    Args:
        binance_request: Function to make Binance API calls
        symbol: Trading pair (e.g. 'INJUSDT')
        side: Position side ('LONG' or 'SHORT')
        entry: Entry price
        qty: Position quantity
        target_pct: TP percentage (default 2% = 0.02)
    
    Returns:
        dict: {'success': bool, 'algoId': str or None, 'error': str or None}
    """
    
    try:
        # Calculate TP price
        if side == 'LONG':
            tp_price = entry * (1 + target_pct)
            tp_side = 'SELL'
        else:  # SHORT
            tp_price = entry * (1 - target_pct)
            tp_side = 'BUY'
        
        # Get symbol info for proper rounding
        info = binance_request('GET', '/fapi/v1/exchangeInfo', {})
        
        tick_size = 0.01
        qty_step = 0.1
        
        for s in info.get('symbols', []):
            if s['symbol'] == symbol:
                for f in s.get('filters', []):
                    if f['filterType'] == 'PRICE_FILTER':
                        tick_size = float(f['tickSize'])
                    elif f['filterType'] == 'LOT_SIZE':
                        qty_step = float(f['stepSize'])
        
        # Round to tick/step size
        tp_price = round(tp_price / tick_size) * tick_size
        qty_rounded = round(qty / qty_step) * qty_step
        
        # Place TP algo order
        tp_params = {
            'symbol': symbol,
            'side': tp_side,
            'type': 'TAKE_PROFIT',
            'algoType': 'CONDITIONAL',
            'quantity': qty_rounded,
            'price': tp_price,
            'triggerPrice': tp_price,
            'reduceOnly': 'true',
            'workingType': 'CONTRACT_PRICE'
        }
        
        result = binance_request('POST', '/fapi/v1/algoOrder', tp_params)
        
        if 'algoId' in result:
            # Verify order exists
            import time
            time.sleep(0.5)
            
            check = binance_request('GET', '/fapi/v1/openAlgoOrders', {'symbol': symbol})
            orders = check if isinstance(check, list) else []
            
            tp_exists = any(o.get('algoId') == result['algoId'] for o in orders)
            
            if tp_exists:
                return {
                    'success': True,
                    'algoId': result['algoId'],
                    'price': tp_price,
                    'side': tp_side,
                    'error': None
                }
            else:
                return {
                    'success': False,
                    'algoId': None,
                    'error': f"Order placed but not found (algoId {result['algoId']})"
                }
        else:
            return {
                'success': False,
                'algoId': None,
                'error': str(result)
            }
    
    except Exception as e:
        return {
            'success': False,
            'algoId': None,
            'error': str(e)
        }
