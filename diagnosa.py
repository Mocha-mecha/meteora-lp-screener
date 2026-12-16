"""Pemeriksaan bot. Taruh di folder bot-lp, jalankan: python diagnosa.py
Hanya membaca. Satu-satunya efek: mengirim 1 pesan uji ke Telegram."""
import os
import time
from collections import Counter

import requests

import checks
import config
import db
import jupiter
import meteora
import rugcheck


def judul(teks):
    print(f"\n=== {teks} ===")


def cek_status(nama, url, **kw):
    try:
        r = requests.get(url, timeout=config.TIMEOUT, **kw)
        print(f"{nama}: HTTP {r.status_code}", "" if r.ok else r.text[:200])
        return r.ok
    except requests.RequestException as e:
        print(f"{nama}: GAGAL {type(e).__name__}")
        return False


judul("1. Telegram")
if not (config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID):
    print("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID kosong di .env")
else:
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": config.TELEGRAM_CHAT_ID, "text": "TES diagnosa (bukan sinyal)"},
            timeout=config.TIMEOUT,
        )
        print("HTTP", r.status_code, r.json().get("description", "terkirim"))
    except (requests.RequestException, ValueError) as e:
        print("GAGAL", type(e).__name__)  # detail disembunyikan agar token tidak tercetak

judul("2. API")
cek_status("Meteora", meteora.URL, params={"page_size": 1})
kunci = {"x-api-key": config.JUPITER_API_KEY} if config.JUPITER_API_KEY else {}
print("API key Jupiter:", "ada" if kunci else "KOSONG")
cek_status("Jupiter", jupiter.URL, params={"query": config.SOL_MINT}, headers=kunci)
cek_status("RugCheck", rugcheck.URL.format(config.SOL_MINT))

kon = db.buka() if os.path.exists(config.DB_FILE) else db.buka(":memory:")
db.muat_filter(kon)

judul("3. Filter pool")
semua = meteora.ambil_pool()
pools = [p for p in semua if p["mint_quote"] == config.SOL_MINT]
print(f"pool diambil: {len(semua)}, quote SOL: {len(pools)}")
if not pools:
    raise SystemExit("Berhenti: tidak ada pool. Lihat peringatan di atas.")

syarat = {
    "TVL": lambda p: config.TVL_MIN <= p["tvl"] <= config.TVL_MAX,
    "MCap": lambda p: config.MCAP_MIN <= 0 or p.get("mcap", 0) >= config.MCAP_MIN,
    "fee/TVL 30m": lambda p: p["fee_tvl_30m"] >= config.FEE_TVL_30M_MIN,
    "volume 24j": lambda p: p["volume_24h"] >= config.VOLUME_TVL_MIN * p["tvl"],
    "umur": lambda p: config.UMUR_JAM_MIN <= (time.time() - p["dibuat"]) / 3600 <= config.UMUR_JAM_MAX,
    "bin step": lambda p: config.BIN_STEP_MIN <= p["bin_step"] <= config.BIN_STEP_MAX,
}
sisa = pools
for nama, lolos in syarat.items():
    sisa = [p for p in sisa if lolos(p)]
    print(f"setelah {nama:12}: {len(sisa):5} pool  (sendirian: {sum(map(lolos, pools))})")

contoh = max(pools, key=lambda p: p["volume_24h"])
print(f"cek satuan -> {contoh['nama']}: TVL {contoh['tvl']:,.0f}, fee/TVL 30m "
      f"{contoh['fee_tvl_30m']}, umur {(time.time() - contoh['dibuat']) / 3600:.1f} jam, "
      f"bin step {contoh['bin_step']}. Cocokkan dengan web Meteora.")

judul("4. Kandidat (maksimal 20)")
hasil = Counter()
for p in sisa[:20]:
    token = jupiter.ambil_token(p["mint"])
    tahap = [
        ("TVL stabil", lambda: checks.cek_tvl_stabil(p, db.riwayat_tvl(kon, p["alamat"]))),
        ("harga", lambda: checks.cek_harga(token)),
        ("PvP", lambda: checks.cek_pvp(p, meteora.cari_simbol(p["simbol"]))),
        ("RugCheck", lambda: checks.cek_rug(rugcheck.ambil_laporan(p["mint"]), p)),
    ]
    for nama, cek in tahap:
        ok, alasan = cek()
        if not ok:
            hasil["gagal " + nama] += 1
            print(f"GAGAL  {p['nama']}: {alasan}")
            break
    else:
        hasil["SINYAL"] += 1
        sudah = db.sudah_dikirim(kon, p["alamat"])
        print(f"SINYAL {p['nama']} {p['alamat']}", "(sudah dikirim < 6 jam)" if sudah else "")
    time.sleep(1)

judul("Ringkasan")
print(f"kandidat: {len(sisa)}, diperiksa: {min(len(sisa), 20)}, hasil: {dict(hasil)}")
