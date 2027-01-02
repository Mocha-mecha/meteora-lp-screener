import sqlite3
import unittest

import config
import position_monitor


class PositionMonitorTests(unittest.TestCase):
    def test_pair_price_when_sol_is_token_y(self):
        price, mint = position_monitor._pair_price_sol({
            "token_x": {"address": "MEME_MINT"},
            "token_y": {"address": config.SOL_MINT},
            "current_price": 0.002,
        })
        self.assertEqual(mint, "MEME_MINT")
        self.assertAlmostEqual(price, 0.002)

    def test_pair_price_when_sol_is_token_x(self):
        price, mint = position_monitor._pair_price_sol({
            "token_x": {"address": config.SOL_MINT},
            "token_y": {"address": "MEME_MINT"},
            "current_price": 500,
        })
        self.assertEqual(mint, "MEME_MINT")
        self.assertAlmostEqual(price, 0.002)

    def test_non_sol_pair_is_not_monitored_as_meme_sol(self):
        price, mint = position_monitor._pair_price_sol({
            "token_x": {"address": "TOKEN_A"},
            "token_y": {"address": "TOKEN_B"},
            "current_price": 1.25,
        })
        self.assertIsNone(price)
        self.assertIsNone(mint)

    def test_position_formatter_shows_dual_pnl_and_fees(self):
        text = position_monitor._position_text("MEME / SOL", "POOL", {
            "positionAddress": "POSITION",
            "pnlUsd": "12.50",
            "pnlSol": 0.08,
            "pnlPctChange": "4.2",
            "pnlSolPctChange": "3.1",
            "allTimeFees": {"total": {"usd": "2.00", "sol": "0.013"}},
            "unrealizedPnl": {
                "balances": 312.50,
                "balancesSol": "2.0",
                "unclaimedFeeTokenX": {"usd": "0.50", "amountSol": "0.003"},
                "unclaimedFeeTokenY": {"usd": "0.25", "amountSol": "0.002"},
            },
            "minPrice": "0.001",
            "maxPrice": "0.003",
            "isOutOfRange": False,
        })
        self.assertIn("0.08 SOL", text)
        self.assertIn("$12.50 USD", text)
        self.assertIn("Fee belum diklaim", text)
        self.assertIn("IN RANGE", text)

    def test_telegram_settings_persist_wallet_and_thresholds(self):
        kon = sqlite3.connect(':memory:')
        old_wallet = config.WALLET_ADDRESS
        old_warn = config.LPMON_DROP_WARN
        old_critical = config.LPMON_DROP_CRITICAL
        try:
            position_monitor.set_wallet(kon, '11111111111111111111111111111111')
            position_monitor.set_threshold(kon, 'warn', 25)
            position_monitor.set_threshold(kon, 'critical', 45)
            config.WALLET_ADDRESS = ''
            config.LPMON_DROP_WARN = 30
            config.LPMON_DROP_CRITICAL = 50
            position_monitor.muat_pengaturan(kon)
            self.assertEqual(config.WALLET_ADDRESS, '11111111111111111111111111111111')
            self.assertEqual(config.LPMON_DROP_WARN, 25)
            self.assertEqual(config.LPMON_DROP_CRITICAL, 45)
        finally:
            config.WALLET_ADDRESS = old_wallet
            config.LPMON_DROP_WARN = old_warn
            config.LPMON_DROP_CRITICAL = old_critical
            kon.close()

    def test_threshold_order_is_validated(self):
        kon = sqlite3.connect(':memory:')
        try:
            with self.assertRaises(ValueError):
                position_monitor.set_threshold(kon, 'warn', 50)
            with self.assertRaises(ValueError):
                position_monitor.set_threshold(kon, 'critical', 20)
        finally:
            kon.close()

if __name__ == "__main__":
    unittest.main()
