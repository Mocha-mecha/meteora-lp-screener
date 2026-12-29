import logging
import time

import requests

import config

_SESI = requests.Session()
_CACHE = {}


def _cache_kunci(url, params):
    if not params:
        return (url, ())
    return (url, tuple(sorted((str(k), str(v)) for k, v in params.items())))


def get_json_status(url, params=None, headers=None, percobaan=3, ttl=0):
    """Kembalikan (data_json, status_code). Cache memori hanya menyimpan respons HTTP 200 jika ttl > 0."""
    kunci = _cache_kunci(url, params) if ttl > 0 else None
    sekarang = time.monotonic()
    if kunci and kunci in _CACHE:
        kadaluarsa, data_lama = _CACHE[kunci]
        if sekarang < kadaluarsa:
            return data_lama, 200
        del _CACHE[kunci]

    status_akhir = 0
    for ke in range(percobaan):
        try:
            r = _SESI.get(url, params=params, headers=headers, timeout=config.TIMEOUT)
            status_akhir = r.status_code
            if r.status_code == 429:
                if ke + 1 < percobaan:
                    time.sleep(5 * (ke + 1))
                continue
            if 400 <= r.status_code < 500:
                logging.warning("request ditolak %s: HTTP %s", url, r.status_code)
                return None, r.status_code
            r.raise_for_status()
            data = r.json()
            if kunci:
                _CACHE[kunci] = (time.monotonic() + ttl, data)
            return data, r.status_code
        except (requests.RequestException, ValueError) as e:
            logging.warning("request gagal %s (percobaan %d/%d): %s", url, ke + 1, percobaan, e)
            if ke + 1 < percobaan:
                time.sleep(1)
    logging.warning("request gagal total: %s", url)
    return None, status_akhir


def get_json(url, params=None, headers=None, percobaan=3, ttl=0):
    """Kembalikan JSON, atau None jika gagal."""
    data, _ = get_json_status(url, params=params, headers=headers, percobaan=percobaan, ttl=ttl)
    return data


def cek_url(url, params=None, headers=None):
    """Uji koneksi endpoint; kembalikan (ok, keterangan, latensi_ms)."""
    mulai = time.monotonic()
    try:
        r = _SESI.get(url, params=params, headers=headers, timeout=config.TIMEOUT)
        ms = int((time.monotonic() - mulai) * 1000)
        return r.ok, f"HTTP {r.status_code}", ms
    except requests.RequestException as e:
        ms = int((time.monotonic() - mulai) * 1000)
        return False, type(e).__name__, ms
