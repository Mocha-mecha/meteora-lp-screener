import logging
from datetime import datetime

import config
from net import get_json

URL = "https://dlmm.datapi.meteora.ag/pools"


def _detik(nilai):
    """created_at bisa berupa detik, milidetik, atau teks ISO."""
    if isinstance(nilai, str):
        return datetime.fromisoformat(nilai.replace("Z", "+00:00")).timestamp()
    return nilai / 1000 if nilai > 1e11 else float(nilai)


def _ubah(mentah):
    """Respons API -> Pool. SOL selalu ditaruh sebagai quote."""
    x, y = mentah["token_x"], mentah["token_y"]
    if x["address"] == config.SOL_MINT:
        x, y = y, x
    kum = (mentah.get("cumulative_metrics") or {}).get("volume")
    holders = x.get("holders")
    return dict(
        alamat=mentah["address"],
        nama=mentah["name"],
        simbol=x["symbol"],
        mint=x["address"],
        mint_quote=y["address"],
        tvl=float(mentah["tvl"]),
        mcap=float(x.get("market_cap") or 0),
        fee_tvl_30m=float(mentah["fee_tvl_ratio"]["30m"]),
        volume_24h=float(mentah["volume"]["24h"]),
        bin_step=int(mentah["pool_config"]["bin_step"]),
        dibuat=_detik(mentah["created_at"]),
        holders=int(holders) if holders is not None else None,
        vol_kumulatif=float(kum) if kum is not None else None,
    )


def _halaman(params):
    data = get_json(URL, params=params)
    if not data or "data" not in data:
        return None
    pools = []
    for mentah in data["data"]:
        try:
            pools.append(_ubah(mentah))
        except (KeyError, TypeError, ValueError) as e:
            logging.warning("pool dilewati, field tidak sesuai: %r", e)
    return pools, data.get("pages", 1)


def ambil_pool():
    pools, halaman, total = [], 1, 1
    while halaman <= total:
        hasil = _halaman({
            "page": halaman,
            "page_size": 1000,
            "filter_by": f"tvl>={config.TVL_SNAPSHOT_MIN} && is_blacklisted=false",
        })
        if hasil is None:
            break
        pools += hasil[0]
        total = hasil[1]
        halaman += 1
    return pools


def cari_simbol(simbol):
    """None berarti pencarian gagal."""
    hasil = _halaman({"query": simbol, "page_size": 1000, "sort_by": "tvl:desc"})
    return None if hasil is None else hasil[0]
