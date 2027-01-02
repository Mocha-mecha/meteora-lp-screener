import html
import logging
import math
import re
import sys
import time

import checks
import config
import db
import jupiter
import meteora
import net
import notify
import rugcheck
import main_wallet
import wallet

MENU_PERINTAH = [
    ("help", "Daftar perintah bot"),
    ("status", "Status bot, siklus, dan database TVL"),
    ("ping", "Tes koneksi & latensi ke semua API"),
    ("trending", "Top pool SOL by fee/TVL 30m saat ini"),
    ("kandidat", "Pool TVL $10k-$40k teratas & alasan gagal"),
    ("filter", "Lihat atau ubah filter tanpa edit kode"),
    ("cek", "Cek detail 1 pool: /cek <alamat_pool|simbol>"),
    ("wallet", "Pantau posisi & winrate wallet LP"),
    ("mainaddress", "Menu Main Wallet (overview, pool & Rug Check)"),
    ("pantau", "Watchlist sinyal akumulasi PANTAU"),
    ("pantau_atur", "Atur parameter filter PANTAU"),
    ("scan", "Jalankan screening siklus sekarang"),
]


def _ambil_pools_sol():
    return [p for p in meteora.ambil_pool() if p["mint_quote"] == config.SOL_MINT]


def _format_durasi(detik):
    detik = max(0, int(detik))
    jam, sisa = divmod(detik, 3600)
    menit, dtk = divmod(sisa, 60)
    if jam:
        return f"{jam}j {menit}m"
    if menit:
        return f"{menit}m {dtk}d"
    return f"{dtk}d"


def _bangun_pesan(judul, pool, catatan, bintang=0, gagal=None):
    umur = (time.time() - pool["dibuat"]) / 3600
    header = f"{pool['nama']} {'⭐' * bintang}" if bintang else pool["nama"]
    baris = [
        judul,
        header,
        f"TVL ${pool['tvl']:,.0f} | MCap ${pool.get('mcap', 0):,.0f} | fee/TVL 30m {pool['fee_tvl_30m']:.2f}%",
        f"Volume 24j ${pool['volume_24h']:,.0f} | bin step {pool['bin_step']} | umur {umur:.1f} jam",
    ]
    if gagal:
        baris.append(f"Status: Gagal di {gagal}")
    baris.extend(c for c in catatan if c != "ok")
    baris.extend([
        f"Pool: {pool['alamat']}",
        f"https://app.meteora.ag/dlmm/{pool['alamat']}",
    ])
    return "\n".join(baris)


def periksa(kon, pool, jup_cache=None, rug_cache=None):
    """Kembalikan (tervalidasi, bintang, pesan) jika lolos cek_pool, None jika gagal cek_pool."""
    ok_pool, alasan_pool = checks.cek_pool(pool)
    if not ok_pool:
        logging.debug("%s %s gagal: %s", pool["nama"], pool["alamat"], alasan_pool)
        return None

    catatan = []

    def kandidat_gagal(tahap, alasan):
        logging.info("KANDIDAT %s %s gagal (%s): %s", pool["nama"], pool["alamat"], tahap, alasan)
        pesan = _bangun_pesan(
            "⚠️ KANDIDAT BERPOTENSI (BELUM TERVALIDASI)",
            pool,
            catatan,
            gagal=f"{tahap} ({alasan})",
        )
        return False, 0, pesan

    ok, alasan = checks.cek_tvl_stabil(pool, db.riwayat_tvl(kon, pool["alamat"]))
    if not ok:
        return kandidat_gagal("TVL stabil", alasan)
    catatan.append(alasan)

    mint = pool["mint"]
    if jup_cache is not None and mint in jup_cache:
        token = jup_cache[mint]
    else:
        token = jupiter.ambil_token(mint)
        if jup_cache is not None:
            jup_cache[mint] = token
    ok, alasan = checks.cek_harga(token)
    if not ok:
        return kandidat_gagal("Harga Jupiter", alasan)
    catatan.append(alasan)

    ok, alasan = checks.cek_pvp(pool, meteora.cari_simbol(pool["simbol"]))
    if not ok:
        return kandidat_gagal("Anti PvP", alasan)
    catatan.append(alasan)

    if rug_cache is not None and mint in rug_cache:
        laporan = rug_cache[mint]
    else:
        laporan = rugcheck.ambil_laporan(mint)
        if rug_cache is not None:
            rug_cache[mint] = laporan
    ok, alasan, t10 = checks.audit_rug(laporan, pool)
    if t10 is not None:
        db.isi_snap_t10(kon, mint, t10)
    if not ok:
        return kandidat_gagal("RugCheck", alasan)
    catatan.append(alasan)

    bintang = checks.hitung_bintang(token)
    logging.info("SINYAL %s %s (%d bintang)", pool["nama"], pool["alamat"], bintang)
    pesan = _bangun_pesan("🚨 SINYAL LP [TERVALIDASI]", pool, catatan, bintang=bintang)
    return True, bintang, pesan


def _kirim_sekali(kon, kunci, pool, pesan, uji):
    if uji:
        print(pesan, end="\n\n")
        return
    if not db.sudah_dikirim(kon, kunci) and notify.kirim(pesan, reply_markup=_kb_detail(pool)):
        db.tandai_dikirim(kon, kunci)


def _evaluasi_watchlist_pantau(kon, pools_sol, tervalidasi_set, param_pantau, rug_cache, rug_sisa, uji=False):
    sekarang = time.time()
    indeks = {p["alamat"]: p for p in pools_sol}
    ttl_detik = param_pantau["ttl"] * 3600

    for w_pool, w_mint, w_simbol, w_masuk in db.pantau_daftar(kon):
        if sekarang - w_masuk > ttl_detik:
            db.pantau_hapus(kon, w_pool)
            continue
        if w_pool in tervalidasi_set:
            continue
        pool = indeks.get(w_pool)
        if not pool:
            continue

        ok_tvl, alasan_tvl = checks.cek_tvl_stabil(pool, db.riwayat_tvl(kon, w_pool))
        gagal_keamanan = None if ok_tvl else alasan_tvl
        if gagal_keamanan is None:
            laporan = rug_cache.get(w_mint)
            if laporan is None and w_mint not in rug_cache and rug_sisa["sisa"] > 0:
                rug_sisa["sisa"] -= 1
                laporan = rugcheck.ambil_laporan(w_mint)
                rug_cache[w_mint] = laporan
            if laporan is not None:
                ok_rug, alasan_rug, t10 = checks.audit_rug(laporan, pool)
                if t10 is not None:
                    db.isi_snap_t10(kon, w_mint, t10)
                if not ok_rug and (
                    "authority" in alasan_rug or "danger" in alasan_rug or "skor RugCheck" in alasan_rug
                ):
                    gagal_keamanan = alasan_rug

        if gagal_keamanan:
            db.pantau_hapus(kon, w_pool)
            if not uji and db.pengaturan_ambil(kon, "notif_pantau", 1) == 1:
                notify.kirim(
                    f"❌ Keluar dari pantau: <b>{html.escape(w_simbol)}</b> · {html.escape(gagal_keamanan)}",
                    parse_mode="HTML",
                )

    db.pantau_pangkas(kon, int(param_pantau["maks"]))


def _evaluasi_pantau(kon, pools_dasar, tervalidasi_set, param_pantau, jup_cache, rug_cache, rug_sisa, uji=False, selang=None):
    mulai = time.monotonic()
    jup_sisa = config.PANTAU_JUPITER_MAKS
    corong = {"dasar": len(pools_dasar), "volume": 0, "holder": 0, "harga": 0, "beli_jual": 0, "lolos": 0}
    notif_on = db.pengaturan_ambil(kon, "notif_pantau", 1) == 1
    sekarang = time.time()

    for pool in pools_dasar:
        if selang:
            selang()
        if time.monotonic() - mulai >= config.SIKLUS_BATAS_DETIK:
            break

        alamat = pool["alamat"]
        mint = pool["mint"]
        if (not uji and db.sudah_dikirim(kon, f"pantau:{alamat}")) or db.pantau_ambil(kon, alamat) is not None:
            continue
        if not uji and (alamat in tervalidasi_set or db.sudah_dikirim(kon, alamat)):
            continue

        riw = db.riwayat_pantau(kon, alamat, mint, sekarang=sekarang)
        ok_v, _, info_v = checks.cek_pantau_volume(pool, riw["vol"], param=param_pantau, sekarang=sekarang)
        if not ok_v:
            continue
        corong["volume"] += 1

        ok_h, _, info_h = checks.cek_pantau_holder(pool, riw["token"], param=param_pantau, sekarang=sekarang)
        if not ok_h:
            continue
        corong["holder"] += 1

        if mint not in jup_cache:
            if jup_sisa <= 0:
                continue
            jup_sisa -= 1
            jup_cache[mint] = jupiter.ambil_token(mint)
        jup_data = jup_cache[mint]

        ok_hg, _, info_hg = checks.cek_pantau_harga(jup_data, param=param_pantau)
        if not ok_hg:
            continue
        corong["harga"] += 1

        ok_bj, _, info_bj = checks.cek_pantau_beli_jual(jup_data, param=param_pantau)
        if not ok_bj:
            continue
        corong["beli_jual"] += 1

        if mint not in rug_cache:
            if rug_sisa["sisa"] <= 0:
                continue
            rug_sisa["sisa"] -= 1
            rug_cache[mint] = rugcheck.ambil_laporan(mint)
        laporan = rug_cache[mint]

        ok_r, _, t10_baru = checks.cek_pantau_rug(laporan, pool, riw["token"], param=param_pantau, sekarang=sekarang)
        if t10_baru is not None:
            db.isi_snap_t10(kon, mint, t10_baru, waktu=sekarang)
        if not ok_r:
            continue

        corong["lolos"] += 1
        db.pantau_tambah(kon, alamat, mint, pool["simbol"], maks=int(param_pantau["maks"]), waktu=sekarang)
        teks = "\n".join([
            "👀 <b>PANTAU: indikasi akumulasi</b>",
            f"{html.escape(pool['nama'])} · TVL {_fmt_usd_pendek(pool['tvl'])}",
            f"Harga 1j: {info_hg['harga_1j']:+.1f}% · Volume 15m: {info_v['vol_x']:.1f}x · Beli/Jual: {info_bj['beli_jual']:.1f}x",
            f"Holder: {info_h['holder_naik']:+.1f}% (1j) · T10: stabil",
            "⚠️ Proksi dari volume dan arah transaksi, bukan data wallet.",
        ])
        if uji:
            print(teks, end="\n\n")
        elif notif_on:
            kb = _kb_inline([
                [_btn("🌐 Meteora", url=f"https://app.meteora.ag/dlmm/{alamat}"), _btn("📊 Detail", f"cek:{alamat}")],
                [_btn("🗑 Hapus dari pantau", f"p:del:{alamat}")],
            ])
            if notify.kirim(teks, reply_markup=kb, parse_mode="HTML"):
                db.tandai_dikirim(kon, f"pantau:{alamat}")
    return corong


def siklus(kon, uji=False, status=None, selang=None):
    if status is not None and status.get("scan_berjalan"):
        return status.get("jumlah_pool", 0), status.get("jumlah_lolos", 0), status.get("jumlah_kandidat", 0)
    if status is not None:
        status["scan_berjalan"] = True
    try:
        pools = _ambil_pools_sol()
        db.simpan_tvl(kon, pools)
        pools_dasar = [p for p in pools if checks.cek_dasar(p)[0]]
        db.simpan_snap_pantau(kon, pools_dasar)
        param_pantau = db.pantau_param_ambil(kon)
        jup_cache, rug_cache = {}, {}
        rug_sisa = {"sisa": config.PANTAU_RUG_MAKS}

        tervalidasi, kandidat = [], []
        for pool in pools:
            if selang:
                selang()
            try:
                hasil = periksa(kon, pool, jup_cache=jup_cache, rug_cache=rug_cache)
            except Exception:
                logging.exception("error pada pool %s", pool["alamat"])
                continue
            if not hasil:
                continue
            ok, bintang, pesan = hasil
            if ok:
                tervalidasi.append((bintang, pool, pesan))
            else:
                kandidat.append((pool["fee_tvl_30m"], pool, pesan))

        tervalidasi_set = {p["alamat"] for _, p, _ in tervalidasi}
        _evaluasi_watchlist_pantau(kon, pools, tervalidasi_set, param_pantau, rug_cache, rug_sisa, uji=uji)
        corong_pantau = _evaluasi_pantau(
            kon, pools_dasar, tervalidasi_set, param_pantau, jup_cache, rug_cache, rug_sisa, uji=uji, selang=selang,
        )

        if status is not None:
            status["siklus_terakhir"] = time.time()
            status["jumlah_pool"] = len(pools)
            status["jumlah_lolos"] = len(tervalidasi)
            status["jumlah_kandidat"] = len(kandidat)
            status["pools"] = pools
            status["corong_pantau"] = corong_pantau

        logging.info(
            "%d pool SOL diperiksa, %d tervalidasi, %d kandidat berpotensi | PANTAU: %d dasar -> %d lolos",
            len(pools), len(tervalidasi), len(kandidat), corong_pantau["dasar"], corong_pantau["lolos"],
        )
        for _, pool, pesan in sorted(tervalidasi, key=lambda item: (item[0], item[1]["alamat"]), reverse=True):
            _kirim_sekali(kon, pool["alamat"], pool, pesan, uji)
        for _, pool, pesan in sorted(kandidat, key=lambda item: (item[0], item[1]["alamat"]), reverse=True):
            _kirim_sekali(kon, f"kandidat:{pool['alamat']}", pool, pesan, uji)
        return len(pools), len(tervalidasi), len(kandidat)
    finally:
        if status is not None:
            status["scan_berjalan"] = False


def _pools_segar(status):
    if status.get("pools") and status.get("siklus_terakhir"):
        if time.time() - status["siklus_terakhir"] <= config.INTERVAL_DETIK:
            return status["pools"]
    pools = _ambil_pools_sol()
    status["pools"] = pools
    return pools


def _parse_batas(arg, default=5, maks=10):
    if arg and arg[0].isdigit():
        return max(1, min(int(arg[0]), maks))
    return default


def _ringkas_pool(indeks, p, ekstra=None):
    umur = (time.time() - p["dibuat"]) / 3600
    baris = [
        f"{indeks}. {p['nama']} | fee30 {p['fee_tvl_30m']:.2f}% | TVL ${p['tvl']:,.0f} | MCap ${p.get('mcap', 0):,.0f}",
        f"   Vol 24j ${p['volume_24h']:,.0f} | bin {p['bin_step']} | umur {umur:.1f}j",
    ]
    if ekstra:
        baris.append(f"   Status: {ekstra}")
    baris.append(f"   https://app.meteora.ag/dlmm/{p['alamat']}")
    return "\n".join(baris)


_REPLY_KEYBOARD = {
    "keyboard": [
        [{"text": "🔍 Scan Sekarang"}, {"text": "🔥 Trending"}],
        [{"text": "🎯 Kandidat"}, {"text": "🔎 Cek Pool"}],
        [{"text": "⚙️ Filter"}, {"text": "👀 Pantau"}],
        [{"text": "👛 Wallet"}, {"text": "💼 Main Wallet"}],
        [{"text": "📊 Status"}, {"text": "🌐 Tes Jaringan"}],
        [{"text": "❓ Bantuan"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

_TOMBOL_TEKS = {
    "🔍 Scan Sekarang": "scan",
    "🔥 Trending": "trending",
    "🎯 Kandidat": "kandidat",
    "🔎 Cek Pool": "cek",
    "⚙️ Filter": "filter",
    "👀 Pantau": "pantau",
    "👛 Wallet": "wallet",
    "💼 Main Wallet": "mainaddress",
    "📊 Status": "status",
    "🌐 Tes Jaringan": "ping",
    "❓ Bantuan": "help",
}

_PRESET_FILTER = {
    "longgar": {"tvl_min": 5_000, "tvl_max": 50_000, "mcap_min": 300_000, "fee": 0.2, "vol": 1.5},
    "sedang": {"tvl_min": 10_000, "tvl_max": 50_000, "mcap_min": 300_000, "fee": 0.5, "vol": 2.0},
    "tvl5k": {"tvl_min": 5_000, "tvl_max": 40_000},
    "tvl10k": {"tvl_min": 10_000, "tvl_max": 40_000},
    "tvl100k": {"tvl_min": 10_000, "tvl_max": 100_000},
}


def _btn(teks, cb=None, url=None):
    return {"text": teks, "url": url} if url else {"text": teks, "callback_data": cb}


def _kb_inline(baris):
    return {"inline_keyboard": baris}


def _kb_menu():
    return _kb_inline([
        [_btn("🔍 Scan", "cmd:scan"), _btn("🔥 Trending", "cmd:trending")],
        [_btn("🎯 Kandidat", "cmd:kandidat"), _btn("🔎 Cek Pool", "cmd:cek")],
        [_btn("⚙️ Filter", "cmd:filter"), _btn("👀 Pantau", "p:home")],
        [_btn("👛 Wallet", "w:home"), _btn("💼 Main Wallet", "mw:menu")],
        [_btn("📊 Status", "cmd:status"), _btn("🌐 Tes Jaringan", "cmd:ping")],
    ])


def _kb_status():
    return _kb_inline([
        [_btn("🔄 Refresh", "cmd:status"), _btn("🌐 Tes Jaringan", "cmd:ping"), _btn("🔍 Scan", "cmd:scan")],
    ])


def _kb_ping():
    return _kb_inline([
        [_btn("🔄 Tes Ulang", "cmd:ping"), _btn("📊 Status", "cmd:status")],
    ])


def _kb_scan():
    return _kb_inline([
        [_btn("🎯 Kandidat", "cmd:kandidat"), _btn("🔥 Trending", "cmd:trending"), _btn("⚙️ Filter", "cmd:filter")],
    ])


def _kb_detail(pool):
    baris = []
    cb = f"cek:{pool['alamat']}"
    if len(cb.encode()) <= 64:
        baris.append(_btn("🔄 Cek Ulang", cb))
    baris.append(_btn("🌐 Meteora", url=f"https://app.meteora.ag/dlmm/{pool['alamat']}"))
    baris.append(_btn("🛡 RugCheck", url=f"https://rugcheck.xyz/tokens/{pool['mint']}"))
    return _kb_inline([baris])


def _kb_daftar_pool(urut, tipe):
    tombol_cek = []
    for i, p in enumerate(urut[:6], 1):
        cb = f"cek:{p['alamat']}"
        if len(cb.encode()) <= 64:
            tombol_cek.append(_btn(f"🔎 #{i} {p['simbol'][:10]}", cb))
    baris = [tombol_cek[i:i + 2] for i in range(0, len(tombol_cek), 2)]
    cmd_refresh = "trending" if tipe == "trend" else "kandidat"
    baris.append([
        _btn("Top 5", f"{tipe}:5"),
        _btn("Top 10", f"{tipe}:10"),
        _btn("🔄 Refresh", f"cmd:{cmd_refresh}"),
    ])
    return _kb_inline(baris)


_BATAS_FILTER = {
    "tvl_min": (1, 10_000_000, "5k"),
    "tvl_max": (1, 100_000_000, "50k"),
    "mcap_min": (0, 10_000_000_000, "300k"),
    "fee": (0, 100, "0.5"),
    "vol": (0, 1_000, "2.5"),
    "umur_min": (0, 100_000, "0.5"),
    "umur_max": (0.1, 100_000, "400"),
    "bin_min": (1, 1_000, "80"),
    "bin_max": (1, 1_000, "400"),
    "tvl_turun": (0, 100, "45"),
    "harga_1j": (-99, 10_000, "13.5"),
    "harga_24j": (-99, 100_000, "200"),
    "skor_rug": (1, 100, "50"),
    "top10": (0, 100, "30"),
    "dev": (0, 100, "10"),
    "insider": (0, 100, "25"),
}

_PASANGAN_MIN_MAX = [
    ("tvl_min", "tvl_max", "TVL min tidak boleh lebih besar dari TVL maks."),
    ("umur_min", "umur_max", "Umur min tidak boleh lebih besar dari Umur maks."),
    ("bin_min", "bin_max", "Bin step min tidak boleh lebih besar dari Bin step maks."),
]

_RE_ALAMAT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_RE_ALAMAT_URL = re.compile(r"(?:^|/|\b)([1-9A-HJ-NP-Za-km-z]{32,44})(?:$|[/?#])")

_URUTAN_TOMBOL_FILTER = [
    ("tvl_min", "TVL Min"), ("tvl_max", "TVL Max"),
    ("mcap_min", "MCap Min"), ("vol", "Vol Min"),
    ("fee", "Fee 30m"), ("tvl_turun", "TVL Drop"),
    ("umur_min", "Umur Min"), ("umur_max", "Umur Max"),
    ("bin_min", "Bin Min"), ("bin_max", "Bin Max"),
    ("harga_1j", "Pump 1j"), ("harga_24j", "Pump 24j"),
    ("skor_rug", "Skor Rug"), ("top10", "Top 10"),
    ("dev", "Dev Max"), ("insider", "Insider"),
]


def _format_nilai_pendek(kunci, nilai):
    if kunci in ("tvl_min", "tvl_max", "mcap_min"):
        if nilai == 0:
            return "Off"
        if nilai >= 1_000_000:
            return f"${nilai / 1_000_000:g}m"
        if nilai >= 1_000:
            return f"${nilai / 1_000:g}k"
        return f"${nilai:g}"
    if kunci in ("fee", "tvl_turun", "harga_1j", "harga_24j", "top10", "dev", "insider"):
        return f"{nilai:g}%"
    if kunci == "vol":
        return f"{nilai:g}x"
    if kunci in ("umur_min", "umur_max"):
        return f"{nilai:g}j"
    if kunci == "skor_rug":
        return f"<{nilai:g}"
    return f"{nilai:g}"


def _kb_filter():
    tombol_edit = []
    for kunci, label in _URUTAN_TOMBOL_FILTER:
        attr, _tipe, _ket = config.FILTER_KUNCI[kunci]
        nilai = getattr(config, attr)
        tombol_edit.append(_btn(f"✏️ {label} · {_format_nilai_pendek(kunci, nilai)}", f"fedit:{kunci}"))
    baris = [tombol_edit[i:i + 2] for i in range(0, len(tombol_edit), 2)]
    baris.extend([
        [_btn("🟢 Longgar (0.2%)", "flt:longgar"), _btn("🟡 Sedang (0.5%)", "flt:sedang")],
        [_btn("🔴 Reset Default", "flt:reset"), _btn("🔍 Scan Sekarang", "cmd:scan")],
    ])
    return _kb_inline(baris)


def _cmd_help(_kon, _status, _arg):
    baris = ["Perintah Bot Screening LP Meteora:"]
    baris.extend(f"/{cmd} - {desc}" for cmd, desc in MENU_PERINTAH)
    baris.append("\nGunakan tombol di bawah atau ketik /start untuk menu keyboard.")
    return "\n".join(baris), _kb_menu()


def _cmd_status(kon, status, _arg):
    ringkas = db.ringkasan(kon)
    uptime = _format_durasi(time.time() - status["mulai"])
    terakhir = (
        f"{_format_durasi(time.time() - status['siklus_terakhir'])} lalu "
        f"({status['jumlah_pool']} pool SOL, {status['jumlah_lolos']} tervalidasi, {status.get('jumlah_kandidat', 0)} kandidat)"
        if status.get("siklus_terakhir")
        else "belum berjalan"
    )
    if ringkas["tertua"]:
        cakupan_jam = (time.time() - ringkas["tertua"]) / 3600
        status_tvl = (
            f"lengkap ({cakupan_jam:.1f}j)"
            if cakupan_jam >= config.TVL_JENDELA_JAM - 0.2
            else f"terkumpul {cakupan_jam:.1f}j / {config.TVL_JENDELA_JAM}j"
        )
    else:
        status_tvl = "kosong"

    teks = "\n".join([
        "Status Bot LP",
        f"Uptime: {uptime}",
        f"Siklus terakhir: {terakhir}",
        f"DB TVL: {ringkas['baris_tvl']:,} baris ({ringkas['pool_unik']} pool) | riwayat {status_tvl}",
        f"Pantau: {len(db.pantau_daftar(kon))} watchlist · riwayat siap: {'ya' if db.pantau_siap(kon) else 'tidak'}",
        f"Notif terkirim: {ringkas['terkirim_baru']} ({config.KIRIM_ULANG_JAM}j terakhir) / {ringkas['terkirim_total']} total",
        f"Filter: TVL ${config.TVL_MIN:,.0f}-${config.TVL_MAX:,.0f} | MCap >= ${config.MCAP_MIN:,.0f} | fee30 >= {config.FEE_TVL_30M_MIN:g}% | vol >= {config.VOLUME_TVL_MIN:g}x | bin {config.BIN_STEP_MIN}-{config.BIN_STEP_MAX}",
    ])
    return teks, _kb_status()


def _cmd_ping(_kon, _status, _arg):
    jup_headers = {"x-api-key": config.JUPITER_API_KEY} if config.JUPITER_API_KEY else None
    hasil = [
        ("Meteora", *net.cek_url(meteora.URL, params={"page": 1, "page_size": 1})),
        ("Jupiter", *net.cek_url(jupiter.URL, params={"query": config.SOL_MINT}, headers=jup_headers)),
        ("RugCheck", *net.cek_url(rugcheck.URL.format(config.SOL_MINT))),
        ("Telegram", *notify.cek_koneksi()),
    ]
    baris = ["Tes Jaringan & API:"]
    for nama, ok, info, ms in hasil:
        ikon = "OK" if ok else "GAGAL"
        baris.append(f"- {nama}: {ikon} ({info}, {ms} ms)")
    return "\n".join(baris), _kb_ping()


def _cmd_trending(_kon, status, arg):
    jumlah = _parse_batas(arg)
    pools = _pools_segar(status)
    urut = sorted(pools, key=lambda p: p["fee_tvl_30m"], reverse=True)[:jumlah]
    if not urut:
        return "Tidak ada data pool SOL (TVL >= $5k) saat ini.", _kb_menu()
    baris = [f"Top {len(urut)} Pool SOL (fee/TVL 30m tertinggi, TVL >= ${config.TVL_SNAPSHOT_MIN:,}):"]
    baris.extend(_ringkas_pool(i, p) for i, p in enumerate(urut, 1))
    return "\n\n".join(baris), _kb_daftar_pool(urut, "trend")


def _cmd_kandidat(_kon, status, arg):
    jumlah = _parse_batas(arg)
    pools = [p for p in _pools_segar(status) if config.TVL_MIN <= p["tvl"] <= config.TVL_MAX]
    urut = sorted(pools, key=lambda p: p["fee_tvl_30m"], reverse=True)[:jumlah]
    if not urut:
        return f"Tidak ada pool SOL di rentang TVL ${config.TVL_MIN:,.0f}-${config.TVL_MAX:,.0f}.", _kb_filter()
    baris = [f"Top {len(urut)} Kandidat TVL ${config.TVL_MIN:,.0f}-${config.TVL_MAX:,.0f}:"]
    for i, p in enumerate(urut, 1):
        ok, alasan = checks.cek_pool(p)
        baris.append(_ringkas_pool(i, p, "LOLOS cek_pool" if ok else f"gagal: {alasan}"))
    return "\n\n".join(baris), _kb_daftar_pool(urut, "kand")


def _ekstrak_alamat(teks):
    teks = teks.strip()
    if _RE_ALAMAT.match(teks):
        return teks
    if teks.startswith(("http://", "https://")):
        cocok = _RE_ALAMAT_URL.findall(teks)
        if cocok:
            return cocok[-1]
    return None


def _cari_pool_cek(pools, kueri):
    pool = next((p for p in pools if p["alamat"] == kueri), None)
    if pool is not None:
        return pool
    cocok_mint = [p for p in pools if p["mint"] == kueri]
    if cocok_mint:
        sol_mint = [p for p in cocok_mint if p["mint_quote"] == config.SOL_MINT]
        return max(sol_mint or cocok_mint, key=lambda p: p["tvl"])
    cocok_sim = [p for p in pools if p["simbol"].upper() == kueri.upper()]
    if cocok_sim:
        sol_sim = [p for p in cocok_sim if p["mint_quote"] == config.SOL_MINT]
        return max(sol_sim or cocok_sim, key=lambda p: p["tvl"])
    return None


def _cmd_cek(kon, status, arg):
    if not arg:
        status["menunggu_cek"] = time.time() + 120
        return (
            "Kirim alamat pool, alamat token (CA), atau simbol untuk dicek.\n"
            "(Tips: lain kali cukup tempel alamatnya langsung di chat tanpa /cek)\n"
            "Ketik /batal untuk membatalkan.",
            {"force_reply": True, "selective": True, "input_field_placeholder": "Tempel alamat pool / CA / simbol"},
        )
    kueri = _ekstrak_alamat(arg[0]) or arg[0].strip()
    pool = _cari_pool_cek(_pools_segar(status), kueri)
    if pool is None:
        tambahan = meteora.cari_simbol(kueri) or []
        pool = _cari_pool_cek(tambahan, kueri)
    if pool is None:
        return f"Pool atau token '{kueri}' tidak ditemukan di Meteora DLMM.", _kb_menu()

    tahap = []
    ok, alasan = checks.cek_pool(pool)
    tahap.append(f"1. Pool: {'OK' if ok else 'GAGAL'} ({alasan})")
    ok2, alasan2 = checks.cek_tvl_stabil(pool, db.riwayat_tvl(kon, pool["alamat"]))
    tahap.append(f"2. TVL stabil: {'OK' if ok2 else 'GAGAL'} ({alasan2})")
    token = jupiter.ambil_token(pool["mint"])
    ok3, alasan3 = checks.cek_harga(token)
    tahap.append(f"3. Harga Jupiter: {'OK' if ok3 else 'GAGAL'} ({alasan3})")
    ok4, alasan4 = checks.cek_pvp(pool, meteora.cari_simbol(pool["simbol"]))
    tahap.append(f"4. Anti PvP: {'OK' if ok4 else 'GAGAL'} ({alasan4})")
    ok5, alasan5 = checks.cek_rug(rugcheck.ambil_laporan(pool["mint"]), pool)
    tahap.append(f"5. RugCheck: {'OK' if ok5 else 'GAGAL'} ({alasan5})")

    umur = (time.time() - pool["dibuat"]) / 3600
    teks = "\n".join([
        f"Hasil Cek {pool['nama']}",
        f"TVL ${pool['tvl']:,.0f} | MCap ${pool.get('mcap', 0):,.0f} | fee30 {pool['fee_tvl_30m']:.2f}% | vol 24j ${pool['volume_24h']:,.0f}",
        f"Bin {pool['bin_step']} | umur {umur:.1f}j | {pool['alamat']}",
        *tahap,
        f"https://app.meteora.ag/dlmm/{pool['alamat']}",
    ])
    return teks, _kb_detail(pool)


def _parse_angka(teks):
    s = teks.strip().lower().replace("$", "").replace("%", "").replace("_", "")
    pengali = 1
    if s.endswith(("k", "m", "b")):
        pengali = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}[s[-1]]
        s = s[:-1]
    if "," in s and "." not in s:
        kiri, kanan = s.split(",", 1)
        s = f"{kiri}{kanan}" if len(kanan) == 3 and kiri.isdigit() and kanan.isdigit() else f"{kiri}.{kanan}"
    return float(s) * pengali


def _daftar_filter():
    baris = ["Filter Aktif Saat Ini:"]
    for kunci, (attr, _tipe, ket) in config.FILTER_KUNCI.items():
        nilai = getattr(config, attr)
        baris.append(f"- {kunci}: {nilai:g} ({ket})")
    baris.extend([
        "",
        "Ketuk tombol ✏️ di bawah untuk ubah nilai, pilih preset, atau ketik:",
        "/filter mcap 300k",
        "/filter tvl_min 5k tvl_max 50k fee 0.3",
    ])
    return "\n".join(baris)


def _validasi_batch_filter(pasangan):
    """Validasi pasangan (kunci_raw, nilai_raw) sebelum disimpan ke DB. Kembalikan (hasil_dict, error_str)."""
    kandidat = {}
    for raw_k, raw_v in pasangan:
        raw_k = raw_k.lower()
        kunci = config.FILTER_ALIAS.get(raw_k, raw_k)
        if kunci not in config.FILTER_KUNCI:
            return None, f"Kunci filter '{raw_k}' tidak dikenal. Ketik /filter untuk daftar kunci."
        bawah, atas, contoh = _BATAS_FILTER[kunci]
        try:
            nilai = _parse_angka(str(raw_v))
        except ValueError:
            return None, f"Nilai '{raw_v}' untuk {kunci} bukan angka valid (contoh: {contoh})."
        if not math.isfinite(nilai):
            return None, f"Nilai '{raw_v}' untuk {kunci} tidak valid."
        _, tipe, _ = config.FILTER_KUNCI[kunci]
        nilai_ketik = tipe(round(nilai)) if tipe is int else tipe(nilai)
        if not (bawah <= nilai_ketik <= atas):
            return None, f"Nilai {kunci} harus antara {bawah:g} sampai {atas:g} (contoh: {contoh})."
        kandidat[kunci] = nilai_ketik

    pratinjau = {k: getattr(config, attr) for k, (attr, _, _) in config.FILTER_KUNCI.items()}
    pratinjau.update(kandidat)
    for k_min, k_max, pesan_err in _PASANGAN_MIN_MAX:
        if pratinjau[k_min] > pratinjau[k_max]:
            return None, f"{pesan_err} ({k_min}={pratinjau[k_min]:g}, {k_max}={pratinjau[k_max]:g})."
    return kandidat, None


def _simpan_batch_filter(kon, pasangan):
    kandidat, err = _validasi_batch_filter(pasangan)
    if err:
        return None, err
    diubah = []
    for kunci, nilai in kandidat.items():
        nilai_baru = db.simpan_filter(kon, kunci, nilai)
        diubah.append((kunci, nilai_baru))
    return diubah, None


def _cmd_filter(kon, _status, arg):
    if not arg:
        return _daftar_filter(), _kb_filter()
    if len(arg) == 1 and arg[0].lower() == "reset":
        db.reset_filter(kon)
        return "Semua filter dikembalikan ke default.\n\n" + _daftar_filter(), _kb_filter()

    token = []
    for item in arg:
        token.extend(item.split("=", 1) if "=" in item else [item])
    if len(token) % 2 != 0:
        return "Format salah. Contoh: /filter mcap 300k fee 0.5\nKetik /filter untuk melihat daftar kunci.", _kb_filter()

    pasangan = [(token[i], token[i + 1]) for i in range(0, len(token), 2)]
    diubah, err = _simpan_batch_filter(kon, pasangan)
    if err:
        return f"Ditolak (tidak disimpan): {err}", _kb_filter()

    pesan = ["Filter diperbarui & disimpan:", *[f"- {k} = {v:g}" for k, v in diubah], "\n" + _daftar_filter()]
    return "\n".join(pesan), _kb_filter()


def _singkat_alamat(alamat):
    return f"{alamat[:4]}…{alamat[-4:]}"


def _fmt_usd_pendek(nilai):
    if nilai is None:
        return "-"
    if nilai >= 1_000_000:
        return f"${nilai / 1_000_000:.1f}m"
    if nilai >= 1_000:
        return f"${nilai / 1_000:.1f}k"
    return f"${nilai:,.0f}"


def _fmt_pnl(nilai):
    if nilai is None:
        return "data tidak tersedia"
    tanda = "+" if nilai >= 0 else "-"
    return f"{tanda}${abs(nilai):,.0f}"


def _label_wallet(alamat, label):
    return html.escape(label) if label else _singkat_alamat(alamat)


def _panel_wallet(kon):
    daftar = db.wallet_daftar(kon)
    notif_on = db.pengaturan_ambil(kon, "notif_wallet", 1) == 1
    baris_teks = [f"👛 <b>Wallet dipantau ({len(daftar)}/{config.WALLET_MAKS})</b>"]
    if not daftar:
        baris_teks.append("Belum ada wallet. Tekan ➕ Tambah untuk mulai memantau.")

    tombol = []
    for alamat, label, _ in daftar:
        teks_btn = f"{label} · {_singkat_alamat(alamat)}" if label else _singkat_alamat(alamat)
        tombol.append([_btn(teks_btn, f"w:open:{alamat}")])
    tombol.append([
        _btn("➕ Tambah", "w:add"),
        _btn(f"🔔 Notifikasi: {'ON' if notif_on else 'OFF'}", "w:notif"),
    ])
    tombol.append([_btn("◀️ Kembali", "m:home"), _btn("🏠 Menu", "m:home")])
    return "\n".join(baris_teks), _kb_inline(tombol)


def _kartu_wallet(kon, status, alamat, refresh=False):
    cocok = [row for row in db.wallet_daftar(kon) if row[0] == alamat]
    if not cocok:
        teks, kb = _panel_wallet(kon)
        return "Wallet tidak ditemukan.\n\n" + teks, kb
    _, label, _ = cocok[0]
    nama = _label_wallet(alamat, label)
    data = wallet.ringkas(alamat, pools=status.get("pools"), ttl_terbuka=0 if refresh else None)
    if data is None:
        kb = _kb_inline([[
            _btn("🔄 Refresh", f"w:ref:{alamat}"),
            _btn("🗑 Hapus", f"w:del:{alamat}"),
            _btn("◀️ Kembali", "w:home"),
        ]])
        return f"👛 <b>{nama}</b>\n<code>{alamat}</code>\n\ndata tidak tersedia", kb

    wr = data["winrate"]
    baris = [
        f"👛 <b>{nama}</b>",
        f"<code>{alamat}</code>",
        f"Winrate: {wr['teks']} · PnL tertutup: {_fmt_pnl(wr['pnl_total'])}",
        "",
        f"Posisi terbuka ({len(data['posisi'])}):",
    ]
    tampil = data["posisi"][:5]
    if not tampil:
        baris.append("• Tidak ada posisi terbuka.")
    for p in tampil:
        tvl_teks = _fmt_usd_pendek(p["tvl"])
        ekstra = "⚠️ keluar rentang" if p["keluar_rentang"] else f"fee ${p['fee']:.1f}"
        baris.append(
            f"• {html.escape(p['pasangan'])} · TVL {tvl_teks} · saldo ${p['saldo']:,.0f} · PnL {p['pnl_pct']:+.1f}% · {ekstra}"
        )
    if len(data["posisi"]) > 5:
        baris.append(f"+{len(data['posisi']) - 5} lainnya")

    tombol_url = [_btn(f"🌐 {p['pasangan'][:16]}", url=p["link"]) for p in tampil]
    baris_btn = [tombol_url[i:i + 2] for i in range(0, len(tombol_url), 2)]
    baris_btn.append([
        _btn("🔄 Refresh", f"w:ref:{alamat}"),
        _btn("🗑 Hapus", f"w:del:{alamat}"),
        _btn("◀️ Kembali", "w:home"),
    ])
    return "\n".join(baris), _kb_inline(baris_btn)


def _tambah_wallet_proses(kon, teks_input):
    bagian = teks_input.strip().split(None, 1)
    if not bagian:
        return False, "Alamat wallet tidak boleh kosong."
    alamat = bagian[0]
    label = bagian[1].strip()[:20] if len(bagian) > 1 else ""
    if not _RE_ALAMAT.match(alamat):
        return False, "Alamat wallet tidak valid (harus base58 32-44 karakter)."
    daftar = db.wallet_daftar(kon)
    if any(row[0] == alamat for row in daftar):
        return False, "Wallet sudah ada dalam daftar pantauan."
    if len(daftar) >= config.WALLET_MAKS:
        return False, f"Batas maksimal {config.WALLET_MAKS} wallet tercapai."

    ok, msg_err, pool_awal = wallet.cek_wallet(alamat)
    if not ok:
        return False, msg_err
    db.wallet_tambah(kon, alamat, label)
    db.pos_ganti(kon, alamat, pool_awal)
    catatan = "" if pool_awal else "\nCatatan: wallet belum memiliki posisi DLMM terbuka."
    nama = html.escape(label) if label else _singkat_alamat(alamat)
    return True, f"✅ Wallet <b>{nama}</b> ditambahkan (baseline {len(pool_awal)} posisi).{catatan}"


def _cmd_wallet(kon, _status, _arg):
    return _panel_wallet(kon)


def _cmd_main_wallet(kon, _status, arg):
    return main_wallet.handle_command(kon, arg)


def _cmd_wallet_tambah(kon, _status, arg):
    if not arg:
        return "Pemakaian: /wallet_tambah &lt;alamat&gt; [label]", _kb_inline([[_btn("👛 Panel Wallet", "w:home")]])
    ok, pesan = _tambah_wallet_proses(kon, " ".join(arg))
    teks_panel, kb = _panel_wallet(kon)
    if not ok:
        return f"❌ {html.escape(pesan)}", kb
    return f"{pesan}\n\n{teks_panel}", kb


def _cmd_wallet_hapus(kon, _status, arg):
    if not arg:
        return "Pemakaian: /wallet_hapus &lt;alamat atau label&gt;", _kb_inline([[_btn("👛 Panel Wallet", "w:home")]])
    kueri = " ".join(arg).strip()
    daftar = db.wallet_daftar(kon)
    cocok = [row for row in daftar if row[0] == kueri]
    if not cocok:
        cocok = [row for row in daftar if row[1] and row[1].lower() == kueri.lower()]
    if not cocok:
        _, kb = _panel_wallet(kon)
        return f"❌ Wallet '{html.escape(kueri)}' tidak ditemukan.", kb
    alamat, label, _ = cocok[0]
    db.wallet_hapus(kon, alamat)
    teks_panel, kb = _panel_wallet(kon)
    return f"🗑 Wallet <b>{_label_wallet(alamat, label)}</b> dihapus.\n\n{teks_panel}", kb


_PANTAU_ARAH = {
    "hmin": "Turunkan = lebih longgar untuk token yang sedang koreksi.",
    "hmaks": "Naikkan = lebih longgar, toleransi kenaikan harga lebih besar.",
    "volx": "Naikkan = lebih ketat, notifikasi lebih sedikit.",
    "bj": "Naikkan = lebih ketat, butuh tekanan beli lebih dominan.",
    "hold": "Naikkan = lebih ketat, butuh pertumbuhan holder lebih besar.",
    "t10": "Turunkan = lebih ketat terhadap kenaikan top 10 holder.",
    "ttl": "Naikkan = token bertahan lebih lama di watchlist.",
    "maks": "Naikkan = kapasitas watchlist lebih besar.",
}


def _preset_pantau_aktif(param):
    for nama, nilai_preset in config.PANTAU_PRESET.items():
        if all(abs(param[k] - float(v)) < 1e-9 for k, v in nilai_preset.items()):
            return nama
    return None


def _panel_pantau(kon):
    daftar = db.pantau_daftar(kon)
    param = db.pantau_param_ambil(kon)
    notif_on = db.pengaturan_ambil(kon, "notif_pantau", 1) == 1
    baris = [f"👀 <b>Watchlist PANTAU ({len(daftar)}/{int(param['maks'])})</b>"]
    if not daftar:
        baris.append("Watchlist kosong. Token akumulasi akan muncul di sini otomatis.")

    tombol = []
    for pool, _mint, simbol, masuk in daftar[:8]:
        umur_m = max(0, int((time.time() - masuk) / 60))
        tombol.append([_btn(f"👀 {simbol[:12]} · {_singkat_alamat(pool)} ({umur_m}m)", f"p:open:{pool}")])
    tombol.append([
        _btn("⚙️ Atur", "ps:home"),
        _btn(f"🔔 Notifikasi: {'ON' if notif_on else 'OFF'}", "p:notif"),
    ])
    tombol.append([_btn("◀️ Kembali", "m:home"), _btn("🏠 Menu", "m:home")])
    return "\n".join(baris), _kb_inline(tombol)


def _kartu_pantau(kon, status, alamat):
    item = db.pantau_ambil(kon, alamat)
    if not item:
        teks, kb = _panel_pantau(kon)
        return "Pool tidak ditemukan di watchlist.\n\n" + teks, kb
    _, mint, simbol, masuk = item
    pool_mem = next((p for p in status.get("pools", []) if p["alamat"] == alamat), None)
    tvl_teks = _fmt_usd_pendek(pool_mem["tvl"]) if pool_mem else "-"
    umur_m = max(0, int((time.time() - masuk) / 60))
    teks = "\n".join([
        f"👀 <b>{html.escape(simbol)}</b>",
        f"Pool: <code>{alamat}</code>",
        f"Mint: <code>{mint}</code>",
        f"TVL: {tvl_teks} · Di watchlist: {umur_m} menit",
    ])
    kb = _kb_inline([
        [_btn("🌐 Meteora", url=f"https://app.meteora.ag/dlmm/{alamat}"), _btn("📊 Detail", f"cek:{alamat}")],
        [_btn("🗑 Hapus", f"p:del:{alamat}"), _btn("◀️ Kembali", "p:home")],
    ])
    return teks, kb


def _layar_atur_pantau(kon, status):
    param = db.pantau_param_ambil(kon)
    aktif = _preset_pantau_aktif(param)
    label_preset = aktif.capitalize() if aktif else "Kustom"
    corong = status.get("corong_pantau")
    if corong:
        teks_corong = (
            f"{corong['dasar']} dasar → {corong['volume']} volume → {corong['holder']} holder → "
            f"{corong['harga']} harga → {corong['beli_jual']} beli/jual → {corong['lolos']} lolos"
        )
    else:
        teks_corong = "belum ada siklus"

    teks = "\n".join([
        "⚙️ <b>Filter PANTAU</b>",
        f"Preset: <b>{label_preset}</b>",
        "",
        f"Harga 1j: {param['hmin']:g}% s/d {param['hmaks']:+g}%",
        f"Volume: ≥ {param['volx']:g}x · Beli/Jual: ≥ {param['bj']:g}x",
        f"Holder: ≥ {param['hold']:+g}% · T10 naik maks: {param['t10']:g} poin",
        f"Watchlist: {int(param['ttl'])} jam, maks {int(param['maks'])}",
        "",
        f"Siklus terakhir: {teks_corong}",
    ])

    def btn_preset(kode, nama):
        awalan = "✅ " if aktif == kode else ""
        return _btn(f"{awalan}{nama}", f"ps:pre:{kode}")

    kb = _kb_inline([
        [btn_preset("longgar", "Longgar"), btn_preset("seimbang", "Seimbang"), btn_preset("ketat", "Ketat")],
        [_btn("Harga min", "ps:p:hmin"), _btn("Harga maks", "ps:p:hmaks")],
        [_btn("Volume", "ps:p:volx"), _btn("Beli/Jual", "ps:p:bj")],
        [_btn("Holder", "ps:p:hold"), _btn("T10", "ps:p:t10")],
        [_btn("Masa watchlist", "ps:p:ttl"), _btn("Maks watchlist", "ps:p:maks")],
        [_btn("↩️ Reset semua", "ps:reset"), _btn("◀️ Kembali", "p:home")],
    ])
    return teks, kb


def _layar_param_pantau(kon, kode):
    param = db.pantau_param_ambil(kon)
    _, label, bawaan, bawah, atas, _, satuan = config.PANTAU_PARAM[kode]
    sekarang = param[kode]
    teks = "\n".join([
        f"<b>{html.escape(label)}</b>",
        f"Sekarang: <b>{sekarang:g}{satuan}</b> (bawaan {bawaan:g}{satuan}, rentang {bawah:g}-{atas:g}{satuan})",
        _PANTAU_ARAH[kode],
    ])
    kb = _kb_inline([
        [_btn("➖", f"ps:-:{kode}"), _btn("➕", f"ps:+:{kode}")],
        [_btn("✍️ Ketik angka", f"ps:set:{kode}"), _btn("↩️ Bawaan", f"ps:def:{kode}")],
        [_btn("◀️ Kembali", "ps:home")],
    ])
    return teks, kb


def _validasi_pantau_nilai(kon, kode, raw_teks):
    _, label, _, bawah, atas, _, satuan = config.PANTAU_PARAM[kode]
    s = str(raw_teks).strip().replace(",", ".").replace("%", "").replace("x", "").replace("X", "")
    try:
        nilai = float(s)
    except ValueError:
        return None, f"Input tidak valid. Masukkan angka dalam rentang {bawah:g} s/d {atas:g} {satuan}."
    if not math.isfinite(nilai) or not (bawah <= nilai <= atas):
        return None, f"Nilai {label} harus dalam rentang {bawah:g} s/d {atas:g} {satuan}."
    param = db.pantau_param_ambil(kon)
    param[kode] = nilai
    if param["hmin"] >= param["hmaks"]:
        return None, "Harga min harus lebih kecil dari Harga maks."
    return nilai, None


def _cmd_pantau(kon, _status, _arg):
    return _panel_pantau(kon)


def _cmd_pantau_atur(kon, status, _arg):
    return _layar_atur_pantau(kon, status)


def _cmd_scan(kon, status, _arg):
    selang_fn = (lambda: selang(kon, status)) if status.get("polling_aktif") else None
    jumlah, lolos, kandidat = siklus(kon, status=status, selang=selang_fn)
    return (
        f"Scan selesai: {jumlah} pool SOL diperiksa, {lolos} tervalidasi, {kandidat} kandidat berpotensi.",
        _kb_scan(),
    )


_PERINTAH = {
    "start": _cmd_help,
    "help": _cmd_help,
    "status": _cmd_status,
    "ping": _cmd_ping,
    "trending": _cmd_trending,
    "kandidat": _cmd_kandidat,
    "filter": _cmd_filter,
    "cek": _cmd_cek,
    "wallet": _cmd_wallet,
    "mainaddress": _cmd_main_wallet,
    "main-wallet": _cmd_main_wallet,
    "wallet_tambah": _cmd_wallet_tambah,
    "wallet_hapus": _cmd_wallet_hapus,
    "pantau": _cmd_pantau,
    "pantau_atur": _cmd_pantau_atur,
    "scan": _cmd_scan,
}


def _jalankan_perintah(kon, status, cmd, arg):
    handler = _PERINTAH.get(cmd)
    if not handler:
        return f"Perintah /{cmd} tidak dikenal. Ketik /help untuk daftar perintah.", _kb_menu()
    try:
        return handler(kon, status, arg)
    except Exception as e:
        logging.exception("perintah /%s gagal", cmd)
        return f"Perintah /{cmd} gagal: {type(e).__name__}", _kb_menu()


def _prompt_input_filter(kunci, pesan_error=None):
    attr, _tipe, ket = config.FILTER_KUNCI[kunci]
    nilai = getattr(config, attr)
    bawah, atas, contoh = _BATAS_FILTER[kunci]
    baris = []
    if pesan_error:
        baris.append(f"❌ {pesan_error} (tidak disimpan)")
    baris.extend([
        f"Kirim nilai baru untuk {kunci} ({ket}).",
        f"Nilai sekarang: {nilai:g} | Batas wajar: {bawah:g} s/d {atas:g} | Contoh: {contoh}",
        "Ketik /batal untuk membatalkan.",
    ])
    markup = {
        "force_reply": True,
        "selective": True,
        "input_field_placeholder": contoh,
    }
    return "\n".join(baris), markup


def _prompt_input_wallet(pesan_error=None):
    baris = []
    if pesan_error:
        baris.append(f"❌ {pesan_error}")
    baris.extend([
        "Kirim alamat wallet, boleh diikuti label (contoh: 4F2a... Whale A).",
        "Ketik /batal untuk membatalkan.",
    ])
    markup = {
        "force_reply": True,
        "selective": True,
        "input_field_placeholder": "Alamat wallet [label]",
    }
    return "\n".join(baris), markup


def _prompt_input_pantau(kode, pesan_error=None):
    _, label, _, bawah, atas, _, satuan = config.PANTAU_PARAM[kode]
    baris = []
    if pesan_error:
        baris.append(f"❌ {html.escape(pesan_error)}")
    baris.extend([
        f"Ketik angka baru untuk <b>{html.escape(label)}</b>.",
        f"Rentang diizinkan: {bawah:g} s/d {atas:g} {satuan}",
        "Ketik /batal untuk membatalkan.",
    ])
    markup = {
        "force_reply": True,
        "selective": True,
        "input_field_placeholder": f"{bawah:g} - {atas:g}",
    }
    return "\n".join(baris), markup


def tangani_pesan(kon, status, teks):
    sekarang = time.time()
    menunggu = status.get("menunggu")
    if menunggu and sekarang > menunggu["kadaluarsa"]:
        status["menunggu"] = None
        menunggu = None
    if status.get("menunggu_cek") and sekarang > status["menunggu_cek"]:
        status["menunggu_cek"] = None
    menunggu_w = status.get("menunggu_wallet")
    if menunggu_w and sekarang > menunggu_w["kadaluarsa"]:
        status["menunggu_wallet"] = None
        menunggu_w = None
    menunggu_p = status.get("menunggu_pantau")
    if menunggu_p and sekarang > menunggu_p["kadaluarsa"]:
        status["menunggu_pantau"] = None
        menunggu_p = None

    if menunggu:
        if teks.lower() in ("/batal", "batal"):
            status["menunggu"] = None
            notify.kirim("Edit filter dibatalkan.")
            return
        if teks not in _TOMBOL_TEKS and not teks.startswith("/"):
            kunci = menunggu["kunci"]
            diubah, err = _simpan_batch_filter(kon, [(kunci, teks)])
            if err:
                menunggu["kadaluarsa"] = time.time() + 120
                prompt, markup = _prompt_input_filter(kunci, err)
                notify.kirim(prompt, reply_markup=markup)
                return
            status["menunggu"] = None
            notify.ubah_pesan(menunggu["chat_id"], menunggu["msg_id"], _daftar_filter(), reply_markup=_kb_filter())
            notify.kirim(f"✅ {diubah[0][0]} diperbarui menjadi {diubah[0][1]:g}.")
            return
        status["menunggu"] = None

    if menunggu_w:
        if teks.lower() in ("/batal", "batal"):
            status["menunggu_wallet"] = None
            notify.kirim("Tambah wallet dibatalkan.")
            return
        if teks not in _TOMBOL_TEKS and not teks.startswith("/"):
            ok, pesan = _tambah_wallet_proses(kon, teks)
            if not ok:
                menunggu_w["kadaluarsa"] = time.time() + 120
                prompt, markup = _prompt_input_wallet(pesan)
                notify.kirim(prompt, reply_markup=markup)
                return
            status["menunggu_wallet"] = None
            teks_panel, kb = _panel_wallet(kon)
            notify.ubah_pesan(menunggu_w["chat_id"], menunggu_w["msg_id"], teks_panel, reply_markup=kb, parse_mode="HTML")
            notify.kirim(pesan, parse_mode="HTML")
            return
        status["menunggu_wallet"] = None

    if menunggu_p:
        if teks.lower() in ("/batal", "batal"):
            status["menunggu_pantau"] = None
            notify.kirim("Edit parameter PANTAU dibatalkan.")
            return
        if teks not in _TOMBOL_TEKS and not teks.startswith("/"):
            kode = menunggu_p["kode"]
            nilai, err = _validasi_pantau_nilai(kon, kode, teks)
            if err:
                menunggu_p["kadaluarsa"] = time.time() + 120
                prompt, markup = _prompt_input_pantau(kode, err)
                notify.kirim(prompt, reply_markup=markup, parse_mode="HTML")
                return
            db.pantau_param_set(kon, kode, nilai)
            if kode == "maks":
                db.pantau_pangkas(kon, int(nilai))
            status["menunggu_pantau"] = None
            teks_layar, kb = _layar_param_pantau(kon, kode)
            notify.kirim(teks_layar, reply_markup=kb, parse_mode="HTML")
            return
        status["menunggu_pantau"] = None

    if teks in _TOMBOL_TEKS or teks.startswith("/"):
        if teks.lower() not in ("/batal", "batal"):
            main_wallet.batal_input(kon)
    else:
        mw_reply = main_wallet.handle_input(kon, teks)
        if mw_reply:
            notify.kirim(mw_reply[0], reply_markup=mw_reply[1])
            return

    alamat = _ekstrak_alamat(teks)
    if status.get("menunggu_cek"):
        if teks.lower() in ("/batal", "batal"):
            status["menunggu_cek"] = None
            notify.kirim("Cek pool dibatalkan.")
            return
        if teks not in _TOMBOL_TEKS and not teks.startswith("/"):
            status["menunggu_cek"] = None
            balasan, markup = _jalankan_perintah(kon, status, "cek", [alamat or teks.strip()])
            notify.kirim(balasan, reply_markup=markup)
            return
        status["menunggu_cek"] = None

    if teks in _TOMBOL_TEKS:
        cmd, arg = _TOMBOL_TEKS[teks], []
    elif teks.startswith("/"):
        bagian = teks.split()
        cmd = bagian[0].lstrip("/").split("@")[0].lower()
        arg = bagian[1:]
    elif alamat:
        cmd, arg = "cek", [alamat]
    else:
        return

    logging.info("Perintah Telegram diterima: /%s", cmd)
    if cmd == "start":
        notify.kirim(
            "Bot Screening LP Meteora aktif. Gunakan keyboard menu di bawah:",
            reply_markup=_REPLY_KEYBOARD,
        )
    balasan, markup = _jalankan_perintah(kon, status, cmd, arg)
    parse_mode = "HTML" if cmd.startswith(("wallet", "pantau")) else None
    notify.kirim(balasan, reply_markup=markup, parse_mode=parse_mode)


def _tangani_callback_wallet(kon, status, event, data):
    chat_id, msg_id = event["chat_id"], event["message_id"]
    if data == "w:home":
        notify.jawab_callback(event["id"])
        teks, kb = _panel_wallet(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data == "w:add":
        status["menunggu"] = None
        status["menunggu_cek"] = None
        status["menunggu_wallet"] = {
            "chat_id": chat_id,
            "msg_id": msg_id,
            "kadaluarsa": time.time() + 120,
        }
        notify.jawab_callback(event["id"], "Kirim alamat wallet")
        prompt, markup = _prompt_input_wallet()
        notify.kirim(prompt, chat_id=chat_id, reply_markup=markup)
        return
    if data == "w:notif":
        lama = db.pengaturan_ambil(kon, "notif_wallet", 1) == 1
        baru = 0.0 if lama else 1.0
        db.pengaturan_simpan(kon, "notif_wallet", baru)
        notify.jawab_callback(event["id"], f"Notifikasi wallet {'ON' if baru == 1.0 else 'OFF'}")
        teks, kb = _panel_wallet(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("w:del:ok:"):
        alamat = data[9:]
        if not _RE_ALAMAT.match(alamat):
            notify.jawab_callback(event["id"], "Alamat tidak valid")
            return
        db.wallet_hapus(kon, alamat)
        notify.jawab_callback(event["id"], "Wallet dihapus")
        teks, kb = _panel_wallet(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("w:del:"):
        alamat = data[6:]
        if not _RE_ALAMAT.match(alamat):
            notify.jawab_callback(event["id"], "Alamat tidak valid")
            return
        cocok = [row for row in db.wallet_daftar(kon) if row[0] == alamat]
        label = cocok[0][1] if cocok else ""
        notify.jawab_callback(event["id"])
        kb = _kb_inline([[_btn("✅ Ya", f"w:del:ok:{alamat}"), _btn("❌ Batal", f"w:open:{alamat}")]])
        notify.ubah_pesan(
            chat_id, msg_id,
            f"Hapus wallet <b>{_label_wallet(alamat, label)}</b>?\n<code>{alamat}</code>",
            reply_markup=kb, parse_mode="HTML",
        )
        return
    if data.startswith(("w:open:", "w:ref:")):
        refresh = data.startswith("w:ref:")
        alamat = data[6:] if refresh else data[7:]
        if not _RE_ALAMAT.match(alamat):
            notify.jawab_callback(event["id"], "Alamat tidak valid")
            return
        notify.jawab_callback(event["id"], "Memuat kartu wallet...")
        teks, kb = _kartu_wallet(kon, status, alamat, refresh=refresh)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    notify.jawab_callback(event["id"], "Tombol kedaluwarsa")


def _tangani_callback_pantau(kon, status, event, data):
    chat_id, msg_id = event["chat_id"], event["message_id"]
    if data == "p:home":
        notify.jawab_callback(event["id"])
        teks, kb = _panel_pantau(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data == "p:notif":
        lama = db.pengaturan_ambil(kon, "notif_pantau", 1) == 1
        baru = 0.0 if lama else 1.0
        db.pengaturan_simpan(kon, "notif_pantau", baru)
        notify.jawab_callback(event["id"], f"Notifikasi PANTAU {'ON' if baru == 1.0 else 'OFF'}")
        teks, kb = _panel_pantau(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("p:open:"):
        alamat = data[7:]
        if not _RE_ALAMAT.match(alamat):
            notify.jawab_callback(event["id"], "Alamat tidak valid")
            return
        notify.jawab_callback(event["id"])
        teks, kb = _kartu_pantau(kon, status, alamat)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("p:del:"):
        alamat = data[6:]
        if not _RE_ALAMAT.match(alamat):
            notify.jawab_callback(event["id"], "Alamat tidak valid")
            return
        db.pantau_hapus(kon, alamat)
        notify.jawab_callback(event["id"], "Dihapus dari pantau")
        teks, kb = _panel_pantau(kon)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    notify.jawab_callback(event["id"], "Tombol kedaluwarsa")


def _tangani_callback_pantau_atur(kon, status, event, data):
    chat_id, msg_id = event["chat_id"], event["message_id"]
    if data == "ps:home":
        notify.jawab_callback(event["id"])
        teks, kb = _layar_atur_pantau(kon, status)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("ps:pre:"):
        nama = data[7:]
        if nama not in config.PANTAU_PRESET:
            notify.jawab_callback(event["id"], "Preset tidak dikenal")
            return
        for k, v in config.PANTAU_PRESET[nama].items():
            db.pantau_param_set(kon, k, v)
        notify.jawab_callback(event["id"], f"Preset {nama.capitalize()} aktif")
        teks, kb = _layar_atur_pantau(kon, status)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data == "ps:reset":
        notify.jawab_callback(event["id"])
        kb = _kb_inline([[_btn("✅ Ya", "ps:reset:ok"), _btn("❌ Batal", "ps:home")]])
        notify.ubah_pesan(
            chat_id, msg_id,
            "Reset semua filter PANTAU ke bawaan (Seimbang)?",
            reply_markup=kb, parse_mode="HTML",
        )
        return
    if data == "ps:reset:ok":
        db.pantau_param_reset(kon)
        param = db.pantau_param_ambil(kon)
        db.pantau_pangkas(kon, int(param["maks"]))
        notify.jawab_callback(event["id"], "Semua filter PANTAU direset")
        teks, kb = _layar_atur_pantau(kon, status)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("ps:p:"):
        kode = data[5:]
        if kode not in config.PANTAU_PARAM:
            notify.jawab_callback(event["id"], "Parameter tidak dikenal")
            return
        notify.jawab_callback(event["id"])
        teks, kb = _layar_param_pantau(kon, kode)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith(("ps:-:", "ps:+:")):
        tanda = -1 if data.startswith("ps:-:") else 1
        kode = data[5:]
        if kode not in config.PANTAU_PARAM:
            notify.jawab_callback(event["id"], "Parameter tidak dikenal")
            return
        param = db.pantau_param_ambil(kon)
        _, label, _, bawah, atas, langkah, satuan = config.PANTAU_PARAM[kode]
        lama = param[kode]
        baru = round(max(bawah, min(atas, lama + tanda * langkah)), 4)
        if abs(baru - lama) < 1e-9:
            notify.jawab_callback(event["id"], "Sudah di batas")
            return
        param[kode] = baru
        if param["hmin"] >= param["hmaks"]:
            notify.jawab_callback(event["id"], "Harga min harus lebih kecil dari Harga maks")
            return
        db.pantau_param_set(kon, kode, baru)
        if kode == "maks":
            db.pantau_pangkas(kon, int(baru))
        notify.jawab_callback(event["id"], f"{label}: {baru:g}{satuan}")
        teks, kb = _layar_param_pantau(kon, kode)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("ps:def:"):
        kode = data[7:]
        if kode not in config.PANTAU_PARAM:
            notify.jawab_callback(event["id"], "Parameter tidak dikenal")
            return
        param = db.pantau_param_ambil(kon)
        _, label, bawaan, _, _, _, satuan = config.PANTAU_PARAM[kode]
        if abs(param[kode] - bawaan) < 1e-9:
            notify.jawab_callback(event["id"], "Sudah di bawaan")
            return
        param[kode] = bawaan
        if param["hmin"] >= param["hmaks"]:
            notify.jawab_callback(event["id"], "Harga min harus lebih kecil dari Harga maks")
            return
        db.pantau_param_reset(kon, kode)
        if kode == "maks":
            db.pantau_pangkas(kon, int(bawaan))
        notify.jawab_callback(event["id"], f"{label}: {bawaan:g}{satuan}")
        teks, kb = _layar_param_pantau(kon, kode)
        notify.ubah_pesan(chat_id, msg_id, teks, reply_markup=kb, parse_mode="HTML")
        return
    if data.startswith("ps:set:"):
        kode = data[7:]
        if kode not in config.PANTAU_PARAM:
            notify.jawab_callback(event["id"], "Parameter tidak dikenal")
            return
        status["menunggu"] = None
        status["menunggu_cek"] = None
        status["menunggu_wallet"] = None
        status["menunggu_pantau"] = {
            "kode": kode,
            "chat_id": chat_id,
            "msg_id": msg_id,
            "kadaluarsa": time.time() + 120,
        }
        notify.jawab_callback(event["id"], "Ketik angka baru")
        prompt, markup = _prompt_input_pantau(kode)
        notify.kirim(prompt, chat_id=chat_id, reply_markup=markup, parse_mode="HTML")
        return
    notify.jawab_callback(event["id"], "Tombol kedaluwarsa")


def tangani_callback(kon, status, event):
    data = event["data"]
    prefix = ":".join(data.split(":", 2)[:2]) if data.startswith(("w:", "p:", "ps:")) else data
    logging.info("Tombol inline ditekan: %s", prefix)
    chat_id, msg_id = event["chat_id"], event["message_id"]

    if data == "m:home":
        notify.jawab_callback(event["id"])
        balasan, markup = _cmd_help(kon, status, [])
        notify.ubah_pesan(chat_id, msg_id, balasan, reply_markup=markup)
        return

    if data.startswith("mw:"):
        status["menunggu"] = None
        status["menunggu_cek"] = None
        status["menunggu_wallet"] = None
        status["menunggu_pantau"] = None
        notify.jawab_callback(event["id"], "Memproses Main Wallet...")
        balasan, markup, edit = main_wallet.handle_callback(kon, event)
        if edit:
            notify.ubah_pesan(chat_id, msg_id, balasan, reply_markup=markup)
        else:
            notify.kirim(balasan, chat_id=chat_id, reply_markup=markup)
        return

    main_wallet.batal_input(kon)

    if data.startswith("w:"):
        _tangani_callback_wallet(kon, status, event, data)
        return

    if data.startswith("ps:"):
        _tangani_callback_pantau_atur(kon, status, event, data)
        return

    if data.startswith("p:"):
        _tangani_callback_pantau(kon, status, event, data)
        return

    if data.startswith("fedit:"):
        kunci = data[6:]
        if kunci not in config.FILTER_KUNCI:
            notify.jawab_callback(event["id"], "Filter tidak dikenal")
            return
        status["menunggu_cek"] = None
        status["menunggu_wallet"] = None
        status["menunggu_pantau"] = None
        status["menunggu"] = {
            "kunci": kunci,
            "chat_id": chat_id,
            "msg_id": msg_id,
            "kadaluarsa": time.time() + 120,
        }
        notify.jawab_callback(event["id"], f"Kirim nilai baru {kunci}")
        prompt, markup = _prompt_input_filter(kunci)
        notify.kirim(prompt, chat_id=chat_id, reply_markup=markup)
        return

    if data.startswith("cmd:"):
        cmd = data[4:]
        notify.jawab_callback(event["id"], f"Memproses /{cmd}...")
        balasan, markup = _jalankan_perintah(kon, status, cmd, [])
        if cmd in ("scan", "cek"):
            notify.kirim(balasan, chat_id=chat_id, reply_markup=markup)
        else:
            notify.ubah_pesan(chat_id, msg_id, balasan, reply_markup=markup)
        return

    if data.startswith(("trend:", "kand:")):
        tipe, batas = data.split(":", 1)
        cmd = "trending" if tipe == "trend" else "kandidat"
        notify.jawab_callback(event["id"], f"Memuat Top {batas}...")
        balasan, markup = _jalankan_perintah(kon, status, cmd, [batas])
        notify.ubah_pesan(chat_id, msg_id, balasan, reply_markup=markup)
        return

    if data.startswith("cek:"):
        alamat = data[4:]
        notify.jawab_callback(event["id"], "Mengecek detail pool...")
        balasan, markup = _jalankan_perintah(kon, status, "cek", [alamat])
        notify.kirim(balasan, chat_id=chat_id, reply_markup=markup)
        return

    if data.startswith("flt:"):
        aksi = data[4:]
        if aksi == "reset":
            db.reset_filter(kon)
            toast = "Filter dikembalikan ke default"
        elif aksi in _PRESET_FILTER:
            diubah, err = _simpan_batch_filter(kon, list(_PRESET_FILTER[aksi].items()))
            toast = f"Preset {aksi} diterapkan" if not err else err
        elif ":" in aksi:
            k, v = aksi.split(":", 1)
            diubah, err = _simpan_batch_filter(kon, [(k, v)])
            toast = f"{diubah[0][0]} = {diubah[0][1]:g}" if not err else err
        else:
            toast = "Aksi filter tidak dikenal"
        notify.jawab_callback(event["id"], toast)
        notify.ubah_pesan(chat_id, msg_id, _daftar_filter(), reply_markup=_kb_filter())
        return

    notify.jawab_callback(event["id"], "Tombol tidak dikenal")


def _proses_events(kon, status, events):
    for ev in events:
        if ev["jenis"] == "callback":
            tangani_callback(kon, status, ev)
        else:
            tangani_pesan(kon, status, ev["teks"])


def selang(kon, status):
    """Proses tombol Telegram di sela siklus tanpa thread, paling sering tiap 3 detik."""
    if not status.get("polling_aktif"):
        return
    sekarang = time.monotonic()
    if sekarang - status.get("terakhir_selang", 0.0) < 3.0:
        return
    status["terakhir_selang"] = sekarang
    events, offset, ok = notify.ambil_interaksi(status.get("offset"), timeout=0)
    if ok:
        status["offset"] = offset
        _proses_events(kon, status, events)


def siklus_wallet(kon, status, selang_fn=None):
    """Periksa posisi terbuka baru tiap wallet terpantau dan kirim notifikasi."""
    daftar = db.wallet_daftar(kon)
    if not daftar:
        return 0, 0

    notif_on = db.pengaturan_ambil(kon, "notif_wallet", 1) == 1
    mulai = time.monotonic()
    indeks_tvl = {p["alamat"]: p["tvl"] for p in status.get("pools", [])}
    anggaran = {"sisa": wallet.TVL_FALLBACK_MAKS}
    diperiksa, notif_baru = 0, 0

    for alamat, label, _ in daftar:
        if selang_fn:
            selang_fn()
        if time.monotonic() - mulai >= config.SIKLUS_BATAS_DETIK:
            logging.warning("siklus_wallet mencapai batas waktu %ds", config.SIKLUS_BATAS_DETIK)
            break
        terbuka, terpotong = wallet.posisi_terbuka(alamat)
        if terbuka is None or terpotong:
            continue
        diperiksa += 1
        lama = db.pos_ambil(kon, alamat)
        sekarang = {p["pool"] for p in terbuka}
        baru = [p for p in terbuka if p["pool"] not in lama]
        gagal = set()

        if baru and notif_on:
            wr = wallet.hitung_winrate(wallet.posisi_tertutup(alamat))
            nama = _label_wallet(alamat, label)
            for p in baru:
                tvl_teks = _fmt_usd_pendek(wallet.tvl_pool(p["pool"], indeks_tvl, anggaran))
                teks = "\n".join([
                    f"🆕 <b>Wallet {nama} membuka posisi</b>",
                    f"{html.escape(p['pasangan'])} · TVL {tvl_teks} · saldo ${p['saldo']:,.0f}",
                    f"Winrate wallet: {wr['teks']}",
                ])
                kb = _kb_inline([[
                    _btn("🌐 Meteora", url=p["link"]),
                    _btn("👛 Kartu wallet", f"w:open:{alamat}"),
                ]])
                if notify.kirim(teks, reply_markup=kb, parse_mode="HTML"):
                    notif_baru += 1
                else:
                    gagal.add(p["pool"])

        db.pos_ganti(kon, alamat, sekarang - gagal)
    return diperiksa, notif_baru


def jeda_dengan_polling(kon, status, sampai):
    while True:
        sisa = sampai - time.monotonic()
        if sisa <= 0:
            return
        events, offset, ok = notify.ambil_interaksi(status.get("offset"), timeout=min(15, max(1, int(sisa))))
        if not ok:
            time.sleep(min(10, max(1, sisa)))
            continue
        status["offset"] = offset
        _proses_events(kon, status, events)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uji = "--once" in sys.argv
    if not uji and not (config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID):
        sys.exit("Isi TELEGRAM_TOKEN dan TELEGRAM_CHAT_ID di .env, atau pakai --once")
    kon = db.buka()
    db.muat_filter(kon)
    main_wallet.init_db(kon)
    status = {
        "mulai": time.time(),
        "siklus_terakhir": None,
        "jumlah_pool": 0,
        "jumlah_lolos": 0,
        "pools": [],
        "offset": None,
        "polling_aktif": not uji,
        "terakhir_selang": 0.0,
        "scan_berjalan": False,
    }
    if not uji:
        bot_id = config.TELEGRAM_TOKEN.split(":", 1)[0].strip()
        if str(config.TELEGRAM_CHAT_ID).strip() == bot_id:
            logging.warning(
                "TELEGRAM_CHAT_ID (%s) sama dengan ID bot sendiri! "
                "Ganti dengan User ID Telegram Anda (cek lewat @userinfobot), bukan ID bot.",
                bot_id,
            )
        ok, info, _ = notify.cek_koneksi()
        if ok:
            logging.info("Telegram terhubung sebagai %s", info)
            notify.atur_menu_perintah(MENU_PERINTAH)
        else:
            logging.warning("Telegram tidak terhubung; periksa TELEGRAM_TOKEN di .env")
    selang_fn = lambda: selang(kon, status)
    jadwal_lp = 0.0
    jadwal_wallet = 0.0
    jadwal_main_wallet = 0.0
    try:
        while True:
            sekarang = time.monotonic()
            if sekarang >= jadwal_lp:
                try:
                    siklus(kon, uji, status=status, selang=selang_fn)
                except Exception:
                    logging.exception("siklus gagal")
                jadwal_lp = time.monotonic() + config.INTERVAL_DETIK
            if uji:
                break
            if sekarang >= jadwal_main_wallet:
                try:
                    main_wallet.monitor(kon, selang_fn=selang_fn)
                except Exception:
                    logging.exception("siklus_main_wallet gagal")
                jadwal_main_wallet = time.monotonic() + config.INTERVAL_DETIK
            if sekarang >= jadwal_wallet:
                try:
                    siklus_wallet(kon, status, selang_fn=selang_fn)
                except Exception:
                    logging.exception("siklus_wallet gagal")
                jadwal_wallet = time.monotonic() + config.WALLET_INTERVAL_DETIK
            berikutnya = min(jadwal_lp, jadwal_wallet, jadwal_main_wallet)
            jeda_dengan_polling(kon, status, berikutnya)
    except KeyboardInterrupt:
        logging.info("bot dihentikan")
    finally:
        kon.close()


if __name__ == "__main__":
    main()
