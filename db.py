import sqlite3
import time

import config


def buka(berkas=config.DB_FILE):
    kon = sqlite3.connect(berkas)
    kon.executescript("""
        CREATE TABLE IF NOT EXISTS tvl (pool TEXT, waktu INTEGER, tvl REAL);
        CREATE INDEX IF NOT EXISTS idx_tvl ON tvl (pool, waktu);
        CREATE TABLE IF NOT EXISTS terkirim (pool TEXT PRIMARY KEY, waktu INTEGER);
        CREATE TABLE IF NOT EXISTS pengaturan (kunci TEXT PRIMARY KEY, nilai REAL);
        CREATE TABLE IF NOT EXISTS wallet (alamat TEXT PRIMARY KEY, label TEXT, dibuat INTEGER);
        CREATE TABLE IF NOT EXISTS wallet_pos (wallet TEXT, pool TEXT, PRIMARY KEY (wallet, pool));
        CREATE TABLE IF NOT EXISTS snap_token (mint TEXT, waktu INTEGER, holders INTEGER, t10 REAL, PRIMARY KEY (mint, waktu));
        CREATE INDEX IF NOT EXISTS idx_snap_token_waktu ON snap_token (waktu);
        CREATE TABLE IF NOT EXISTS snap_vol (pool TEXT, waktu INTEGER, vol REAL, PRIMARY KEY (pool, waktu));
        CREATE INDEX IF NOT EXISTS idx_snap_vol_waktu ON snap_vol (waktu);
        CREATE TABLE IF NOT EXISTS pantau (pool TEXT PRIMARY KEY, mint TEXT, simbol TEXT, masuk INTEGER);
    """)
    return kon


def simpan_tvl(kon, pools):
    sekarang = int(time.time())
    with kon:
        kon.executemany("INSERT INTO tvl VALUES (?, ?, ?)",
                        [(p["alamat"], sekarang, p["tvl"]) for p in pools])
        kon.execute("DELETE FROM tvl WHERE waktu < ?",
                    (sekarang - config.TVL_SIMPAN_JAM * 3600,))
        kon.execute("DELETE FROM snap_token WHERE waktu < ?", (sekarang - 3 * 3600,))
        kon.execute("DELETE FROM snap_vol WHERE waktu < ?", (sekarang - 3 * 3600,))


def riwayat_tvl(kon, pool):
    batas = int(time.time()) - config.TVL_JENDELA_JAM * 3600
    return kon.execute("SELECT waktu, tvl FROM tvl WHERE pool = ? AND waktu >= ?",
                       (pool, batas)).fetchall()


def sudah_dikirim(kon, pool):
    batas = int(time.time()) - config.KIRIM_ULANG_JAM * 3600
    return kon.execute("SELECT 1 FROM terkirim WHERE pool = ? AND waktu >= ?",
                       (pool, batas)).fetchone() is not None


def tandai_dikirim(kon, pool):
    with kon:
        kon.execute("INSERT OR REPLACE INTO terkirim VALUES (?, ?)", (pool, int(time.time())))


def ringkasan(kon):
    """Kembalikan statistik snapshot TVL dan riwayat notifikasi."""
    baris_tvl, pool_unik, tertua, terbaru = kon.execute(
        "SELECT COUNT(*), COUNT(DISTINCT pool), MIN(waktu), MAX(waktu) FROM tvl"
    ).fetchone()
    batas = int(time.time()) - config.KIRIM_ULANG_JAM * 3600
    terkirim_baru = kon.execute(
        "SELECT COUNT(*) FROM terkirim WHERE waktu >= ?", (batas,)
    ).fetchone()[0]
    terkirim_total = kon.execute("SELECT COUNT(*) FROM terkirim").fetchone()[0]
    return {
        "baris_tvl": baris_tvl,
        "pool_unik": pool_unik,
        "tertua": tertua,
        "terbaru": terbaru,
        "terkirim_baru": terkirim_baru,
        "terkirim_total": terkirim_total,
    }


def _set_config(kunci, nilai):
    attr, tipe, _ = config.FILTER_KUNCI[kunci]
    nilai_ketik = tipe(round(nilai)) if tipe is int else tipe(nilai)
    setattr(config, attr, nilai_ketik)
    return nilai_ketik


def muat_filter(kon):
    """Terapkan override filter yang tersimpan di DB ke modul config."""
    for kunci, nilai in kon.execute("SELECT kunci, nilai FROM pengaturan").fetchall():
        if kunci in config.FILTER_KUNCI:
            _set_config(kunci, nilai)


def simpan_filter(kon, kunci, nilai):
    """Simpan nilai filter ke DB dan langsung aktifkan di config."""
    nilai_ketik = _set_config(kunci, nilai)
    with kon:
        kon.execute("INSERT OR REPLACE INTO pengaturan VALUES (?, ?)", (kunci, float(nilai_ketik)))
    return nilai_ketik


def reset_filter(kon):
    """Hapus semua override filter LP di DB dan kembalikan ke default config.py."""
    kunci_lp = list(config.FILTER_KUNCI)
    tanda = ",".join("?" for _ in kunci_lp)
    with kon:
        kon.execute(f"DELETE FROM pengaturan WHERE kunci IN ({tanda})", kunci_lp)
    for kunci, nilai in config.FILTER_DEFAULT.items():
        _set_config(kunci, nilai)


def pengaturan_ambil(kon, kunci, default=1.0):
    baris = kon.execute("SELECT nilai FROM pengaturan WHERE kunci = ?", (kunci,)).fetchone()
    return float(baris[0]) if baris is not None else float(default)


def pengaturan_simpan(kon, kunci, nilai):
    with kon:
        kon.execute("INSERT OR REPLACE INTO pengaturan VALUES (?, ?)", (kunci, float(nilai)))


def wallet_tambah(kon, alamat, label=""):
    with kon:
        kon.execute(
            "INSERT INTO wallet (alamat, label, dibuat) VALUES (?, ?, ?)",
            (alamat, label, int(time.time())),
        )


def wallet_hapus(kon, alamat):
    with kon:
        kon.execute("DELETE FROM wallet_pos WHERE wallet = ?", (alamat,))
        hapus = kon.execute("DELETE FROM wallet WHERE alamat = ?", (alamat,)).rowcount
    return hapus > 0


def wallet_daftar(kon):
    return kon.execute(
        "SELECT alamat, label, dibuat FROM wallet ORDER BY dibuat ASC, alamat ASC"
    ).fetchall()


def pos_ambil(kon, wallet):
    return {
        row[0] for row in kon.execute("SELECT pool FROM wallet_pos WHERE wallet = ?", (wallet,)).fetchall()
    }


def pos_ganti(kon, wallet, set_pool):
    with kon:
        kon.execute("DELETE FROM wallet_pos WHERE wallet = ?", (wallet,))
        if set_pool:
            kon.executemany(
                "INSERT INTO wallet_pos (wallet, pool) VALUES (?, ?)",
                [(wallet, pool) for pool in set_pool],
            )


def _jepit_pantau(kode, nilai):
    _, _, bawaan, batas_min, batas_maks, _, _ = config.PANTAU_PARAM[kode]
    try:
        v = float(nilai)
    except (TypeError, ValueError):
        return float(bawaan)
    return max(float(batas_min), min(float(batas_maks), v))


def pantau_param_ambil(kon):
    """Ambil seluruh parameter PANTAU dalam 1 kueri; nilai luar rentang dijepit."""
    hasil = {kode: float(spec[2]) for kode, spec in config.PANTAU_PARAM.items()}
    rows = kon.execute("SELECT kunci, nilai FROM pengaturan WHERE kunci LIKE 'pantau.%'").fetchall()
    for kunci, nilai in rows:
        kode = kunci[7:]
        if kode in config.PANTAU_PARAM:
            hasil[kode] = _jepit_pantau(kode, nilai)
    return hasil


def pantau_param_set(kon, kode, nilai):
    v = _jepit_pantau(kode, nilai)
    pengaturan_simpan(kon, f"pantau.{kode}", v)
    return v


def pantau_param_reset(kon, kode=None):
    with kon:
        if kode is not None:
            kon.execute("DELETE FROM pengaturan WHERE kunci = ?", (f"pantau.{kode}",))
        else:
            kon.execute("DELETE FROM pengaturan WHERE kunci LIKE 'pantau.%'")


def simpan_snap_pantau(kon, pools, waktu=None):
    """Simpan snapshot holders (per mint) dan volume kumulatif (per pool) sekali per siklus."""
    sekarang = int(waktu if waktu is not None else time.time())
    holder_per_mint = {}
    vol_per_pool = []
    for p in pools:
        mint = p["mint"]
        if mint not in holder_per_mint and p.get("holders") is not None:
            holder_per_mint[mint] = int(p["holders"])
        if p.get("vol_kumulatif") is not None:
            vol_per_pool.append((p["alamat"], sekarang, float(p["vol_kumulatif"])))
    with kon:
        if holder_per_mint:
            kon.executemany(
                "INSERT OR IGNORE INTO snap_token (mint, waktu, holders, t10) VALUES (?, ?, ?, NULL)",
                [(mint, sekarang, h) for mint, h in holder_per_mint.items()],
            )
        if vol_per_pool:
            kon.executemany(
                "INSERT OR REPLACE INTO snap_vol (pool, waktu, vol) VALUES (?, ?, ?)",
                vol_per_pool,
            )


def isi_snap_t10(kon, mint, t10, waktu=None):
    """Isi nilai t10 pada snapshot token; jika waktu diberi, isi tepat di timestamp tersebut."""
    with kon:
        if waktu is not None:
            w = int(waktu)
            kon.execute(
                "INSERT OR IGNORE INTO snap_token (mint, waktu, holders, t10) VALUES (?, ?, NULL, ?)",
                (mint, w, float(t10)),
            )
            kon.execute("UPDATE snap_token SET t10 = ? WHERE mint = ? AND waktu = ?", (float(t10), mint, w))
            return
        baris = kon.execute(
            "SELECT waktu FROM snap_token WHERE mint = ? ORDER BY waktu DESC LIMIT 1", (mint,)
        ).fetchone()
        if baris:
            kon.execute("UPDATE snap_token SET t10 = ? WHERE mint = ? AND waktu = ?", (float(t10), mint, baris[0]))
        else:
            kon.execute(
                "INSERT OR REPLACE INTO snap_token (mint, waktu, holders, t10) VALUES (?, ?, NULL, ?)",
                (mint, int(time.time()), float(t10)),
            )


def riwayat_pantau(kon, pool, mint, sekarang=None):
    """Kembalikan snapshot volume dan token ~1.5-2 jam terakhir terurut waktu naik."""
    sekarang = int(sekarang if sekarang is not None else time.time())
    batas = sekarang - 2 * 3600
    vol = kon.execute(
        "SELECT waktu, vol FROM snap_vol WHERE pool = ? AND waktu >= ? ORDER BY waktu ASC",
        (pool, batas),
    ).fetchall()
    token = kon.execute(
        "SELECT waktu, holders, t10 FROM snap_token WHERE mint = ? AND waktu >= ? ORDER BY waktu ASC",
        (mint, batas),
    ).fetchall()
    return {"vol": vol, "token": token}


def pantau_siap(kon, sekarang=None):
    """Cek apakah riwayat snapshot sudah >= ~1 jam (50 menit) sejak snapshot tertua."""
    sekarang = int(sekarang if sekarang is not None else time.time())
    row = kon.execute("SELECT MIN(waktu) FROM snap_vol").fetchone()
    tertua = row[0] if row else None
    return tertua is not None and (sekarang - tertua) >= 50 * 60


def pantau_daftar(kon):
    return kon.execute(
        "SELECT pool, mint, simbol, masuk FROM pantau ORDER BY masuk DESC, pool ASC"
    ).fetchall()


def pantau_ambil(kon, pool):
    return kon.execute(
        "SELECT pool, mint, simbol, masuk FROM pantau WHERE pool = ?", (pool,)
    ).fetchone()


def pantau_pangkas(kon, maks):
    maks = max(1, int(maks))
    total = kon.execute("SELECT COUNT(*) FROM pantau").fetchone()[0]
    kelebihan = total - maks
    if kelebihan > 0:
        with kon:
            kon.execute(
                "DELETE FROM pantau WHERE pool IN (SELECT pool FROM pantau ORDER BY masuk ASC, pool ASC LIMIT ?)",
                (kelebihan,),
            )


def pantau_tambah(kon, pool, mint, simbol, maks=30, waktu=None):
    sekarang = int(waktu if waktu is not None else time.time())
    with kon:
        kon.execute(
            "INSERT OR REPLACE INTO pantau (pool, mint, simbol, masuk) VALUES (?, ?, ?, ?)",
            (pool, mint, simbol, sekarang),
        )
    pantau_pangkas(kon, maks)


def pantau_hapus(kon, pool):
    with kon:
        hapus = kon.execute("DELETE FROM pantau WHERE pool = ?", (pool,)).rowcount
    return hapus > 0
