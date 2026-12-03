#!/usr/bin/env python3
"""
Offline regression tests for Binance SL Watchdog (`binance_sl_watchdog.py`).
Mocks network calls, Binance requests, alerts, and registry writes.
"""

from __future__ import annotations

import io
import requests
import unittest
from unittest.mock import patch, MagicMock
from contextlib import redirect_stdout

import binance_sl_watchdog as watchdog


class BinanceWatchdogTests(unittest.TestCase):

    def setUp(self):
        self.output = io.StringIO()

    def test_dry_run_mode(self):
        mock_positions = [{
            'symbol': 'BTCUSDT',
            'side': 'LONG',
            'quantity': 1.0,
            'entry_price': 50000.0,
            'unrealized_pnl': 100.0,
            'leverage': 10
        }]
        mock_registry = {
            'version': 1,
            'positions': {
                'BTCUSDT': {
                    'symbol': 'BTCUSDT',
                    'side': 'LONG',
                    'quantity': 1.0,
                    'entry_price': 50000.0,
                    'status': 'active'
                }
            },
            'history': []
        }
        mock_ownership = {
            'owned': ['BTCUSDT'],
            'active': ['BTCUSDT'],
            'frozen': [],
            'manual': []
        }

        with (
            patch.object(watchdog, 'get_open_positions', return_value=mock_positions),
            patch.object(watchdog, 'reconcile_registry', return_value=(mock_registry, mock_ownership)),
            patch.object(watchdog, 'save_registry') as mock_save,
            patch.object(watchdog, 'cleanup_orphans') as mock_cleanup,
            patch.object(watchdog, 'get_symbol_info', return_value={'qty_precision': 3, 'price_precision': 2}),
            patch.object(watchdog, 'place_verified_tp', return_value={'success': True, 'algoId': '123'}),
            patch.object(requests, 'get') as mock_req_get,
            patch.object(watchdog, 'get_supertrend_sl', return_value={'trend': 'LONG', 'st_line': 48000.0}),
            patch.object(watchdog, 'send_ownership_alert') as mock_alert,
            redirect_stdout(self.output),
        ):
            mock_req_get.return_value.json.return_value = {'markPrice': '51000.0'}
            watchdog.watchdog_scan(dry_run=True)
            
            mock_save.assert_not_called()
            mock_alert.assert_not_called()
            self.assertIn("DRY-RUN", self.output.getvalue())

    def test_trend_mismatch_closes_reduce_only(self):
        mock_positions = [{
            'symbol': 'ETHUSDT',
            'side': 'LONG',
            'quantity': 2.0,
            'entry_price': 3000.0,
            'unrealized_pnl': -50.0,
            'leverage': 5
        }]
        mock_registry = {
            'version': 1,
            'positions': {
                'ETHUSDT': {
                    'symbol': 'ETHUSDT',
                    'side': 'LONG',
                    'quantity': 2.0,
                    'entry_price': 3000.0,
                    'status': 'active'
                }
            },
            'history': []
        }
        mock_ownership = {
            'owned': ['ETHUSDT'],
            'active': ['ETHUSDT'],
            'frozen': [],
            'manual': []
        }

        with (
            patch.object(watchdog, 'get_open_positions', return_value=mock_positions),
            patch.object(watchdog, 'reconcile_registry', return_value=(mock_registry, mock_ownership)),
            patch.object(watchdog, 'save_registry'),
            patch.object(watchdog, 'cleanup_orphans'),
            patch.object(watchdog, 'get_symbol_info', return_value={'qty_precision': 2, 'price_precision': 2}),
            patch.object(watchdog, 'place_verified_tp', return_value={'success': True, 'algoId': '456'}),
            patch.object(requests, 'get') as mock_req_get,
            patch.object(watchdog, 'get_supertrend_sl', return_value={'trend': 'SHORT', 'st_line': 3100.0}),
            patch.object(watchdog, 'check_and_close_if_sl_hit', return_value=True) as mock_close,
            redirect_stdout(self.output),
        ):
            mock_req_get.return_value.json.return_value = {'markPrice': '2950.0'}
            watchdog.watchdog_scan(dry_run=False)
            
            mock_close.assert_called_once()
            args, kwargs = mock_close.call_args
            self.assertTrue(kwargs.get('force_close') or len(args) >= 7 and args[6] is True)
            self.assertIn("TREND MISMATCH", self.output.getvalue())

    def test_frozen_position_skipped(self):
        mock_positions = [{
            'symbol': 'SOLUSDT',
            'side': 'LONG',
            'quantity': 10.0,
            'entry_price': 150.0,
            'unrealized_pnl': 10.0,
            'leverage': 5
        }]
        mock_registry = {
            'version': 1,
            'positions': {
                'SOLUSDT': {
                    'symbol': 'SOLUSDT',
                    'side': 'LONG',
                    'quantity': 10.0,
                    'status': 'frozen',
                    'freeze_reason': 'side mismatch'
                }
            },
            'history': []
        }
        mock_ownership = {
            'owned': ['SOLUSDT'],
            'active': [],
            'frozen': ['SOLUSDT'],
            'manual': []
        }

        with (
            patch.object(watchdog, 'get_open_positions', return_value=mock_positions),
            patch.object(watchdog, 'reconcile_registry', return_value=(mock_registry, mock_ownership)),
            patch.object(watchdog, 'save_registry'),
            patch.object(watchdog, 'cleanup_orphans'),
            patch.object(watchdog, 'send_ownership_alert') as mock_alert,
            redirect_stdout(self.output),
        ):
            watchdog.watchdog_scan(dry_run=False)
            
            self.assertIn("FROZEN SOLUSDT", self.output.getvalue())
            mock_alert.assert_called_once()


if __name__ == '__main__':
    unittest.main()
