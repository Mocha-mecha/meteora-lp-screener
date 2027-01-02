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


if __name__ == "__main__":
    unittest.main()
