import os

from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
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
KIRIM_ULANG_JAM = 6
TIMEOUT = 10
DB_FILE = "bot.db"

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


// LP Position Monitor — opsional, read-only.
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS", "").strip()
LPMON_INTERVAL = 300
LPMON_MAX_POOLS = 20
LPMON_DROP_WARN = 30.0
LPMON_DROP_CRITICAL = 50.0
LPMON_TVL_DROP_WARN = 30.0
LPMON_SOL_RESERVE_DROP_WARN = 35.0
LPMON_ACTIVITY_RATIO_WARN = 0.25
LPMON_ALERT_COOLDOWN = 1800
LPMON_RUGCHECK_CACHE = 1800
LPMON_DEV_BALANCE_DROP_WARN = 2.0
LPMON_INSIDER_RISE_WARN = 5.0
