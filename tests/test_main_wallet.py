import unittest
from unittest.mock import patch

import db
import main
import main_wallet
import notify


class MainWalletTests(unittest.TestCase):
    def test_tables_are_isolated(self):
        conn = db.buka(":memory:")
        legacy_wallet = "11111111111111111111111111111111"
        db.wallet_tambah(conn, legacy_wallet, "Wallet Tracking lama")
        main_wallet.init_db(conn)
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        self.assertIn("wallet", tables)
        self.assertIn("wallet_pos", tables)
        self.assertTrue({"mw_settings", "mw_price_state", "mw_rug_history"} <= tables)
        self.assertEqual(db.wallet_daftar(conn)[0][0], legacy_wallet)
        conn.close()

    def test_main_wallet_address_is_separate_from_wallet_tracking(self):
        conn = db.buka(":memory:")
        main_wallet.init_db(conn)
        tracked_address = "11111111111111111111111111111111"
        main_address = "22222222222222222222222222222222"
        db.wallet_tambah(conn, tracked_address, "Wallet Tracking")
        main_wallet._save_setting(conn, "pending", "wallet")
        reply = main_wallet.handle_input(conn, main_address)
        self.assertIn(main_address, reply[0])
        self.assertEqual(main_wallet._setting(conn, "wallet"), main_address)
        self.assertEqual([row[0] for row in db.wallet_daftar(conn)], [tracked_address])
        conn.close()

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

    def test_incomplete_rugcheck_data_is_not_reported_as_safe(self):
        summary, error = main_wallet._rug_summary({
            "token": {"supply": 1_000_000, "mintAuthority": None, "freezeAuthority": None},
            "risks": [],
        })
        self.assertIsNone(error)
        self.assertIn("data tidak lengkap", summary.lower())
        self.assertNotIn("bukan jaminan aman", summary.lower())

    def test_alert_thresholds_and_escalation(self):
        self.assertEqual(main_wallet._alert_level(29.9, 30, 50), 0)
        self.assertEqual(main_wallet._alert_level(30, 30, 50), 1)
        self.assertEqual(main_wallet._alert_level(49.9, 30, 50), 1)
        self.assertEqual(main_wallet._alert_level(50, 30, 50), 2)

    def test_warning_runs_rugcheck_even_when_position_is_in_range(self):
        conn = db.buka(":memory:")
        main_wallet.init_db(conn)
        wallet_address = "11111111111111111111111111111111"
        token_mint = "TokenMint111111111111111111111111111111111"
        pool_address = "PoolAddress1111111111111111111111111111111"
        main_wallet._save_setting(conn, "wallet", wallet_address)
        position = {
            "poolAddress": pool_address,
            "tokenXMint": token_mint,
            "tokenYMint": main_wallet.SOL_MINT,
            "poolPrice": 0.00002,
            "outOfRange": False,
        }
        portfolio = {"pools": [position]}
        sent = []
        with patch.object(main_wallet, "_open_portfolio", return_value=portfolio), patch.object(main_wallet, "_rug_check", return_value="RugCheck report") as rug, patch.object(notify, "kirim", side_effect=lambda message: sent.append(message) or True):
            main_wallet._save_setting(conn, "last_monitor", "0")
            main_wallet.monitor(conn)  # establish baseline
            position["poolPrice"] = 0.000014  # 30% drop, still IN RANGE
            main_wallet._save_setting(conn, "last_monitor", "0")
            main_wallet.monitor(conn)
            self.assertEqual(rug.call_count, 1)
            self.assertIn("PRICE WARNING", sent[0])
            self.assertIn("IN RANGE", sent[0])
            self.assertIn("Penurunan: -30.00%", sent[0])
            main_wallet._save_setting(conn, "last_monitor", "0")
            main_wallet.monitor(conn)  # same threshold must not spam
            self.assertEqual(rug.call_count, 1)
            self.assertEqual(len(sent), 1)
            position["poolPrice"] = 0.000009  # escalation to critical
            main_wallet._save_setting(conn, "last_monitor", "0")
            main_wallet.monitor(conn)
            self.assertEqual(rug.call_count, 2)
            self.assertIn("PRICE CRITICAL", sent[1])
        conn.close()

    def test_main_wallet_is_registered_as_single_new_command(self):
        conn = db.buka(":memory:")
        main_wallet.init_db(conn)
        text, markup = main._jalankan_perintah(conn, {}, "mainaddress", [])
        self.assertIn("MAIN WALLET", text)
        self.assertIn("mw:overview", str(markup))
        self.assertIn("mainaddress", main._PERINTAH)
        self.assertIn("mainaddress", [cmd for cmd, _ in main.MENU_PERINTAH])
        for cmd, _ in main.MENU_PERINTAH:
            self.assertRegex(cmd, r"^[a-z0-9_]{1,32}$")
        help_text, _ = main._cmd_help(conn, {}, [])
        self.assertIn("/mainaddress", help_text)
        with patch.object(notify, "kirim") as mock_kirim:
            main.tangani_pesan(conn, {}, "/mainAddress")
            self.assertTrue(mock_kirim.called)
            self.assertIn("MAIN WALLET", mock_kirim.call_args.args[0])
        conn.close()


if __name__ == "__main__":
    unittest.main()
