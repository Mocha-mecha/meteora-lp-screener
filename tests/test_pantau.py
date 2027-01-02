import io
import logging
import os
import tempfile
import time
import unittest

import checks
import config
import db
import jupiter
import main
import meteora
import notify
import rugcheck


def _addr(awalan, panjang=44):
    bersih = awalan.replace("l", "L").replace("O", "o").replace("I", "i").replace("0", "o")
    return (bersih + "1" * panjang)[:panjang]


def _fixture_pantau(sekarang=None):
    sekarang = int(time.time()) if sekarang is None else int(sekarang)
    pool = {
        "alamat": _addr("PooLPantau"),
        "nama": "AKU-SOL",
        "simbol": "AKU",
        "mint": _addr("MintPantau"),
        "mint_quote": config.SOL_MINT,
        "tvl": 20_000.0,
        "mcap": 200_000.0,
        "fee_tvl_30m": 0.4,  # di bawah LP 1.0%, sehingga belum sinyal LP
        "volume_24h": 40_000.0,
        "bin_step": 100,
        "dibuat": sekarang - 5 * 3600,
        "holders": 110,
        "vol_kumulatif": 100_000.0,
    }
    snap = {
        "vol": [
            (sekarang - 75 * 60, 88_000.0),  # 1j sebelumnya: 97_000 - 88_000 = 9_000 -> rata 2_250/15m
            (sekarang - 15 * 60, 91_000.0),  # 15m terakhir: 100_000 - 91_000 = 9_000 -> 4.0x rata-rata!
        ],
        "token": [
            (sekarang - 60 * 60, 100, 20.0),  # holder naik +10%, T10 baseline 20.0
        ],
    }
    # Koreksi agar dv_1j = v15 - v75 = 9_000 (rata 2_250) dan dv_15 = 100_000 - 91_000 = 9_000 -> 4.0x
    snap["vol"] = [
        (sekarang - 75 * 60, 82_000.0),
        (sekarang - 15 * 60, 91_000.0),
    ]
    jup = {
        "stats1h": {"priceChange": 2.1, "buyVolume": 15_000.0, "sellVolume": 10_000.0},
        "stats24h": {"priceChange": 15.0},
    }
    rug = {
        "token": {"supply": 1_000_000, "mintAuthority": None, "freezeAuthority": None},
        "risks": [],
        "score_normalised": 10,
        "knownAccounts": {},
        "topHolders": [{"owner": "h1", "pct": 20.5}],
        "creatorBalance": 0,
        "creator": "dev1",
        "insiderNetworks": [],
    }
    return sekarang, pool, snap, jup, rug


class TestPantau(unittest.TestCase):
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
            "ambil_pool": meteora.ambil_pool,
            "cari_simbol": meteora.cari_simbol,
            "ambil_token": jupiter.ambil_token,
            "ambil_laporan": rugcheck.ambil_laporan,
            "allowed": config.TELEGRAM_ALLOWED_IDS,
            "chat_id": config.TELEGRAM_CHAT_ID,
            "token": config.TELEGRAM_TOKEN,
        }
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
        meteora.ambil_pool = self._orig["ambil_pool"]
        meteora.cari_simbol = self._orig["cari_simbol"]
        jupiter.ambil_token = self._orig["ambil_token"]
        rugcheck.ambil_laporan = self._orig["ambil_laporan"]
        config.TELEGRAM_ALLOWED_IDS = self._orig["allowed"]
        config.TELEGRAM_CHAT_ID = self._orig["chat_id"]
        config.TELEGRAM_TOKEN = self._orig["token"]
        self.kon.close()

    def test_01_cek_pantau_lolos_dan_tolak_tiap_kondisi(self):
        t, pool, snap, jup, rug = _fixture_pantau()
        ok, ringkas = checks.cek_pantau({"pool": pool, "jupiter": jup, "rugcheck": rug}, snap, sekarang=t)
        self.assertTrue(ok, ringkas)

        # 1. Dasar gagal (TVL terlalu rendah)
        p_bad = {**pool, "tvl": 100.0}
        ok, al = checks.cek_pantau({"pool": p_bad, "jupiter": jup, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("TVL", al)

        # 2. Volume gagal
        p_lowvol = {**pool, "vol_kumulatif": 92_000.0}
        ok, al = checks.cek_pantau({"pool": p_lowvol, "jupiter": jup, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("volume", al)

        # 3. Holder gagal
        p_lowhold = {**pool, "holders": 101}
        ok, al = checks.cek_pantau({"pool": p_lowhold, "jupiter": jup, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("holder", al)

        # 4. Harga gagal
        j_pump = {**jup, "stats1h": {**jup["stats1h"], "priceChange": 12.0}}
        ok, al = checks.cek_pantau({"pool": pool, "jupiter": j_pump, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("harga", al)

        # 5. Beli/jual gagal
        j_sell = {**jup, "stats1h": {**jup["stats1h"], "buyVolume": 9_000.0}}
        ok, al = checks.cek_pantau({"pool": pool, "jupiter": j_sell, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("beli/jual", al)

        # 6. RugCheck keamanan gagal & T10 naik gagal
        r_mint = {**rug, "token": {**rug["token"], "mintAuthority": "auth"}}
        ok, al = checks.cek_pantau({"pool": pool, "jupiter": jup, "rugcheck": r_mint}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("authority", al)

        r_t10 = {**rug, "topHolders": [{"owner": "h1", "pct": 25.0}]}
        ok, al = checks.cek_pantau({"pool": pool, "jupiter": jup, "rugcheck": r_t10}, snap, sekarang=t)
        self.assertFalse(ok)
        self.assertIn("T10 naik", al)

    def test_02_riwayat_kurang_1_jam_atau_data_hilang(self):
        t, pool, snap, jup, rug = _fixture_pantau()
        snap_pendek = {"vol": [(t - 20 * 60, 80_000.0)], "token": [(t - 20 * 60, 100, 20.0)]}
        ok, _ = checks.cek_pantau({"pool": pool, "jupiter": jup, "rugcheck": rug}, snap_pendek, sekarang=t)
        self.assertFalse(ok)

        ok, _ = checks.cek_pantau({"pool": {**pool, "holders": None}, "jupiter": jup, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)

        ok, _ = checks.cek_pantau({"pool": pool, "jupiter": None, "rugcheck": rug}, snap, sekarang=t)
        self.assertFalse(ok)

    def test_03_dedupe_dan_retry_telegram_gagal(self):
        t, pool, snap, jup, rug = _fixture_pantau()
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 100, "vol_kumulatif": 82_000.0}], waktu=t - 75 * 60)
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 102, "vol_kumulatif": 91_000.0}], waktu=t - 15 * 60)
        db.isi_snap_t10(self.kon, pool["mint"], 20.0, waktu=t - 60 * 60)

        meteora.ambil_pool = lambda: [pool]
        jupiter.ambil_token = lambda _m: jup
        rugcheck.ambil_laporan = lambda _m: rug

        # Telegram gagal -> tidak ditandai terkirim di tabel terkirim
        notify.kirim = lambda *a, **kw: False
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertFalse(db.sudah_dikirim(self.kon, f"pantau:{pool['alamat']}"))

        # Bersihkan pantau sementara lalu uji sukses & dedupe
        db.pantau_hapus(self.kon, pool["alamat"])
        notify.kirim = lambda teks, chat_id=None, reply_markup=None, parse_mode=None: (
            self.terkirim.append((teks, reply_markup, parse_mode)) or True
        )
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual(len(self.terkirim), 1)
        self.assertIn("👀 <b>PANTAU: indikasi akumulasi</b>", self.terkirim[0][0])

        # Siklus kedua tidak mengirim lagi
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual(len(self.terkirim), 1)

    def test_04_urutan_hemat_dan_batas_panggilan(self):
        t = int(time.time())
        pools = []
        for i in range(25):
            p = _fixture_pantau(t)[1]
            p["alamat"] = _addr(f"P{i}Pool")
            p["mint"] = _addr(f"M{i}Mint")
            p["simbol"] = f"T{i}"
            pools.append(p)
            db.simpan_snap_pantau(self.kon, [{**p, "holders": 100, "vol_kumulatif": 82_000.0}], waktu=t - 75 * 60)
            db.simpan_snap_pantau(self.kon, [{**p, "holders": 102, "vol_kumulatif": 91_000.0}], waktu=t - 15 * 60)
            db.isi_snap_t10(self.kon, p["mint"], 20.0, waktu=t - 60 * 60)

        # Pool gagal kondisi murah -> Jupiter dan RugCheck 0 panggilan
        p_gagal = [{**pools[0], "vol_kumulatif": 91_000.0}]
        j_calls, r_calls = [], []
        meteora.ambil_pool = lambda: p_gagal
        jupiter.ambil_token = lambda m: j_calls.append(m) or {}
        rugcheck.ambil_laporan = lambda m: r_calls.append(m) or {}
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual((len(j_calls), len(r_calls)), (0, 0))

        # 25 kandidat lolos murah -> batas 20 Jupiter dan 10 RugCheck ditaati
        j_calls.clear()
        r_calls.clear()
        _, _, _, jup, rug = _fixture_pantau(t)
        meteora.ambil_pool = lambda: pools
        jupiter.ambil_token = lambda m: j_calls.append(m) or jup
        rugcheck.ambil_laporan = lambda m: r_calls.append(m) or rug
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertLessEqual(len(j_calls), 20)
        self.assertLessEqual(len(r_calls), 10)

    def test_05_watchlist_lp_lolos_keamanan_gagal_ttl_dan_maks(self):
        t, pool, _, jup, rug = _fixture_pantau()
        pool["fee_tvl_30m"] = 1.5
        pool["volume_24h"] = 60_000.0
        pool["mcap"] = 400_000.0

        # 5a. Lolos LP -> kirim SINYAL LP sekali
        db.pantau_tambah(self.kon, pool["alamat"], pool["mint"], pool["simbol"], maks=30, waktu=t - 600)
        meteora.ambil_pool = lambda: [pool]
        meteora.cari_simbol = lambda _s: [pool]
        jupiter.ambil_token = lambda _m: jup
        rugcheck.ambil_laporan = lambda _m: rug
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual(len([m for m, _, _ in self.terkirim if "SINYAL LP" in m]), 1)

        # 5b. Gagal keamanan (danger) -> hapus & kirim 1 pesan keluar
        self.terkirim.clear()
        p2 = {**pool, "alamat": _addr("PoolDanger"), "mint": _addr("MintDanger"), "fee_tvl_30m": 0.2}
        db.pantau_tambah(self.kon, p2["alamat"], p2["mint"], "DANGER", maks=30, waktu=t - 600)
        meteora.ambil_pool = lambda: [p2]
        rugcheck.ambil_laporan = lambda _m: {**rug, "risks": [{"name": "Honeypot", "level": "danger"}]}
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertIsNone(db.pantau_ambil(self.kon, p2["alamat"]))
        self.assertEqual(len([m for m, _, _ in self.terkirim if "Keluar dari pantau" in m]), 1)

        # 5c. Lewat TTL -> hapus tanpa pesan
        self.terkirim.clear()
        p3 = {**pool, "alamat": _addr("PoolTTL"), "mint": _addr("MintTTL"), "fee_tvl_30m": 0.2}
        db.pantau_tambah(self.kon, p3["alamat"], p3["mint"], "OLD", maks=30, waktu=t - 30 * 3600)
        meteora.ambil_pool = lambda: []
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertIsNone(db.pantau_ambil(self.kon, p3["alamat"]))
        self.assertEqual(self.terkirim, [])

        # 5d. PANTAU_MAKS membuang tertua
        for i in range(6):
            db.pantau_tambah(self.kon, _addr(f"PM{i}"), _addr(f"MM{i}"), f"S{i}", maks=5, waktu=t + i)
        daftar = db.pantau_daftar(self.kon)
        self.assertEqual(len(daftar), 5)
        self.assertNotIn(_addr("PM0"), [r[0] for r in daftar])

    def test_06_ui_callback_64_byte_xss_dan_akses(self):
        pool_addr = _addr("PooLXSS")
        db.pantau_tambah(self.kon, pool_addr, _addr("MintXSS"), "<b>&XSS</b>", maks=30)
        teks_p, kb_p = main._panel_pantau(self.kon)
        teks_k, kb_k = main._kartu_pantau(self.kon, self.status, pool_addr)
        self.assertIn("&lt;b&gt;&amp;XSS&lt;/b&gt;", teks_k)
        _, kb_a = main._layar_atur_pantau(self.kon, self.status)
        _, kb_param = main._layar_param_pantau(self.kon, "volx")

        for markup in (kb_p, kb_k, kb_a, kb_param):
            for row in markup["inline_keyboard"]:
                for btn in row:
                    if "callback_data" in btn:
                        self.assertLessEqual(len(btn["callback_data"].encode()), 64, btn)

    def test_07_notif_pantau_off_tetap_perbarui_watchlist(self):
        t, pool, _, jup, rug = _fixture_pantau()
        db.pengaturan_simpan(self.kon, "notif_pantau", 0.0)
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 100, "vol_kumulatif": 82_000.0}], waktu=t - 75 * 60)
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 102, "vol_kumulatif": 91_000.0}], waktu=t - 15 * 60)
        db.isi_snap_t10(self.kon, pool["mint"], 20.0, waktu=t - 60 * 60)

        meteora.ambil_pool = lambda: [pool]
        jupiter.ambil_token = lambda _m: jup
        rugcheck.ambil_laporan = lambda _m: rug
        main.siklus(self.kon, uji=False, status=self.status)
        self.assertEqual(self.terkirim, [])
        self.assertIsNotNone(db.pantau_ambil(self.kon, pool["alamat"]))

    def test_08_pengaturan_plus_minus_dan_batas(self):
        # Naik satu langkah dari 3.0 -> 3.5
        main.tangani_callback(self.kon, self.status, {"id": "1", "chat_id": "1", "message_id": 5, "data": "ps:+:volx"})
        self.assertEqual(db.pantau_param_ambil(self.kon)["volx"], 3.5)
        self.assertEqual(len(self.diubah), 1)

        # Di batas atas (10.0) -> tidak edit pesan, toast "Sudah di batas"
        db.pantau_param_set(self.kon, "volx", 10.0)
        self.diubah.clear()
        main.tangani_callback(self.kon, self.status, {"id": "2", "chat_id": "1", "message_id": 5, "data": "ps:+:volx"})
        self.assertEqual(len(self.diubah), 0)
        self.assertEqual(self.jawaban[-1], ("2", "Sudah di batas"))

    def test_09_pengaturan_input_ketik_desimal_dan_tolak_invalid(self):
        main.tangani_callback(self.kon, self.status, {"id": "s1", "chat_id": "1", "message_id": 5, "data": "ps:set:volx"})
        self.assertEqual(self.status["menunggu_pantau"]["kode"], "volx")

        for bad in ("abc", "", "999", "0.5"):
            main.tangani_pesan(self.kon, self.status, bad)
            self.assertEqual(db.pantau_param_ambil(self.kon)["volx"], 3.0)
            self.assertIn("1.5", self.terkirim[-1][0])

        main.tangani_pesan(self.kon, self.status, "3,5")
        self.assertIsNone(self.status.get("menunggu_pantau"))
        self.assertEqual(db.pantau_param_ambil(self.kon)["volx"], 3.5)

        # Titik desimal
        main.tangani_callback(self.kon, self.status, {"id": "s2", "chat_id": "1", "message_id": 5, "data": "ps:set:volx"})
        main.tangani_pesan(self.kon, self.status, "4.5")
        self.assertEqual(db.pantau_param_ambil(self.kon)["volx"], 4.5)

    def test_10_konsistensi_harga_min_dan_maks(self):
        db.pantau_param_set(self.kon, "hmin", 0.0)
        db.pantau_param_set(self.kon, "hmaks", 1.0)
        # Batas parameter & aturan konsistensi mencegah hmin >= hmaks lewat +, -, maupun ketik manual
        main.tangani_callback(self.kon, self.status, {"id": "k1", "chat_id": "1", "message_id": 5, "data": "ps:+:hmin"})
        self.assertLess(db.pantau_param_ambil(self.kon)["hmin"], db.pantau_param_ambil(self.kon)["hmaks"])
        main.tangani_callback(self.kon, self.status, {"id": "k2", "chat_id": "1", "message_id": 5, "data": "ps:-:hmaks"})
        self.assertLess(db.pantau_param_ambil(self.kon)["hmin"], db.pantau_param_ambil(self.kon)["hmaks"])

        main.tangani_callback(self.kon, self.status, {"id": "k3", "chat_id": "1", "message_id": 5, "data": "ps:set:hmin"})
        main.tangani_pesan(self.kon, self.status, "2")
        self.assertEqual(db.pantau_param_ambil(self.kon)["hmin"], 0.0)

        # Uji langsung penjagaan hmin >= hmaks ketika batas sementara tumpang tindih
        orig = config.PANTAU_PARAM["hmin"]
        config.PANTAU_PARAM["hmin"] = (orig[0], orig[1], orig[2], orig[3], 5.0, orig[5], orig[6])
        try:
            main.tangani_callback(self.kon, self.status, {"id": "k4", "chat_id": "1", "message_id": 5, "data": "ps:+:hmin"})
            self.assertIn("lebih kecil", self.jawaban[-1][1])
            main.tangani_callback(self.kon, self.status, {"id": "k5", "chat_id": "1", "message_id": 5, "data": "ps:set:hmin"})
            main.tangani_pesan(self.kon, self.status, "1")
            self.assertIn("lebih kecil", self.terkirim[-1][0])
        finally:
            config.PANTAU_PARAM["hmin"] = orig

    def test_11_preset_dan_kustom(self):
        db.pantau_param_set(self.kon, "ttl", 48.0)
        db.pantau_param_set(self.kon, "maks", 15.0)
        main.tangani_callback(self.kon, self.status, {"id": "p1", "chat_id": "1", "message_id": 5, "data": "ps:pre:ketat"})
        p = db.pantau_param_ambil(self.kon)
        self.assertEqual(p["volx"], 4.0)
        self.assertEqual(p["ttl"], 48.0)
        self.assertEqual(p["maks"], 15.0)

        teks, _ = main._layar_atur_pantau(self.kon, self.status)
        self.assertIn("Preset: <b>Ketat</b>", teks)

        db.pantau_param_set(self.kon, "volx", 4.5)
        teks, _ = main._layar_atur_pantau(self.kon, self.status)
        self.assertIn("Preset: <b>Kustom</b>", teks)

    def test_12_persistensi_restart_reset_dan_jepit_db(self):
        fd, jalur = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            k1 = db.buka(jalur)
            db.pantau_param_set(k1, "volx", 6.5)
            with k1:
                k1.execute("INSERT OR REPLACE INTO pengaturan VALUES ('pantau.bj', 99.0)")
            k1.close()

            k2 = db.buka(jalur)
            p = db.pantau_param_ambil(k2)
            self.assertEqual(p["volx"], 6.5)
            self.assertEqual(p["bj"], 3.0)  # dijepit ke rentang maks 3.0

            db.pantau_param_reset(k2)
            self.assertEqual(db.pantau_param_ambil(k2)["volx"], 3.0)
            k2.close()
        finally:
            if os.path.exists(jalur):
                os.remove(jalur)

    def test_13_satu_kueri_per_siklus_dan_perubahan_berlaku_berikutnya(self):
        hitung = {"n": 0}
        asli = db.pantau_param_ambil

        def hitung_ambil(kon):
            hitung["n"] += 1
            return asli(kon)

        db.pantau_param_ambil = hitung_ambil
        try:
            meteora.ambil_pool = lambda: []
            main.siklus(self.kon, uji=False, status=self.status)
            self.assertEqual(hitung["n"], 1)
        finally:
            db.pantau_param_ambil = asli

    def test_14_ketat_tidak_hapus_watchlist_dan_maks_memangkas(self):
        t = int(time.time())
        for i in range(6):
            db.pantau_tambah(self.kon, _addr(f"WK{i}"), _addr(f"MK{i}"), f"W{i}", maks=30, waktu=t + i)
        db.pantau_param_set(self.kon, "volx", 9.0)
        self.assertEqual(len(db.pantau_daftar(self.kon)), 6)

        # Perkecil maks jadi 5 lewat UI -> memangkas tertua
        db.pantau_param_set(self.kon, "maks", 10.0)
        main.tangani_callback(self.kon, self.status, {"id": "m1", "chat_id": "1", "message_id": 5, "data": "ps:-:maks"})
        self.assertEqual(len(db.pantau_daftar(self.kon)), 5)
        self.assertNotIn(_addr("WK0"), [r[0] for r in db.pantau_daftar(self.kon)])

    def test_15_tolak_pengguna_tak_berwenang_di_ps_dan_force_reply(self):
        config.TELEGRAM_CHAT_ID = "100"
        config.TELEGRAM_ALLOWED_IDS = {"111"}
        config.TELEGRAM_TOKEN = "999:RAHASIA_TOKEN"
        config.JUPITER_API_KEY = "JUP_RAHASIA"

        notify._panggil = lambda *a, **kw: {
            "ok": True,
            "result": [
                {"update_id": 1, "callback_query": {"id": "c", "from": {"id": 222}, "message": {"chat": {"id": 100}, "message_id": 1}, "data": "ps:pre:longgar"}},
                {"update_id": 2, "message": {"chat": {"id": 100}, "from": {"id": 222}, "date": int(time.time()), "text": "2.5"}},
            ],
        }
        events, _, _ = notify.ambil_interaksi(timeout=0)
        self.assertEqual(events, [])

        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        root = logging.getLogger()
        root.addHandler(h)
        try:
            main.tangani_pesan(self.kon, self.status, "/pantau_atur")
        finally:
            root.removeHandler(h)
        self.assertNotIn("RAHASIA_TOKEN", buf.getvalue())
        self.assertNotIn("JUP_RAHASIA", buf.getvalue())

    def test_16_corong_siklus_terakhir_tampil_benar(self):
        teks_awal, _ = main._layar_atur_pantau(self.kon, self.status)
        self.assertIn("belum ada siklus", teks_awal)

        t, pool, _, jup, rug = _fixture_pantau()
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 100, "vol_kumulatif": 82_000.0}], waktu=t - 75 * 60)
        db.simpan_snap_pantau(self.kon, [{**pool, "holders": 102, "vol_kumulatif": 91_000.0}], waktu=t - 15 * 60)
        db.isi_snap_t10(self.kon, pool["mint"], 20.0, waktu=t - 60 * 60)

        meteora.ambil_pool = lambda: [pool]
        jupiter.ambil_token = lambda _m: jup
        rugcheck.ambil_laporan = lambda _m: rug
        main.siklus(self.kon, uji=False, status=self.status)

        teks_setelah, _ = main._layar_atur_pantau(self.kon, self.status)
        self.assertIn("1 dasar → 1 volume → 1 holder → 1 harga → 1 beli/jual → 1 lolos", teks_setelah)


if __name__ == "__main__":
    unittest.main()
