#!/usr/bin/env python3
"""
Regression tests for autonomous executor safety, locking, ownership, and TP validation.
"""

from __future__ import annotations

import io
import unittest
from unittest.mock import patch, MagicMock
from contextlib import redirect_stdout
from decimal import Decimal

import binance_auto_executor as executor
import binance_auto_ownership as ownership


class AutonomousExecutorRegressionTests(unittest.TestCase):

    def setUp(self):
        self.output = io.StringIO()

    def test_tp_matches_contract(self):
        order = {
            'algoId': '998877',
            'symbol': 'BTCUSDT',
            'side': 'SELL',
            'clientAlgoId': 'stauto-tp-12345',
            'reduceOnly': 'true',
            'workingType': 'CONTRACT_PRICE',
            'orderType': 'TAKE_PROFIT_MARKET',
            'algoStatus': 'NEW',
            'quantity': '1.5',
            'triggerPrice': '52000.00'
        }
        self.assertTrue(executor.tp_matches(order, 'BTCUSDT', 'SELL', '1.5', '52000.00', 'stauto-tp-12345'))
        # Fail on wrong reduceOnly
        bad_ro = dict(order, reduceOnly='false')
        self.assertFalse(executor.tp_matches(bad_ro, 'BTCUSDT', 'SELL', '1.5', '52000.00', 'stauto-tp-12345'))
        # Fail on wrong side
        bad_side = dict(order, side='BUY')
        self.assertFalse(executor.tp_matches(bad_side, 'BTCUSDT', 'SELL', '1.5', '52000.00', 'stauto-tp-12345'))

    def test_registry_file_locking_helpers(self):
        with ownership.file_lock(ownership._lock_path(ownership.REGISTRY_FILE), exclusive=False):
            reg = ownership.load_registry()
            self.assertIn('version', reg)


class EntryFailureTests(unittest.TestCase):
    precision = {'qty_step': '0.1', 'qty_precision': 1, 'tick_size': '0.01', 'price_precision': 2}

    def run_entry(self, api, leverage=True):
        with (patch.object(executor, 'binance_request', side_effect=api),
              patch.object(executor, 'set_leverage', return_value=leverage),
              patch.object(executor, 'load_registry', return_value={'positions': {}}),
              patch.object(executor, 'save_registry'),
              patch.object(executor.time, 'sleep'), redirect_stdout(io.StringIO())):
            return executor.execute_market_order('TESTUSDT', 'BUY', 1.29, self.precision)

    def test_leverage_failure_never_places_entry(self):
        def api(*args):
            self.fail('API reached after leverage failure')
        self.assertIsNone(self.run_entry(api, False))

    def test_entry_timeout_is_queried_not_resubmitted(self):
        calls = []
        def api(method, endpoint, params):
            calls.append((method, endpoint))
            raise TimeoutError('mock timeout')
        self.assertIsNone(self.run_entry(api))
        self.assertEqual(calls, [('POST', '/fapi/v1/order'), ('GET', '/fapi/v1/order')])

    def test_tp_failure_returns_explicit_unprotected_result(self):
        def api(method, endpoint, params):
            if endpoint == '/fapi/v1/order':
                return {'orderId': 1, 'status': 'FILLED', 'executedQty': '1.2', 'avgPrice': '10'}
            if method == 'GET':
                return []
            return {'code': -2021}
        result = self.run_entry(api)
        self.assertFalse(result['tp_ok'])
        self.assertEqual(result['quantity'], 1.2)
        self.assertIsNone(result['tp_algo_id'])

    def test_filled_entry_and_tp_readback(self):
        placed = {}
        def api(method, endpoint, params):
            if endpoint == '/fapi/v1/order':
                return {'orderId': 1, 'status': 'FILLED', 'executedQty': '1.2', 'avgPrice': '10'}
            if method == 'POST':
                placed.update(params)
                return {'algoId': 2}
            return [dict(placed, algoId=2, orderType=placed['type'], algoStatus='NEW')]
        result = self.run_entry(api)
        self.assertTrue(result['tp_ok'])
        self.assertEqual(placed['quantity'], '1.2')

    def test_nonfilled_entry_never_places_tp(self):
        calls = []
        def api(method, endpoint, params):
            calls.append(endpoint)
            return {'orderId': 1, 'status': 'NEW', 'executedQty': '0'}
        self.assertIsNone(self.run_entry(api))
        self.assertEqual(calls, ['/fapi/v1/order', '/fapi/v1/order'])

    def test_nonfinite_distance_and_stale_scan_rejected(self):
        for value in [float('nan'), float('inf'), -1, None]:
            self.assertFalse(ownership.valid_st_distance(value))
        self.assertFalse(ownership.signal_is_fresh({'last_success_scan': '2020-01-01T00:00:00Z'}))


if __name__ == '__main__':
    unittest.main()
