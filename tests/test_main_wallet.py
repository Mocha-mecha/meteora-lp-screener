import sqlite3
import unittest

import main_wallet


class MainWalletTests(unittest.TestCase):
    def test_tables_are_isolated(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE existing_wallet_tracking (address TEXT)")
        main_wallet.init_db(conn)
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        self.assertIn("existing_wallet_tracking", tables)
        self.assertTrue({"mw_settings", "mw_price_state", "mw_rug_history"} <= tables)

    def test_sol_price_orientation(self):
        sol = main_wallet.SOL_MINT
        token_mint = "TokenMint111111111111111111111111111111111"
        # current_price is token Y per token X.
        self.assertEqual(
            main_wallet._sol_price({
                "current_price": 0.00002,
                "token_x": {"address": token_mint},
                "token_y": {"address": sol},
            }),
            0.00002,
        )
        self.assertAlmostEqual(
            main_wallet._sol_price({
                "current_price": 50000,
                "token_x": {"address": sol},
                "token_y": {"address": token_mint},
            }),
            0.00002,
        )

    def test_rejects_non_sol_pair_or_missing_price(self):
        self.assertIsNone(main_wallet._sol_price({
            "current_price": 1,
            "token_x": {"address": "TokenA11111111111111111111111111111111"},
            "token_y": {"address": "TokenB11111111111111111111111111111111"},
        }))
        self.assertIsNone(main_wallet._sol_price({
            "current_price": None,
            "token_x": {"address": "TokenA11111111111111111111111111111111"},
            "token_y": {"address": main_wallet.SOL_MINT},
        }))

    def test_alert_thresholds_and_escalation(self):
        self.assertEqual(main_wallet._alert_level(29.9, 30, 50), 0)
        self.assertEqual(main_wallet._alert_level(30, 30, 50), 1)
        self.assertEqual(main_wallet._alert_level(49.9, 30, 50), 1)
        self.assertEqual(main_wallet._alert_level(50, 30, 50), 2)


if __name__ == "__main__":
    unittest.main()
