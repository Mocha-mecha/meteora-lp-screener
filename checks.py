"""Semua aturan filter. Tanpa internet dan tanpa database."""
import time
from datetime import datetime

import config


def cek_pool(pool):
    umur = (time.time() - pool["dibuat"]) / 3600
    if pool["mint_quote"] != config.SOL_MINT:
        return False, "quote bukan SOL"
    if not config.TVL_MIN <= pool["tvl"] <= config.TVL_MAX:
        return False, f"TVL ${pool['tvl']:,.0f}"
    mcap = pool.get("mcap", 0)
    if config.MCAP_MIN > 0 and mcap < config.MCAP_MIN:
        return False, f"MCap ${mcap:,.0f}"
    if pool["fee_tvl_30m"] < config.FEE_TVL_30M_MIN:
        return False, f"fee/TVL 30m {pool['fee_tvl_30m']:.2f}%"
    if pool["volume_24h"] < config.VOLUME_TVL_MIN * pool["tvl"]:
        return False, f"volume {pool['volume_24h'] / pool['tvl']:.1f}x TVL"
    if not config.UMUR_JAM_MIN <= umur <= config.UMUR_JAM_MAX:
        return False, f"umur pool {umur:.1f} jam"
    if not config.BIN_STEP_MIN <= pool["bin_step"] <= config.BIN_STEP_MAX:
        return False, f"bin step {pool['bin_step']}"
    return True, "ok"


def cek_tvl_stabil(pool, riwayat):
    """riwayat: list (waktu, tvl) dalam jendela 6 jam."""
    puncak = max([tvl for _, tvl in riwayat] + [pool["tvl"]])
    turun = (puncak - pool["tvl"]) / puncak * 100
    if turun > config.TVL_TURUN_MAKS:
        return False, f"TVL turun {turun:.1f}%"
    tertua = min((waktu for waktu, _ in riwayat), default=time.time())
    lengkap = time.time() - tertua >= config.TVL_JENDELA_JAM * 3600 - 600
    catatan = "" if lengkap else " (riwayat TVL belum lengkap)"
    return True, f"TVL turun {turun:.1f}%{catatan}"


def _perubahan(data, kunci):
    return ((data or {}).get(kunci) or {}).get("priceChange")


def cek_harga(data):
    jam1, jam24 = _perubahan(data, "stats1h"), _perubahan(data, "stats24h")
    if jam1 is None or jam24 is None:
        return False, "data harga tidak ada"
    if jam1 > config.HARGA_1J_MAKS:
        return False, f"harga 1j {jam1:+.1f}%"
    if jam24 > config.HARGA_24J_MAKS:
        return False, f"harga 24j {jam24:+.1f}%"
    return True, f"harga 1j {jam1:+.1f}%, 24j {jam24:+.1f}%"


def hitung_bintang(data):
    jumlah = int(_perubahan(data, "stats1h") <= config.BINTANG_HARGA_1J)
    jumlah += int(_perubahan(data, "stats24h") >= config.BINTANG_HARGA_24J)
    dibuat = data.get("createdAt") or (data.get("firstPool") or {}).get("createdAt")
    if dibuat:
        waktu = datetime.fromisoformat(dibuat.replace("Z", "+00:00")).timestamp()
        jumlah += int((time.time() - waktu) / 3600 <= config.BINTANG_UMUR_TOKEN_JAM)
    return jumlah


def cek_pvp(pool, kembaran):
    """Lolos jika token ini punya TVL terbesar di antara simbol yang sama."""
    if kembaran is None:
        return False, "cek PvP gagal"
    sama = [p for p in kembaran
            if p["simbol"].upper() == pool["simbol"].upper()
            and p["mint_quote"] == config.SOL_MINT]
    milik = max([p["tvl"] for p in sama if p["mint"] == pool["mint"]] + [pool["tvl"]])
    if any(p["mint"] != pool["mint"] and p["tvl"] > milik for p in sama):
        return False, "PvP: ada token bersimbol sama yang lebih besar"
    return True, "ok"


def cek_rug(laporan, pool):
    try:
        token = laporan["token"]
        supply = float(token["supply"])
        if token["mintAuthority"] or token["freezeAuthority"]:
            return False, "mint/freeze authority aktif"

        bahaya = [r["name"] for r in laporan["risks"] or [] if r["level"] == "danger"]
        if bahaya:
            return False, "danger: " + ", ".join(bahaya)

        skor = laporan["score_normalised"]
        if skor >= config.SKOR_RUG_MAKS:
            return False, f"skor RugCheck {skor}"

        dikenal = laporan.get("knownAccounts") or {}

        def bukan_whale(h):
            tag = dikenal.get(h.get("owner")) or dikenal.get(h.get("address")) or {}
            return tag.get("type") in ("AMM", "LOCKER") or h.get("owner") == pool["alamat"]

        if not laporan["topHolders"]:
            return False, "data holder kosong"
        holder = [h for h in laporan["topHolders"] if not bukan_whale(h)]
        top10 = sum(sorted((h["pct"] for h in holder), reverse=True)[:10])
        if top10 > config.TOP10_MAKS:
            return False, f"top 10 holder {top10:.1f}%"

        dev = (laporan["creatorBalance"] or 0) / supply * 100
        pencipta = laporan.get("creator")
        if pencipta:
            dev = max(dev, sum(h["pct"] for h in holder if h.get("owner") == pencipta))
        if dev > config.DEV_MAKS:
            return False, f"dev memegang {dev:.1f}%"

        jaringan = laporan["insiderNetworks"] or []
        insider = sum(j["tokenAmount"] for j in jaringan) / supply * 100
        if insider > config.INSIDER_MAKS:
            return False, f"insider {insider:.1f}%"
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
        return False, f"laporan RugCheck tidak lengkap: {e!r}"
    return True, f"skor {skor}, top10 {top10:.1f}%, dev {dev:.1f}%, insider {insider:.1f}%"
