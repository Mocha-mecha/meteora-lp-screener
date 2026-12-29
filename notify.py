import logging
import time

import requests

import config

_SESI = requests.Session()
_BATAS_TEKS = 4000


def _panggil(metode, payload=None, timeout=None):
    """Kirim permintaan ke Telegram Bot API tanpa membocorkan token di log."""
    try:
        r = _SESI.post(
            f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/{metode}",
            json=payload or {},
            timeout=timeout or config.TIMEOUT,
        )
        r.raise_for_status()
        return r.json()
    except requests.HTTPError as e:
        kode = e.response.status_code if e.response is not None else "?"
        if e.response is not None and kode == 400:
            try:
                if "message is not modified" in (e.response.json().get("description") or ""):
                    return {"ok": True, "not_modified": True}
            except ValueError:
                pass
        logging.warning("Telegram %s gagal: HTTP %s", metode, kode)
        return None
    except (requests.RequestException, ValueError) as e:
        logging.warning("Telegram %s gagal: %s", metode, type(e).__name__)
        return None


def kirim(teks, chat_id=None, reply_markup=None, parse_mode=None):
    tujuan = chat_id or config.TELEGRAM_CHAT_ID
    potongan = [teks[i:i + _BATAS_TEKS] for i in range(0, len(teks), _BATAS_TEKS)] or [""]
    for idx, bagian in enumerate(potongan):
        payload = {
            "chat_id": tujuan,
            "text": bagian,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup and idx == len(potongan) - 1:
            payload["reply_markup"] = reply_markup
        data = _panggil("sendMessage", payload)
        if not data or not data.get("ok"):
            return False
    return True


def ubah_pesan(chat_id, message_id, teks, reply_markup=None, parse_mode=None):
    """Perbarui pesan inline di tempat; jika melebihi batas karakter, kirim pesan baru."""
    if len(teks) > _BATAS_TEKS:
        return kirim(teks, chat_id=chat_id, reply_markup=reply_markup, parse_mode=parse_mode)
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": teks,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_markup:
        payload["reply_markup"] = reply_markup
    data = _panggil("editMessageText", payload)
    return bool(data and data.get("ok"))


def jawab_callback(callback_id, teks=None):
    """Tutup loading spinner pada tombol inline."""
    payload = {"callback_query_id": callback_id}
    if teks:
        payload["text"] = teks[:200]
    return bool(_panggil("answerCallbackQuery", payload))


def atur_menu_perintah(daftar):
    """Daftarkan daftar (perintah, deskripsi) agar muncul di menu '/' Telegram."""
    return bool(_panggil("setMyCommands", {
        "commands": [{"command": cmd, "description": desc} for cmd, desc in daftar],
    }))


def _pengguna_berwenang(obj, chat_id, channel_post=False):
    target_id = str(config.TELEGRAM_CHAT_ID).strip()
    if chat_id != target_id:
        return False
    if channel_post or not config.TELEGRAM_ALLOWED_IDS:
        return True
    from_id = str((obj.get("from") or {}).get("id", "")).strip()
    return from_id in config.TELEGRAM_ALLOWED_IDS


def ambil_interaksi(offset=None, timeout=15):
    """Ambil pesan teks & callback_query dari TELEGRAM_CHAT_ID yang berwenang."""
    payload = {"timeout": timeout, "allowed_updates": ["message", "channel_post", "callback_query"]}
    if offset is not None:
        payload["offset"] = offset
    data = _panggil("getUpdates", payload, timeout=timeout + config.TIMEOUT)
    if not data or not data.get("ok"):
        return [], offset, False

    hasil = []
    next_offset = offset
    batas_waktu = time.time() - 300
    for upd in data.get("result", []):
        next_offset = upd["update_id"] + 1
        cb = upd.get("callback_query")
        if cb:
            msg = cb.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
            if not _pengguna_berwenang(cb, chat_id):
                continue
            hasil.append({
                "jenis": "callback",
                "id": cb["id"],
                "chat_id": chat_id,
                "message_id": msg.get("message_id"),
                "data": cb.get("data") or "",
            })
            continue

        channel_post = "channel_post" in upd and "message" not in upd
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
        teks = (msg.get("text") or "").strip()
        if not teks:
            continue
        if not _pengguna_berwenang(msg, chat_id, channel_post=channel_post):
            continue
        if msg.get("date", 0) < batas_waktu:
            continue
        hasil.append({"jenis": "pesan", "teks": teks})
    return hasil, next_offset, True


def cek_koneksi():
    """Uji koneksi ke Telegram Bot API getMe."""
    mulai = time.monotonic()
    data = _panggil("getMe")
    ms = int((time.monotonic() - mulai) * 1000)
    if data and data.get("ok"):
        res = data.get("result") or {}
        username = res.get("username", "ok")
        return True, f"@{username}", ms
    return False, "gagal", ms
