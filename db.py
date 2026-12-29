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
    """)
    return kon


def simpan_tvl(kon, pools):
    sekarang = int(time.time())
    with kon:
        kon.executemany("INSERT INTO tvl VALUES (?, ?, ?)",
                        [(p["alamat"], sekarang, p["tvl"]) for p in pools])
        kon.execute("DELETE FROM tvl WHERE waktu < ?",
                    (sekarang - config.TVL_SIMPAN_JAM * 3600,))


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
    """Hapus semua override filter di DB dan kembalikan ke default config.py."""
    with kon:
        kon.execute("DELETE FROM pengaturan WHERE kunci != 'notif_wallet'")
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
