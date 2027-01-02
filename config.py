import os

from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_ALLOWED_IDS = {
    x.strip() for x in os.getenv("TELEGRAM_ALLOWED_IDS", "").split(",") if x.strip()
}
JUPITER_API_KEY = os.getenv("JUPITER_API_KEY", "")

SOL_MINT = "So11111111111111111111111111111111111111112"

TVL_MIN, TVL_MAX = 10_000, 40_000
MCAP_MIN = 300_000
FEE_TVL_30M_MIN = 1.0          # persen
VOLUME_TVL_MIN = 2.5
UMUR_JAM_MIN, UMUR_JAM_MAX = 0.5, 400
BIN_STEP_MIN, BIN_STEP_MAX = 80, 400

TVL_SNAPSHOT_MIN = 5_000
TVL_JENDELA_JAM = 6
TVL_TURUN_MAKS = 45
TVL_SIMPAN_JAM = 24

HARGA_1J_MAKS = 13.5
HARGA_24J_MAKS = 200
SKOR_RUG_MAKS = 50             # harus di bawah ini
TOP10_MAKS = 30
DEV_MAKS = 10
INSIDER_MAKS = 25

BINTANG_HARGA_1J = 5
BINTANG_UMUR_TOKEN_JAM = 72
BINTANG_HARGA_24J = 30

INTERVAL_DETIK = 120
SIKLUS_BATAS_DETIK = 90
KIRIM_ULANG_JAM = 6
TIMEOUT = 10
DB_FILE = "bot.db"

WALLET_MAKS = 20
WALLET_INTERVAL_DETIK = 300       # polling posisi baru
WALLET_WINRATE_HARI = 90
WALLET_WINRATE_MIN_SAMPEL = 5     # di bawah ini tampil "n/a"
WALLET_CACHE_TERTUTUP_DETIK = 3600
WALLET_CACHE_TERBUKA_DETIK = 120
WALLET_HALAMAN_MAKS = 5

PANTAU_JUPITER_MAKS = 20
PANTAU_RUG_MAKS = 10

# kode: (nama, label, bawaan, min, maks, langkah, satuan)
PANTAU_PARAM = {
    "hmin": ("harga_min",     "Harga 1j minimum", -10.0, -30.0,  0.0, 1.0, "%"),
    "hmaks":("harga_maks",    "Harga 1j maksimum",  5.0,   1.0, 20.0, 1.0, "%"),
    "volx": ("vol_x",         "Lonjakan volume",    3.0,   1.5, 10.0, 0.5, "x"),
    "bj":   ("beli_jual",     "Rasio beli/jual",    1.2,   1.0,  3.0, 0.1, "x"),
    "hold": ("holder_naik",   "Kenaikan holder",    3.0,   0.5, 20.0, 0.5, "%"),
    "t10":  ("t10_naik_maks", "Kenaikan T10 maks",  1.0,   0.0,  5.0, 0.5, "poin"),
    "ttl":  ("ttl_jam",       "Masa watchlist",    24.0,   6.0, 72.0, 6.0, "jam"),
    "maks": ("maks",          "Maks watchlist",    30.0,   5.0, 50.0, 5.0, "token"),
}

# preset hanya mengubah 6 parameter pertama; ttl dan maks tidak ikut
PANTAU_PRESET = {
    "longgar":  {"hmin": -15, "hmaks": 8, "volx": 2.0, "bj": 1.1, "hold": 2.0, "t10": 2.0},
    "seimbang": {"hmin": -10, "hmaks": 5, "volx": 3.0, "bj": 1.2, "hold": 3.0, "t10": 1.0},
    "ketat":    {"hmin": -5,  "hmaks": 3, "volx": 4.0, "bj": 1.5, "hold": 5.0, "t10": 0.5},
}

# (nama_atribut_config, tipe, keterangan)
FILTER_KUNCI = {
    "tvl_min": ("TVL_MIN", float, "TVL min ($)"),
    "tvl_max": ("TVL_MAX", float, "TVL maks ($)"),
    "mcap_min": ("MCAP_MIN", float, "Market Cap min ($)"),
    "fee": ("FEE_TVL_30M_MIN", float, "Fee/TVL 30m min (%)"),
    "vol": ("VOLUME_TVL_MIN", float, "Volume 24j min (x TVL)"),
    "umur_min": ("UMUR_JAM_MIN", float, "Umur pool min (jam)"),
    "umur_max": ("UMUR_JAM_MAX", float, "Umur pool maks (jam)"),
    "bin_min": ("BIN_STEP_MIN", int, "Bin step min"),
    "bin_max": ("BIN_STEP_MAX", int, "Bin step maks"),
    "tvl_turun": ("TVL_TURUN_MAKS", float, "Penurunan TVL maks (%)"),
    "harga_1j": ("HARGA_1J_MAKS", float, "Kenaikan harga 1j maks (%)"),
    "harga_24j": ("HARGA_24J_MAKS", float, "Kenaikan harga 24j maks (%)"),
    "skor_rug": ("SKOR_RUG_MAKS", float, "Skor RugCheck maks (<)"),
    "top10": ("TOP10_MAKS", float, "Top 10 holder maks (%)"),
    "dev": ("DEV_MAKS", float, "Dev holder maks (%)"),
    "insider": ("INSIDER_MAKS", float, "Insider maks (%)"),
}

FILTER_ALIAS = {
    "mcap": "mcap_min",
    "fee30": "fee",
    "volume": "vol",
    "rug": "skor_rug",
}

FILTER_DEFAULT = {k: globals()[attr] for k, (attr, _, _) in FILTER_KUNCI.items()}
