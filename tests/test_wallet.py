import io
import logging
import time
import unittest

import config
import db
import jupiter
import main
import meteora
import net
import notify
import rugcheck
import wallet


def _addr(awalan, panjang=44):
    bersih = awalan.replace("l", "L").replace("O", "o").replace("I", "i").replace("0", "o")
    return (bersih + "1" * panjang)[:panjang]


class TestWalletDanRegresi(unittest.TestCase):
    def setUp(self):
        self.kon = db.buka(":memory:")
        self.status = {
            "mulai": time.time(),
            "siklus_terakhir": time.time(),
            "jumlah_pool": 0,
            "jumlah_lolos": 0,
            "jumlah_kandidat": 0,
            "pools": [],
            "offset": None,
            "polling_aktif": False,
            "terakhir_selang": 0.0,
            "scan_berjalan": False,
        }
        self.terkirim = []
        self.diubah = []
        self.jawaban = []

        self._orig = {
            "kirim": notify.kirim,
            "ubah": notify.ubah_pesan,
            "jawab": notify.jawab_callback,
            "panggil": notify._panggil,
            "get_json": net.get_json,
            "get_json_status": net.get_json_status,
            "ambil_pool": meteora.ambil_pool,
            "cari_simbol": meteora.cari_simbol,
            "ambil_token": jupiter.ambil_token,
            "ambil_laporan": rugcheck.ambil_laporan,
            "allowed": config.TELEGRAM_ALLOWED_IDS,
            "chat_id": config.TELEGRAM_CHAT_ID,
            "token": config.TELEGRAM_TOKEN,
            "wallet_maks": config.WALLET_MAKS,
            "hal_maks": config.WALLET_HALAMAN_MAKS,
        }
        net._CACHE.clear()
        notify.kirim = lambda teks, chat_id=None, reply_markup=None, parse_mode=None: (
            self.terkirim.append((teks, reply_markup, parse_mode)) or True
        )
        notify.ubah_pesan = lambda chat_id, msg_id, teks, reply_markup=None, parse_mode=None: (
            self.diubah.append((chat_id, msg_id, teks, reply_markup, parse_mode)) or True
        )
        notify.jawab_callback = lambda cb_id, teks=None: self.jawaban.append((cb_id, teks)) or True

    def tearDown(self):
        notify.kirim = self._orig["kirim"]
        notify.ubah_pesan = self._orig["ubah"]
        notify.jawab_callback = self._orig["jawab"]
        notify._panggil = self._orig["panggil"]
        net.get_json = self._orig["get_json"]
        net.get_json_status = self._orig["get_json_status"]
        meteora.ambil_pool = self._orig["ambil_pool"]
        meteora.cari_simbol = self._orig["cari_simbol"]
        jupiter.ambil_token = self._orig["ambil_token"]
        rugcheck.ambil_laporan = self._orig["ambil_laporan"]
        config.TELEGRAM_ALLOWED_IDS = self._orig["allowed"]
        config.TELEGRAM_CHAT_ID = self._orig["chat_id"]
        config.TELEGRAM_TOKEN = self._orig["token"]
        config.WALLET_MAKS = self._orig["wallet_maks"]
        config.WALLET_HALAMAN_MAKS = self._orig["hal_maks"]
        db.reset_filter(self.kon)
        self.kon.close()

    def test_01_tambah_hapus_duplikat_invalid_dan_batas(self):
        w1 = _addr("WhaleA")
        p1 = _addr("PoolA")
        net.get_json_status = lambda url, **kw: ({"pools": [{"poolAddress": p1}], "hasNext": False}, 200)

        # Invalid base58
        ok, msg = main._tambah_wallet_proses(self.kon, "bukan-wallet Label")
        self.assertFalse(ok)
        self.assertIn("tidak valid", msg)

        # Valid
        ok, _ = main._tambah_wallet_proses(self.kon, f"{w1} WhaleA")
        self.assertTrue(ok)
        self.assertEqual(len(db.wallet_daftar(self.kon)), 1)

        # Duplikat
        ok, msg = main._tambah_wallet_proses(self.kon, f"{w1} Duplikat")
        self.assertFalse(ok)
        self.assertIn("sudah ada", msg)

        # Batas WALLET_MAKS
        config.WALLET_MAKS = 1
        ok, msg = main._tambah_wallet_proses(self.kon, f"{_addr('WhaleB')} WhaleB")
        self.assertFalse(ok)
        self.assertIn("maksimal", msg)

        # Hapus membersihkan wallet dan wallet_pos
        main.tangani_callback(self.kon, self.status, {
            "id": "c1", "chat_id": "1", "message_id": 10, "data": f"w:del:ok:{w1}",
        })
        self.assertEqual(db.wallet_daftar(self.kon), [])
        self.assertEqual(db.pos_ambil(self.kon, w1), set())

    def test_02_baseline_tanpa_notifikasi(self):
        w1 = _addr("WhaleBase")
        p1 = _addr("PoolBase")
        net.get_json_status = lambda url, **kw: ({"pools": [{"poolAddress": p1}], "hasNext": False}, 200)

        ok, _ = main._tambah_wallet_proses(self.kon, f"{w1} Base")
        self.assertTrue(ok)
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})
        self.assertEqual(self.terkirim, [])

        net.get_json = lambda url, **kw: (
            {"pools": [{"poolAddress": p1, "tokenX": "ABC", "tokenY": "SOL", "balances": "100"}], "hasNext": False}
            if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(self.terkirim, [])

    def test_03_pool_baru_sekali_dan_retry_jika_telegram_gagal(self):
        w1 = _addr("WhaleNew")
        p1, p2 = _addr("PoolOne"), _addr("PoolTwo")
        db.wallet_tambah(self.kon, w1, "New")
        db.pos_ganti(self.kon, w1, {p1})

        self.status["pools"] = [{"alamat": p2, "tvl": 12_400.0}]
        net.get_json = lambda url, **kw: (
            {
                "pools": [
                    {"poolAddress": p1, "tokenX": "OLD", "tokenY": "SOL", "balances": "100"},
                    {"poolAddress": p2, "tokenX": "ABC", "tokenY": "SOL", "balances": "350"},
                ],
                "hasNext": False,
            }
            if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )

        # Gagal kirim -> p2 tidak disimpan di wallet_pos
        notify.kirim = lambda *a, **kw: False
        _, notif = main.siklus_wallet(self.kon, self.status)
        self.assertEqual(notif, 0)
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})

        # Sukses kirim -> terkirim 1x
        notify.kirim = lambda teks, chat_id=None, reply_markup=None, parse_mode=None: (
            self.terkirim.append((teks, reply_markup, parse_mode)) or True
        )
        _, notif = main.siklus_wallet(self.kon, self.status)
        self.assertEqual(notif, 1)
        self.assertEqual(len(self.terkirim), 1)
        self.assertIn("ABC-SOL", self.terkirim[0][0])
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1, p2})

        # Siklus berikutnya tidak mengulang
        _, notif = main.siklus_wallet(self.kon, self.status)
        self.assertEqual(notif, 0)
        self.assertEqual(len(self.terkirim), 1)

    def test_04_gagal_atau_terpotong_tidak_ubah_wallet_pos(self):
        w1 = _addr("WhaleErr")
        p1 = _addr("PoolKeep")
        db.wallet_tambah(self.kon, w1, "Err")
        db.pos_ganti(self.kon, w1, {p1})

        # Gagal API
        net.get_json = lambda url, **kw: None
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})
        self.assertEqual(self.terkirim, [])

        # Terpotong di halaman terakhir (hasNext=True pada halaman WALLET_HALAMAN_MAKS)
        config.WALLET_HALAMAN_MAKS = 1
        net.get_json = lambda url, **kw: {"pools": [], "hasNext": True}
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})
        self.assertEqual(self.terkirim, [])

    def test_05_ditutup_lalu_dibuka_lagi_notifikasi_lagi(self):
        w1 = _addr("WhaleReopen")
        p1 = _addr("PoolCycle")
        db.wallet_tambah(self.kon, w1, "Cycle")
        db.pos_ganti(self.kon, w1, {p1})

        # Ditutup (kosong)
        net.get_json = lambda url, **kw: (
            {"pools": [], "hasNext": False} if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(db.pos_ambil(self.kon, w1), set())

        # Dibuka lagi
        net.get_json = lambda url, **kw: (
            {"pools": [{"poolAddress": p1, "tokenX": "RE", "tokenY": "SOL", "balances": "200"}], "hasNext": False}
            if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(len(self.terkirim), 1)
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})

    def test_06_winrate_sampel_dan_nol(self):
        wr5 = wallet.hitung_winrate([{"pnl_usd": 10}, {"pnl_usd": 5}, {"pnl_usd": 1}, {"pnl_usd": -2}, {"pnl_usd": 0}])
        self.assertEqual(wr5["teks"], "60% (3/5 pool, 90h)")

        wr4 = wallet.hitung_winrate([{"pnl_usd": 10}] * 4)
        self.assertEqual(wr4["teks"], "n/a (4 pool)")

        wr0 = wallet.hitung_winrate([])
        self.assertEqual(wr0["teks"], "n/a (0 pool)")
        self.assertEqual(wr0["pnl_total"], 0)

    def test_07_tvl_memori_fallback_batas_dan_tidak_ditemukan(self):
        p_mem = _addr("PoolMem")
        p_missing = _addr("PoolMiss")
        p_api = [_addr(f"PoolApi{i}") for i in range(12)]

        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            if p_missing in url:
                return None
            return {"tvl": 4_200.0}

        net.get_json = fake_get
        indeks = {p_mem: 15_000.0}
        anggaran = {"sisa": wallet.TVL_FALLBACK_MAKS}

        # Dari memori: 0 API call
        self.assertEqual(wallet.tvl_pool(p_mem, indeks, anggaran), 15_000.0)
        self.assertEqual(len(calls), 0)

        # Fallback dibatasi 10 API calls
        for p in p_api:
            wallet.tvl_pool(p, indeks, anggaran)
        self.assertEqual(len(calls), 10)
        self.assertIsNone(wallet.tvl_pool(p_missing, indeks, {"sisa": 1}))
        self.assertEqual(main._fmt_usd_pendek(None), "-")

    def test_08_label_xss_dan_callback_data_bawah_64_byte(self):
        w1 = _addr("WhaleXss")
        p1 = _addr("PoolXss")
        db.wallet_tambah(self.kon, w1, "<b>Whale&Co</b>")
        net.get_json = lambda url, **kw: (
            {
                "pools": [{"poolAddress": p1, "tokenX": "<X>", "tokenY": "S&L", "balances": "500", "pnlPctChange": "2.5"}],
                "hasNext": False,
            }
            if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )
        teks, kb = main._kartu_wallet(self.kon, self.status, w1)
        self.assertIn("&lt;b&gt;Whale&amp;Co&lt;/b&gt;", teks)
        self.assertIn("&lt;X&gt;-S&amp;L", teks)

        _, kb_panel = main._panel_wallet(self.kon)
        for markup in (kb, kb_panel):
            for row in markup["inline_keyboard"]:
                for btn in row:
                    if "callback_data" in btn:
                        self.assertLessEqual(len(btn["callback_data"].encode()), 64, btn)

    def test_09_akses_pengguna_tidak_berwenang_dan_log_aman(self):
        config.TELEGRAM_CHAT_ID = "100"
        config.TELEGRAM_ALLOWED_IDS = {"111"}
        config.TELEGRAM_TOKEN = "999999:RAHASIA_TOKEN"
        w1 = _addr("WhalePriv")

        notify._panggil = lambda metode, payload=None, timeout=None: {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 100},
                        "from": {"id": 222},
                        "date": int(time.time()),
                        "text": f"/wallet_tambah {w1} Penyusup",
                    },
                },
                {
                    "update_id": 2,
                    "callback_query": {
                        "id": "cb9",
                        "from": {"id": 222},
                        "message": {"chat": {"id": 100}, "message_id": 5},
                        "data": "w:home",
                    },
                },
                {
                    "update_id": 3,
                    "message": {
                        "chat": {"id": 100},
                        "from": {"id": 111},
                        "date": int(time.time()),
                        "text": "/wallet",
                    },
                },
            ],
        }

        events, _, ok = notify.ambil_interaksi(timeout=0)
        self.assertTrue(ok)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["teks"], "/wallet")

        # Pastikan tidak ada token atau alamat wallet tercetak di log saat perintah & callback diproses
        buf = io.StringIO()
        handler = logging.StreamHandler(buf)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            net.get_json_status = lambda url, **kw: ({"pools": [], "hasNext": False}, 200)
            main.tangani_pesan(self.kon, self.status, f"/wallet_tambah {w1} Aman")
            main.tangani_callback(self.kon, self.status, {
                "id": "c", "chat_id": "100", "message_id": 1, "data": f"w:open:{w1}",
            })
        finally:
            root.removeHandler(handler)
        isi_log = buf.getvalue()
        self.assertNotIn("RAHASIA_TOKEN", isi_log)
        self.assertNotIn(w1, isi_log)

    def test_10_notif_off_tetap_perbarui_wallet_pos(self):
        w1 = _addr("WhaleMute")
        p1 = _addr("PoolMute")
        db.wallet_tambah(self.kon, w1, "Mute")
        db.pengaturan_simpan(self.kon, "notif_wallet", 0.0)
        net.get_json = lambda url, **kw: (
            {"pools": [{"poolAddress": p1, "tokenX": "M", "tokenY": "SOL", "balances": "100"}], "hasNext": False}
            if "/portfolio/open" in url else {"pools": [], "hasNext": False}
        )
        main.siklus_wallet(self.kon, self.status)
        self.assertEqual(self.terkirim, [])
        self.assertEqual(db.pos_ambil(self.kon, w1), {p1})

    def test_11_regresi_screening_lp(self):
        pool = {
            "alamat": _addr("PoolLP"),
            "nama": "TEST-SOL",
            "simbol": "TEST",
            "mint": _addr("MintLP"),
            "mint_quote": config.SOL_MINT,
            "tvl": 20_000.0,
            "mcap": 400_000.0,
            "fee_tvl_30m": 1.5,
            "volume_24h": 80_000.0,
            "bin_step": 100,
            "dibuat": time.time() - 3600,
        }
        meteora.ambil_pool = lambda: [pool]
        meteora.cari_simbol = lambda _s: [pool]
        jupiter.ambil_token = lambda _m: {"stats1h": {"priceChange": 3.0}, "stats24h": {"priceChange": 40.0}}
        rugcheck.ambil_laporan = lambda _m: {
            "token": {"supply": 1_000_000, "mintAuthority": None, "freezeAuthority": None},
            "risks": [],
            "score_normalised": 10,
            "knownAccounts": {},
            "topHolders": [{"owner": "h1", "pct": 5.0}],
            "creatorBalance": 0,
            "creator": "dev1",
            "insiderNetworks": [],
        }

        j, lolos, kand = main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual((j, lolos, kand), (1, 1, 0))
        self.assertTrue(self.terkirim[0][0].startswith("🚨 SINYAL LP [TERVALIDASI]"))


if __name__ == "__main__":
    unittest.main()
