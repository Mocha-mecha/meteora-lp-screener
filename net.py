import logging
import time

import requests

import config

_SESI = requests.Session()


def get_json(url, params=None, headers=None, percobaan=3):
    """Kembalikan JSON, atau None jika gagal."""
    for ke in range(percobaan):
        try:
            r = _SESI.get(url, params=params, headers=headers, timeout=config.TIMEOUT)
            if r.status_code == 429:
                time.sleep(5 * (ke + 1))
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            logging.warning("request gagal %s (percobaan %d/%d): %s", url, ke + 1, percobaan, e)
            if ke + 1 < percobaan:
                time.sleep(1)
    logging.warning("request gagal total: %s", url)
    return None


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
