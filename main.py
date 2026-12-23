import logging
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

MENU_PERINTAH = [
    ("help", "Daftar perintah bot"),
    ("status", "Status bot, siklus, dan database TVL"),
    ("ping", "Tes koneksi & latensi ke semua API"),
    ("trending", "Top pool SOL by fee/TVL 30m saat ini"),
    ("kandidat", "Pool TVL $10k-$40k teratas & alasan gagal"),
    ("filter", "Lihat atau ubah filter tanpa edit kode"),
    ("cek", "Cek detail 1 pool: /cek <alamat_pool|simbol>"),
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
        [{"text": "🎯 Kandidat"}, {"text": "⚙️ Filter"}],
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
        [_btn("🎯 Kandidat", "cmd:kandidat"), _btn("⚙️ Filter", "cmd:filter")],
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


def _kb_filter():
    return _kb_inline([
        [_btn("🟢 Longgar (Fee 0.2%)", "flt:longgar"), _btn("🟡 Sedang (Fee 0.5%)", "flt:sedang")],
        [_btn("MCap ≥300K", "flt:mcap:300000"), _btn("MCap ≥500K", "flt:mcap:500000"), _btn("MCap Off", "flt:mcap:0")],
        [_btn("Fee ≥0.2%", "flt:fee:0.2"), _btn("Fee ≥0.5%", "flt:fee:0.5"), _btn("Fee ≥1.0%", "flt:fee:1.0")],
        [_btn("TVL 5K-40K", "flt:tvl5k"), _btn("TVL 10K-40K", "flt:tvl10k"), _btn("TVL 10K-100K", "flt:tvl100k")],
        [_btn("🔴 Reset Default", "flt:reset"), _btn("🔍 Scan Sekarang", "cmd:scan")],
    ])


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


def _cmd_cek(kon, status, arg):
    if not arg:
        return "Pemakaian: /cek <alamat_pool_atau_simbol>", _kb_menu()
    kueri = arg[0]
    pools = _pools_segar(status)
    pool = next((p for p in pools if p["alamat"] == kueri or p["mint"] == kueri), None)
    if pool is None:
        cocok = [p for p in pools if p["simbol"].upper() == kueri.upper()]
        pool = max(cocok, key=lambda p: p["tvl"], default=None)
    if pool is None:
        return f"Pool '{kueri}' tidak ditemukan di daftar SOL aktif (TVL >= ${config.TVL_SNAPSHOT_MIN:,}).", _kb_menu()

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
        "Ketuk tombol di bawah untuk ubah cepat, atau ketik:",
        "/filter mcap 300k",
        "/filter tvl_min 5k tvl_max 50k fee 0.3",
    ])
    return "\n".join(baris)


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

    diubah = []
    for i in range(0, len(token), 2):
        raw_k, raw_v = token[i].lower(), token[i + 1]
        kunci = config.FILTER_ALIAS.get(raw_k, raw_k)
        if kunci not in config.FILTER_KUNCI:
            return f"Kunci filter '{raw_k}' tidak dikenal. Ketik /filter untuk daftar kunci.", _kb_filter()
        try:
            nilai = _parse_angka(raw_v)
        except ValueError:
            return f"Nilai '{raw_v}' untuk {kunci} bukan angka valid (contoh: 300k atau 0.5).", _kb_filter()
        nilai_baru = db.simpan_filter(kon, kunci, nilai)
        diubah.append(f"- {kunci} = {nilai_baru:g}")

    pesan = ["Filter diperbarui & disimpan:", *diubah]
    if config.TVL_MIN > config.TVL_MAX:
        pesan.append("Peringatan: tvl_min > tvl_max.")
    if config.BIN_STEP_MIN > config.BIN_STEP_MAX:
        pesan.append("Peringatan: bin_min > bin_max.")
    if config.UMUR_JAM_MIN > config.UMUR_JAM_MAX:
        pesan.append("Peringatan: umur_min > umur_max.")
    pesan.append("\n" + _daftar_filter())
    return "\n".join(pesan), _kb_filter()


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


def tangani_pesan(kon, status, teks):
    if teks in _TOMBOL_TEKS:
        cmd, arg = _TOMBOL_TEKS[teks], []
    elif teks.startswith("/"):
        bagian = teks.split()
        cmd = bagian[0].lstrip("/").split("@")[0].lower()
        arg = bagian[1:]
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

    if data.startswith("cmd:"):
        cmd = data[4:]
        notify.jawab_callback(event["id"], f"Memproses /{cmd}...")
        balasan, markup = _jalankan_perintah(kon, status, cmd, [])
        if cmd in ("scan",):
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
            for k, v in _PRESET_FILTER[aksi].items():
                db.simpan_filter(kon, k, v)
            toast = f"Preset {aksi} diterapkan"
        elif ":" in aksi:
            k, v = aksi.split(":", 1)
            kunci = config.FILTER_ALIAS.get(k, k)
            if kunci in config.FILTER_KUNCI:
                db.simpan_filter(kon, kunci, float(v))
                toast = f"{kunci} = {float(v):g}"
            else:
                toast = "Filter tidak dikenal"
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


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uji = "--once" in sys.argv
    if not uji and not (config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID):
        sys.exit("Isi TELEGRAM_TOKEN dan TELEGRAM_CHAT_ID di .env, atau pakai --once")
    kon = db.buka()
    db.muat_filter(kon)
    status = {"mulai": time.time(), "siklus_terakhir": None, "jumlah_pool": 0, "jumlah_lolos": 0, "pools": []}
    offset = None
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
    try:
        while True:
            try:
                siklus(kon, uji, status=status)
            except Exception:
                logging.exception("siklus gagal")
            if uji:
                break
            offset = jeda_dengan_polling(kon, status, offset)
    except KeyboardInterrupt:
        logging.info("bot dihentikan")
    finally:
        kon.close()


if __name__ == "__main__":
    main()
