import logging
import math
import re
import sys
import threading
import time

import checks
import config
import db
import jupiter
import meteora
import net
import notify
import position_monitor
import rugcheck

MENU_PERINTAH = [
    ("help", "Daftar perintah bot"),
    ("status", "Status bot, siklus, dan database TVL"),
    ("ping", "Tes koneksi & latensi ke semua API"),
    ("trending", "Top pool SOL by fee/TVL 30m saat ini"),
    ("kandidat", "Pool TVL $10k-$40k teratas & alasan gagal"),
    ("filter", "Lihat atau ubah filter tanpa edit kode"),
    ("cek", "Cek detail 1 pool: /cek <alamat_pool|simbol>"),
    ("scan", "Jalankan screening siklus sekarang"),
    ("positions", "Lihat posisi LP wallet Anda beserta PnL dan fee"),
    ("wallet", "Lihat atau ganti main wallet LP monitor"),
    ("risk", "Lihat atau ubah ambang peringatan meme/SOL"),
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


def periksa(kon, pool):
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

    token = jupiter.ambil_token(pool["mint"])
    ok, alasan = checks.cek_harga(token)
    if not ok:
        return kandidat_gagal("Harga Jupiter", alasan)
    catatan.append(alasan)

    ok, alasan = checks.cek_pvp(pool, meteora.cari_simbol(pool["simbol"]))
    if not ok:
        return kandidat_gagal("Anti PvP", alasan)
    catatan.append(alasan)

    ok, alasan = checks.cek_rug(rugcheck.ambil_laporan(pool["mint"]), pool)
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


def siklus(kon, uji=False, status=None):
    pools = _ambil_pools_sol()
    db.simpan_tvl(kon, pools)

    tervalidasi, kandidat = [], []
    for pool in pools:
        try:
            hasil = periksa(kon, pool)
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

    if status is not None:
        status["siklus_terakhir"] = time.time()
        status["jumlah_pool"] = len(pools)
        status["jumlah_lolos"] = len(tervalidasi)
        status["jumlah_kandidat"] = len(kandidat)
        status["pools"] = pools

    logging.info(
        "%d pool SOL diperiksa, %d tervalidasi, %d kandidat berpotensi",
        len(pools), len(tervalidasi), len(kandidat),
    )
    for _, pool, pesan in sorted(tervalidasi, key=lambda item: (item[0], item[1]["alamat"]), reverse=True):
        _kirim_sekali(kon, pool["alamat"], pool, pesan, uji)
    for _, pool, pesan in sorted(kandidat, key=lambda item: (item[0], item[1]["alamat"]), reverse=True):
        _kirim_sekali(kon, f"kandidat:{pool['alamat']}", pool, pesan, uji)
    return len(pools), len(tervalidasi), len(kandidat)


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
        [{"text": "⚙️ Filter"}, {"text": "📊 Status"}],
        [{"text": "🌐 Tes Jaringan"}, {"text": "❓ Bantuan"}],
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
        [_btn("⚙️ Filter", "cmd:filter"), _btn("📊 Status", "cmd:status")],
        [_btn("🌐 Tes Jaringan", "cmd:ping")],
        [_btn("👛 Main Wallet", "cmd:wallet"), _btn("⚠️ Risk Settings", "cmd:risk")],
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


def _cmd_positions(kon, _status, _arg):
    return position_monitor.laporan(kon), _kb_menu()


def _cmd_positions(kon, _status, _arg):
    return position_monitor.laporan(kon), _kb_menu()


def _kb_risk():
    cfg = position_monitor.pengaturan_runtime()
    return _kb_inline([
        [_btn(f"WARNING · {cfg['warn']:g}%", "lpset:warn"), _btn(f"CRITICAL · {cfg['critical']:g}%", "lpset:critical")],
        [_btn("👛 Ganti Main Wallet", "lpwallet:set"), _btn("🧹 Hapus Wallet", "lpwallet:clear")],
        [_btn("🔄 Refresh", "cmd:risk"), _btn("📊 Posisi", "cmd:positions")],
    ])


def _cmd_wallet(kon, status, arg):
    if arg:
        if len(arg) == 1 and arg[0].lower() in ("clear", "hapus", "off"):
            position_monitor.set_wallet(kon, "")
            return "✅ Main wallet dihapus. LP monitor sekarang nonaktif; screening utama tetap berjalan.", _kb_menu()
        wallet = _ekstrak_alamat(arg[0])
        if not wallet:
            return "Alamat wallet Solana tidak valid. Kirim alamat publik base58 (32–44 karakter), atau gunakan /wallet clear.", _kb_menu()
        position_monitor.set_wallet(kon, wallet)
        return f"✅ Main wallet diperbarui:\n{wallet}\nMonitoring posisi aktif pada siklus berikutnya.", _kb_risk()
    status["menunggu"] = {"jenis": "lp_wallet", "kadaluarsa": time.time() + 180}
    return "Kirim alamat publik Solana untuk dijadikan main wallet.\nKetik /batal untuk membatalkan. Private key/seed phrase tidak diperlukan.", {"force_reply": True, "selective": True, "input_field_placeholder": "Public Solana wallet address"}


def _cmd_risk(kon, _status, arg):
    if len(arg) == 2 and arg[0].lower() in ("warn", "warning", "critical", "crit"):
        key = "critical" if arg[0].lower() in ("critical", "crit") else "warn"
        try:
            value = position_monitor.set_threshold(kon, key, _parse_angka(arg[1]))
        except (ValueError, TypeError) as exc:
            return f"❌ {exc}", _kb_risk()
        return f"✅ Ambang {key.upper()} diperbarui menjadi {value:g}%.", _kb_risk()
    cfg = position_monitor.pengaturan_runtime()
    wallet = cfg["wallet"] or "(belum diatur)"
    text = "\n".join([
        "LP POSITION RISK SETTINGS",
        f"Main wallet: {wallet}",
        f"WARNING: turun {cfg['warn']:g}% dari baseline meme/SOL",
        f"CRITICAL: turun {cfg['critical']:g}% dari baseline meme/SOL",
        "Ambang berlaku walaupun posisi masih IN RANGE.",
        "",
        "Ubah cepat: /risk warn 30 atau /risk critical 50",
    ])
    return text, _kb_risk()

def _cmd_scan(kon, status, _arg):
    jumlah, lolos, kandidat = siklus(kon, status=status)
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
    "scan": _cmd_scan,
    "positions": _cmd_positions,
    "wallet": _cmd_wallet,
    "risk": _cmd_risk,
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


def tangani_pesan(kon, status, teks):
    menunggu = status.get("menunggu")
    if menunggu and time.time() > menunggu["kadaluarsa"]:
        status["menunggu"] = None
        menunggu = None
    if status.get("menunggu_cek") and time.time() > status["menunggu_cek"]:
        status["menunggu_cek"] = None

    if menunggu and menunggu.get("jenis") in ("lp_wallet", "lp_threshold"):
        jenis = menunggu["jenis"]
        if teks.lower() in ("/batal", "batal"):
            status["menunggu"] = None
            notify.kirim("Pengaturan LP dibatalkan.")
            return
        if teks not in _TOMBOL_TEKS and not teks.startswith("/"):
            try:
                if jenis == "lp_wallet":
                    wallet = _ekstrak_alamat(teks)
                    if not wallet:
                        raise ValueError("Alamat wallet Solana tidak valid. Kirim alamat publik base58 32–44 karakter.")
                    position_monitor.set_wallet(kon, wallet)
                    pesan = "Main wallet diperbarui: " + wallet + "\nMonitor aktif pada siklus berikutnya."
                else:
                    value = position_monitor.set_threshold(kon, menunggu["kunci"], _parse_angka(teks))
                    pesan = "Ambang " + menunggu["kunci"].upper() + " diperbarui menjadi " + str(value) + "%."
            except (ValueError, TypeError) as exc:
                menunggu["kadaluarsa"] = time.time() + 180
                notify.kirim("Input tidak valid: " + str(exc) + "\nKirim nilai yang valid atau /batal.")
                return
            status["menunggu"] = None
            notify.kirim("✅ " + pesan, reply_markup=_kb_risk())
            return
        status["menunggu"] = None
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

    logging.info("Perintah Telegram diterima: %s", teks)
    if cmd == "start":
        notify.kirim(
            "Bot Screening LP Meteora aktif. Gunakan keyboard menu di bawah:",
            reply_markup=_REPLY_KEYBOARD,
        )
    balasan, markup = _jalankan_perintah(kon, status, cmd, arg)
    notify.kirim(balasan, reply_markup=markup)


def tangani_callback(kon, status, event):
    data = event["data"]
    logging.info("Tombol inline ditekan: %s", data)
    chat_id, msg_id = event["chat_id"], event["message_id"]

    if data.startswith("fedit:"):
        kunci = data[6:]
        if kunci not in config.FILTER_KUNCI:
            notify.jawab_callback(event["id"], "Filter tidak dikenal")
            return
        status["menunggu_cek"] = None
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

    if data == "lpwallet:clear":
        position_monitor.set_wallet(kon, "")
        notify.jawab_callback(event["id"], "Main wallet dihapus")
        notify.ubah_pesan(chat_id, msg_id, "Main wallet dihapus. LP monitor nonaktif; screening utama tetap berjalan.", reply_markup=_kb_menu())
        return

    if data == "lpwallet:set" or data.startswith("lpset:"):
        if data == "lpwallet:set":
            status["menunggu"] = {"jenis": "lp_wallet", "kadaluarsa": time.time() + 180}
            prompt = "Kirim alamat publik Solana untuk dijadikan main wallet.\nPrivate key/seed phrase tidak diperlukan. Ketik /batal untuk membatalkan."
            markup = {"force_reply": True, "selective": True, "input_field_placeholder": "Public Solana wallet address"}
        else:
            key = data.split(":", 1)[1]
            if key not in ("warn", "critical"):
                notify.jawab_callback(event["id"], "Ambang tidak dikenal")
                return
            status["menunggu"] = {"jenis": "lp_threshold", "kunci": key, "kadaluarsa": time.time() + 180}
            current = config.LPMON_DROP_WARN if key == "warn" else config.LPMON_DROP_CRITICAL
            prompt = "Kirim ambang " + key.upper() + " baru dalam persen. Nilai sekarang: " + str(current) + "%.\nWARNING harus lebih kecil daripada CRITICAL. Ketik /batal untuk membatalkan."
            markup = {"force_reply": True, "selective": True, "input_field_placeholder": "Contoh: 30"}
        notify.jawab_callback(event["id"], "Menunggu input...")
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


def jeda_dengan_polling(kon, status, offset):
    batas = time.time() + config.INTERVAL_DETIK
    while True:
        sisa = batas - time.time()
        if sisa <= 0:
            return offset
        events, offset, ok = notify.ambil_interaksi(offset, timeout=min(15, max(1, int(sisa))))
        if not ok:
            time.sleep(min(10, max(1, sisa)))
            continue
        for ev in events:
            if ev["jenis"] == "callback":
                tangani_callback(kon, status, ev)
            else:
                tangani_pesan(kon, status, ev["teks"])


def _lp_monitor_worker(stop_event):
    kon_lp = db.buka()
    last_settings = None
    next_poll = 0.0
    try:
        while not stop_event.wait(5):
            settings = (config.WALLET_ADDRESS, config.LPMON_DROP_WARN, config.LPMON_DROP_CRITICAL)
            if not settings[0]:
                last_settings = settings
                continue
            now = time.monotonic()
            changed = settings != last_settings
            if not changed and now < next_poll:
                continue
            try:
                hasil = position_monitor.siklus(kon_lp)
                logging.info('LP monitor background: %s', hasil)
            except Exception:
                logging.exception('LP monitor background gagal; screening utama tetap berjalan')
            last_settings = settings
            next_poll = time.monotonic() + config.LPMON_INTERVAL
    finally:
        kon_lp.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uji = "--once" in sys.argv
    if not uji and not (config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID):
        sys.exit("Isi TELEGRAM_TOKEN dan TELEGRAM_CHAT_ID di .env, atau pakai --once")
    kon = db.buka()
    db.muat_filter(kon)
    position_monitor.muat_pengaturan(kon)
    status = {"mulai": time.time(), "siklus_terakhir": None, "jumlah_pool": 0, "jumlah_lolos": 0, "pools": []}
    offset = None
    stop_lp_monitor = threading.Event()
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
            threading.Thread(target=_lp_monitor_worker, args=(stop_lp_monitor,), name='lp-position-monitor', daemon=True).start()
        else:
            logging.warning("Telegram tidak terhubung; periksa TELEGRAM_TOKEN di .env")
    try:
        while True:
            try:
                siklus(kon, uji, status=status)
                if uji and config.WALLET_ADDRESS:
                    logging.info('LP monitor one-shot: %s', position_monitor.siklus(kon))
            except Exception:
                logging.exception("siklus gagal")
            if uji:
                break
            offset = jeda_dengan_polling(kon, status, offset)
    except KeyboardInterrupt:
        logging.info("bot dihentikan")
    finally:
        stop_lp_monitor.set()
        kon.close()


if __name__ == "__main__":
    main()
