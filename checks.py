"""Semua aturan filter. Tanpa internet dan tanpa database."""
import time
from datetime import datetime

import config


def cek_dasar(pool, sekarang=None):
    """Filter dasar pool: quote SOL, rentang TVL, umur pool, bin step, dan blacklist."""
    sekarang = time.time() if sekarang is None else sekarang
    umur = (sekarang - pool["dibuat"]) / 3600
    if pool.get("blacklisted"):
        return False, "blacklist"
    if pool["mint_quote"] != config.SOL_MINT:
        return False, "quote bukan SOL"
    if not config.TVL_MIN <= pool["tvl"] <= config.TVL_MAX:
        return False, f"TVL ${pool['tvl']:,.0f}"
    if not config.UMUR_JAM_MIN <= umur <= config.UMUR_JAM_MAX:
        return False, f"umur pool {umur:.1f} jam"
    if not config.BIN_STEP_MIN <= pool["bin_step"] <= config.BIN_STEP_MAX:
        return False, f"bin step {pool['bin_step']}"
    return True, "ok"


def cek_pool(pool):
    ok, alasan = cek_dasar(pool)
    if not ok:
        return False, alasan
    mcap = pool.get("mcap", 0)
    if config.MCAP_MIN > 0 and mcap < config.MCAP_MIN:
        return False, f"MCap ${mcap:,.0f}"
    if pool["fee_tvl_30m"] < config.FEE_TVL_30M_MIN:
        return False, f"fee/TVL 30m {pool['fee_tvl_30m']:.2f}%"
    if pool["volume_24h"] < config.VOLUME_TVL_MIN * pool["tvl"]:
        return False, f"volume {pool['volume_24h'] / pool['tvl']:.1f}x TVL"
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


def audit_rug(laporan, pool):
    """Periksa keamanan RugCheck; kembalikan (lolos, alasan_atau_ringkas, top10_atau_None)."""
    try:
        token = laporan["token"]
        supply = float(token["supply"])
        if token["mintAuthority"] or token["freezeAuthority"]:
            return False, "mint/freeze authority aktif", None

        bahaya = [r["name"] for r in laporan["risks"] or [] if r["level"] == "danger"]
        if bahaya:
            return False, "danger: " + ", ".join(bahaya), None

        skor = laporan["score_normalised"]
        if skor >= config.SKOR_RUG_MAKS:
            return False, f"skor RugCheck {skor}", None

        dikenal = laporan.get("knownAccounts") or {}

        def bukan_whale(h):
            tag = dikenal.get(h.get("owner")) or dikenal.get(h.get("address")) or {}
            return tag.get("type") in ("AMM", "LOCKER") or h.get("owner") == pool["alamat"]

        if not laporan["topHolders"]:
            return False, "data holder kosong", None
        holder = [h for h in laporan["topHolders"] if not bukan_whale(h)]
        top10 = sum(sorted((h["pct"] for h in holder), reverse=True)[:10])
        if top10 > config.TOP10_MAKS:
            return False, f"top 10 holder {top10:.1f}%", top10

        dev = (laporan["creatorBalance"] or 0) / supply * 100
        pencipta = laporan.get("creator")
        if pencipta:
            dev = max(dev, sum(h["pct"] for h in holder if h.get("owner") == pencipta))
        if dev > config.DEV_MAKS:
            return False, f"dev memegang {dev:.1f}%", top10

        jaringan = laporan["insiderNetworks"] or []
        insider = sum(j["tokenAmount"] for j in jaringan) / supply * 100
        if insider > config.INSIDER_MAKS:
            return False, f"insider {insider:.1f}%", top10
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
        return False, f"laporan RugCheck tidak lengkap: {e!r}", None
    return True, f"skor {skor}, top10 {top10:.1f}%, dev {dev:.1f}%, insider {insider:.1f}%", top10


def cek_rug(laporan, pool):
    ok, alasan, _ = audit_rug(laporan, pool)
    return ok, alasan


def _ambil_snap_jendela(titik, target, min_umur, maks_umur, sekarang):
    terbaik = None
    selisih_terbaik = None
    for row in titik:
        umur = sekarang - row[0]
        if not (min_umur <= umur <= maks_umur):
            continue
        jarak = abs(row[0] - target)
        if selisih_terbaik is None or jarak < selisih_terbaik:
            selisih_terbaik = jarak
            terbaik = row
    return terbaik


def vol_jendela(riwayat_vol, vol_sekarang, sekarang=None):
    """Hitung rasio volume 15m terhadap rata-rata per 15m dari 1 jam sebelumnya."""
    sekarang = time.time() if sekarang is None else sekarang
    if vol_sekarang is None or not riwayat_vol:
        return None, "riwayat volume belum cukup"

    s15 = _ambil_snap_jendela(riwayat_vol, sekarang - 15 * 60, 10 * 60, 25 * 60, sekarang)
    if not s15:
        return None, "riwayat volume 15m belum cukup"
    t15, v15 = s15

    s75 = _ambil_snap_jendela(riwayat_vol, t15 - 60 * 60, 45 * 60, 80 * 60, t15)
    if not s75:
        return None, "riwayat volume 1j belum cukup"
    t75, v75 = s75

    dv_15 = vol_sekarang - v15
    dv_1j = v15 - v75
    if dv_15 < 0 or dv_1j <= 0:
        return None, "data volume tidak valid"

    laju_15 = dv_15 / ((sekarang - t15) / (15 * 60))
    rata_15 = dv_1j / ((t15 - t75) / (15 * 60))
    if rata_15 <= 0:
        return None, "baseline volume 0"
    return laju_15 / rata_15, "ok"


def _param_pantau(param=None):
    bawaan = {kode: float(spec[2]) for kode, spec in config.PANTAU_PARAM.items()}
    if param:
        bawaan.update(param)
    return bawaan


def cek_pantau_holder(pool, snap_token, param=None, sekarang=None):
    """Cek kenaikan jumlah holder dibanding snapshot ~1 jam lalu."""
    sekarang = time.time() if sekarang is None else sekarang
    p = _param_pantau(param)
    if pool.get("holders") is None:
        return False, "data holder tidak ada", {}
    valid_holder = [row for row in (snap_token or []) if row[1] is not None and row[1] > 0]
    snap_1j = _ambil_snap_jendela(valid_holder, sekarang - 3600, 40 * 60, 90 * 60, sekarang)
    if not snap_1j:
        return False, "riwayat holder belum cukup", {}
    holder_naik = (pool["holders"] - snap_1j[1]) / snap_1j[1] * 100
    if holder_naik < p["hold"]:
        return False, f"holder {holder_naik:+.1f}%", {}
    return True, "ok", {"holder_naik": holder_naik}


def cek_pantau_volume(pool, snap_vol, param=None, sekarang=None):
    sekarang = time.time() if sekarang is None else sekarang
    p = _param_pantau(param)
    rasio, err = vol_jendela(snap_vol or [], pool.get("vol_kumulatif"), sekarang=sekarang)
    if rasio is None:
        return False, err, {}
    if rasio < p["volx"]:
        return False, f"volume 15m {rasio:.1f}x", {}
    return True, "ok", {"vol_x": rasio}


def cek_pantau_harga(jup_data, param=None):
    p = _param_pantau(param)
    harga_1j = _perubahan(jup_data, "stats1h")
    if harga_1j is None:
        return False, "data harga tidak ada", {}
    if not (p["hmin"] <= harga_1j <= p["hmaks"]):
        return False, f"harga 1j {harga_1j:+.1f}%", {}
    return True, "ok", {"harga_1j": harga_1j}


def cek_pantau_beli_jual(jup_data, param=None):
    p = _param_pantau(param)
    stats = (jup_data or {}).get("stats1h") or {}
    beli, jual = stats.get("buyVolume"), stats.get("sellVolume")
    if beli is None or jual is None:
        stats5 = (jup_data or {}).get("stats5m") or {}
        beli, jual = stats5.get("buyVolume"), stats5.get("sellVolume")
    if beli is None or jual is None:
        return False, "data beli/jual tidak ada", {}
    if jual <= 0 or beli <= 0 or beli < p["bj"] * jual:
        rasio = (beli / jual) if jual and jual > 0 else 0.0
        return False, f"beli/jual {rasio:.2f}x", {}
    return True, "ok", {"beli_jual": beli / jual}


def cek_pantau_rug(laporan, pool, snap_token, param=None, sekarang=None):
    sekarang = time.time() if sekarang is None else sekarang
    p = _param_pantau(param)
    ok, alasan, t10_baru = audit_rug(laporan, pool)
    if not ok or t10_baru is None:
        return False, alasan, None

    valid_t10 = [row for row in (snap_token or []) if len(row) >= 3 and row[2] is not None]
    snap_1j = _ambil_snap_jendela(valid_t10, sekarang - 3600, 40 * 60, 90 * 60, sekarang)
    if not snap_1j:
        return False, "riwayat T10 belum cukup", t10_baru
    t10_naik = t10_baru - snap_1j[2]
    if t10_naik > p["t10"]:
        return False, f"T10 naik {t10_naik:+.1f} poin", t10_baru
    return True, f"T10 {t10_naik:+.1f} poin", t10_baru


def cek_pantau(data, snap, param=None, sekarang=None):
    """Fungsi murni evaluasi sinyal PANTAU. Mengembalikan (lolos: bool, alasan_gagal_atau_ringkas: str)."""
    sekarang = time.time() if sekarang is None else sekarang
    pool = (data or {}).get("pool") or {}
    snap_vol = (snap or {}).get("vol") or []
    snap_token = (snap or {}).get("token") or []

    ok, alasan = cek_dasar(pool, sekarang=sekarang)
    if not ok:
        return False, alasan

    ok_v, alasan_v, info_v = cek_pantau_volume(pool, snap_vol, param=param, sekarang=sekarang)
    if not ok_v:
        return False, alasan_v

    ok_h, alasan_h, info_h = cek_pantau_holder(pool, snap_token, param=param, sekarang=sekarang)
    if not ok_h:
        return False, alasan_h

    jup = (data or {}).get("jupiter")
    ok_hg, alasan_hg, info_hg = cek_pantau_harga(jup, param=param)
    if not ok_hg:
        return False, alasan_hg

    ok_bj, alasan_bj, info_bj = cek_pantau_beli_jual(jup, param=param)
    if not ok_bj:
        return False, alasan_bj

    ok_r, alasan_r, _ = cek_pantau_rug((data or {}).get("rugcheck"), pool, snap_token, param=param, sekarang=sekarang)
    if not ok_r:
        return False, alasan_r

    return True, (
        f"harga {info_hg['harga_1j']:+.1f}% · vol {info_v['vol_x']:.1f}x · "
        f"beli/jual {info_bj['beli_jual']:.1f}x · holder {info_h['holder_naik']:+.1f}% · {alasan_r}"
    )
