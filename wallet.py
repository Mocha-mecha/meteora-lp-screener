"""Pemantau posisi dan winrate wallet Meteora DLMM (baca saja, tanpa class)."""
import config
import net

BASE_URL = "https://dlmm.datapi.meteora.ag"
TVL_CACHE_DETIK = 300
TVL_FALLBACK_MAKS = 10


def _angka(nilai, default=0.0):
    try:
        return float(nilai) if nilai is not None and nilai != "" else default
    except (TypeError, ValueError):
        return default


def _parse_posisi_terbuka(mentah):
    alamat = mentah["poolAddress"]
    token_x = mentah.get("tokenX") or "?"
    token_y = mentah.get("tokenY") or "?"
    return {
        "pool": alamat,
        "pasangan": f"{token_x}-{token_y}",
        "saldo": _angka(mentah.get("balances")),
        "fee": _angka(mentah.get("unclaimedFees")),
        "pnl": _angka(mentah.get("pnl")),
        "pnl_pct": _angka(mentah.get("pnlPctChange")),
        "fee_tvl_24h": _angka(mentah.get("feePerTvl24h")),
        "jumlah_posisi": int(mentah.get("openPositionCount") or 0),
        "keluar_rentang": bool(mentah.get("outOfRange") or mentah.get("positionsOutOfRange")),
        "link": f"https://app.meteora.ag/dlmm/{alamat}",
    }


def posisi_terbuka(alamat, ttl=None):
    """Kembalikan (list_posisi, terpotong), atau (None, False) jika API gagal."""
    if ttl is None:
        ttl = config.WALLET_CACHE_TERBUKA_DETIK
    hasil = []
    terpotong = False
    for halaman in range(1, config.WALLET_HALAMAN_MAKS + 1):
        data = net.get_json(
            f"{BASE_URL}/portfolio/open",
            params={"user": alamat, "page_size": 50, "page": halaman},
            ttl=ttl,
        )
        if not isinstance(data, dict) or "pools" not in data:
            return None, False
        for item in data["pools"] or []:
            if item.get("poolAddress"):
                hasil.append(_parse_posisi_terbuka(item))
        if not data.get("hasNext"):
            break
        if halaman == config.WALLET_HALAMAN_MAKS:
            terpotong = True
    return hasil, terpotong


def cek_wallet(alamat):
    """Validasi wallet ke API satu kali; kembalikan (ok, pesan, set_pool_awal)."""
    data, kode = net.get_json_status(
        f"{BASE_URL}/portfolio/open",
        params={"user": alamat, "page_size": 50, "page": 1},
        ttl=0,
    )
    if 400 <= kode < 500:
        return False, "Alamat wallet ditolak oleh API Meteora.", None
    if not isinstance(data, dict) or "pools" not in data:
        return False, "Gagal menghubungi API Meteora. Coba lagi nanti.", None
    pool_awal = {p["poolAddress"] for p in data["pools"] or [] if p.get("poolAddress")}
    if data.get("hasNext"):
        semua, _ = posisi_terbuka(alamat, ttl=0)
        if semua is not None:
            pool_awal = {p["pool"] for p in semua}
    return True, "ok", pool_awal


def posisi_tertutup(alamat, ttl=None):
    """Kembalikan list pool tertutup dalam WALLET_WINRATE_HARI, atau None jika gagal."""
    if ttl is None:
        ttl = config.WALLET_CACHE_TERTUTUP_DETIK
    hasil = []
    for halaman in range(1, config.WALLET_HALAMAN_MAKS + 1):
        data = net.get_json(
            f"{BASE_URL}/portfolio",
            params={
                "user": alamat,
                "days_back": config.WALLET_WINRATE_HARI,
                "page_size": 50,
                "page": halaman,
            },
            ttl=ttl,
        )
        if not isinstance(data, dict) or "pools" not in data:
            return None
        for item in data["pools"] or []:
            hasil.append({
                "pool": item.get("poolAddress", ""),
                "pnl_usd": _angka(item.get("pnlUsd")),
            })
        if not data.get("hasNext"):
            break
    return hasil


def hitung_winrate(tertutup):
    """Hitung winrate per pool tertutup. Nol atau di bawah batas sampel aman dari ZeroDivisionError."""
    if tertutup is None:
        return {"teks": "data tidak tersedia", "pnl_total": None, "menang": 0, "total": 0}
    total = len(tertutup)
    menang = sum(1 for p in tertutup if p["pnl_usd"] > 0)
    pnl_total = sum(p["pnl_usd"] for p in tertutup)
    if total < config.WALLET_WINRATE_MIN_SAMPEL:
        teks = f"n/a ({total} pool)"
    else:
        persen = round(menang / total * 100)
        teks = f"{persen}% ({menang}/{total} pool, {config.WALLET_WINRATE_HARI}h)"
    return {"teks": teks, "pnl_total": pnl_total, "menang": menang, "total": total}


def tvl_pool(pool_addr, indeks_tvl, anggaran):
    """Cari TVL pool di memori dulu, fallback ke endpoint pool Meteora sesuai anggaran."""
    if pool_addr in indeks_tvl:
        return indeks_tvl[pool_addr]
    if anggaran["sisa"] <= 0:
        return None
    anggaran["sisa"] -= 1
    data = net.get_json(f"{BASE_URL}/pools/{pool_addr}", ttl=TVL_CACHE_DETIK)
    if isinstance(data, dict) and data.get("tvl") is not None:
        return _angka(data["tvl"], None)
    return None


def ringkas(alamat, pools=None, ttl_terbuka=None):
    """Ringkasan posisi terbuka dan winrate wallet; kembalikan None jika API terbuka gagal."""
    terbuka, terpotong = posisi_terbuka(alamat, ttl=ttl_terbuka)
    if terbuka is None:
        return None
    terbuka.sort(key=lambda p: p["saldo"], reverse=True)
    indeks_tvl = {p["alamat"]: p["tvl"] for p in (pools or [])}
    anggaran = {"sisa": TVL_FALLBACK_MAKS}
    for p in terbuka:
        p["tvl"] = tvl_pool(p["pool"], indeks_tvl, anggaran)
    winrate = hitung_winrate(posisi_tertutup(alamat))
    return {
        "alamat": alamat,
        "posisi": terbuka,
        "terpotong": terpotong,
        "winrate": winrate,
    }
