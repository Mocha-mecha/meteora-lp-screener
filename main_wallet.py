"""Fitur Main Wallet terpisah dari Wallet Tracking dan screening lama."""
import logging
import re
import sqlite3
import time

import config
import net
import rugcheck

API = "https://dlmm.datapi.meteora.ag"
SOL_MINT = config.SOL_MINT
WALLET_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def init_db(kon):
    """Tabel khusus Main Wallet; tidak mengubah tabel fitur lama."""
    kon.executescript("""
        CREATE TABLE IF NOT EXISTS mw_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mw_price_state (
            wallet TEXT NOT NULL, pool TEXT NOT NULL, mint TEXT NOT NULL,
            baseline REAL NOT NULL, current REAL NOT NULL,
            alert_level INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY(wallet, pool)
        );
        CREATE TABLE IF NOT EXISTS mw_rug_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, wallet TEXT, pool TEXT,
            mint TEXT NOT NULL, trigger TEXT NOT NULL, drawdown REAL,
            result TEXT NOT NULL, checked_at INTEGER NOT NULL
        );
    """)
    kon.commit()


def _setting(kon, key, default=None):
    try:
        row = kon.execute("SELECT value FROM mw_settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default
    except sqlite3.OperationalError:
        return default


def _save_setting(kon, key, value):
    with kon:
        kon.execute("INSERT OR REPLACE INTO mw_settings(key,value) VALUES(?,?)",
                    (key, str(value)))


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _open_portfolio(wallet):
    result, pools = None, []
    for page in range(1, config.WALLET_HALAMAN_MAKS + 1):
        data = net.get_json(
            f"{API}/portfolio/open",
            params={"user": wallet, "page": page, "page_size": 50},
            ttl=0,
        )
        if not isinstance(data, dict) or not isinstance(data.get("pools"), list):
            return None
        result = data
        pools.extend(data["pools"])
        if not data.get("hasNext"):
            break
        if page == config.WALLET_HALAMAN_MAKS:
            logging.warning("Main Wallet: daftar posisi melebihi batas halaman; monitoring dilewati.")
            return None
    if result is None:
        return None
    result["pools"] = pools
    return result


def _sol_price(pool):
    """Harga meme coin dalam SOL; current_price adalah token Y per token X."""
    price = _num(pool.get("current_price"))
    token_x, token_y = pool.get("token_x") or {}, pool.get("token_y") or {}
    if not price or price <= 0:
        return None
    x_is_sol = token_x.get("address") == SOL_MINT
    y_is_sol = token_y.get("address") == SOL_MINT
    if x_is_sol == y_is_sol:
        return None
    return (1.0 / price) if x_is_sol else price


def _rug_summary(report, pool_address=None):
    if not isinstance(report, dict) or not isinstance(report.get("token"), dict):
        return None, "Data RugCheck tidak tersedia atau formatnya tidak valid."
    token = report["token"]
    risks = report.get("risks")
    holders = report.get("topHolders")
    supply = _num(token.get("supply"))
    if not isinstance(risks, list):
        return None, "Data risiko RugCheck tidak lengkap."

    danger = [r.get("name", "unknown") for r in risks
              if isinstance(r, dict) and str(r.get("level", "")).lower() == "danger"]
    warn = [r.get("name", "unknown") for r in risks
            if isinstance(r, dict) and str(r.get("level", "")).lower() in ("warn", "warning")]
    score = _num(report.get("score_normalised"))
    mint_auth = token.get("mintAuthority")
    freeze_auth = token.get("freezeAuthority")
    mint_label = "tidak diketahui" if "mintAuthority" not in token else ("AKTIF" if mint_auth else "nonaktif/tidak ada")
    freeze_label = "tidak diketahui" if "freezeAuthority" not in token else ("AKTIF" if freeze_auth else "nonaktif/tidak ada")
    lines = [
        f"Skor RugCheck: {score if score is not None else 'tidak tersedia'}",
        f"Mint authority: {mint_label}",
        f"Freeze authority: {freeze_label}",
        f"Risiko danger: {', '.join(danger) if danger else 'tidak ditemukan pada data'}",
        f"Risiko warning: {', '.join(warn) if warn else 'tidak ditemukan pada data'}",
    ]

    metrics_complete = (isinstance(holders, list) and bool(holders) and supply is not None and supply > 0
                        and isinstance(report.get("insiderNetworks"), list)
                        and report.get("creatorBalance") is not None
                        and "mintAuthority" in token and "freezeAuthority" in token)
    if metrics_complete:
        known = report.get("knownAccounts") or {}
        def is_protocol_account(holder):
            owner = holder.get("owner") or holder.get("address")
            tag = known.get(owner) or {}
            return (isinstance(tag, dict) and tag.get("type") in ("AMM", "LOCKER")) or owner == pool_address

        ordinary = [h for h in holders if isinstance(h, dict) and not is_protocol_account(h)]
        top10 = sum(sorted((_num(h.get("pct")) or 0 for h in ordinary), reverse=True)[:10])
        creator = report.get("creator")
        dev = (_num(report.get("creatorBalance")) or 0) / supply * 100
        if creator:
            dev = max(dev, sum((_num(h.get("pct")) or 0) for h in ordinary
                               if h.get("owner") == creator))
        networks = report.get("insiderNetworks") or []
        insider = sum((_num(n.get("tokenAmount")) or 0 for n in networks
                       if isinstance(n, dict))) / supply * 100
        lines.extend([
            f"Top 10 holder: {top10:.2f}% (ambang 30%)",
            f"Creator/dev: {dev:.2f}% (ambang 10%)",
            f"Insider network: {insider:.2f}% (ambang 25%)",
        ])
    else:
        lines.append("Distribusi holder/dev/insider: data tidak lengkap.")

    high_risk = bool(danger or mint_auth or freeze_auth or
                     (score is not None and score >= 50))
    concentration = metrics_complete and (top10 > 30 or dev > 10 or insider > 25)
    if high_risk or concentration:
        lines.append("Kesimpulan: ditemukan indikator risiko tinggi/perlu perhatian.")
    elif score is None or not metrics_complete:
        lines.append("Kesimpulan: data tidak lengkap; token tidak boleh dianggap aman.")
    elif warn:
        lines.append("Kesimpulan: ada indikator peringatan; perlu pemeriksaan manual.")
    else:
        lines.append("Kesimpulan: tidak ada indikator di atas pada laporan ini; bukan jaminan aman.")
    return "\n".join(lines), None

def _rug_check(kon, mint, wallet=None, pool=None, trigger="manual", drawdown=None):
    report = rugcheck.ambil_laporan(mint)
    summary, error = _rug_summary(report, pool)
    result = summary if summary else f"GAGAL: {error}"
    with kon:
        kon.execute(
            """INSERT INTO mw_rug_history(wallet,pool,mint,trigger,drawdown,result,checked_at)
               VALUES(?,?,?,?,?,?,?)""",
            (wallet, pool, mint, trigger, drawdown, result, int(time.time())),
        )
    return result


def _fmt_money(value):
    n = _num(value)
    return f"${n:,.2f}" if n is not None else "N/A"


def _fmt_sol(value):
    n = _num(value)
    return f"{n:,.4f} SOL" if n is not None else "N/A"


def _portfolio_text(data):
    total = data.get("total") or {}
    return "\n".join([
        "MAIN WALLET — Overview",
        f"Total posisi terbuka: {data.get('totalPositions', 0)}",
        f"Pool aktif: {data.get('totalCount', 0)}",
        f"Balance aktif: {_fmt_money(total.get('balances'))} | {_fmt_sol(total.get('balancesSol'))}",
        f"PnL: {_fmt_money(total.get('pnl'))} | {_fmt_sol(total.get('pnlSol'))}",
        f"Unclaimed fees: {_fmt_money(total.get('unclaimedFees'))} | {_fmt_sol(total.get('unclaimedFeesSol'))}",
        f"Harga SOL referensi: {_fmt_money(data.get('solPrice'))}",
        "",
        "Catatan: PnL mengikuti data agregat Meteora, bukan perhitungan buatan bot.",
    ])


def _force_reply(placeholder):
    return {"force_reply": True, "selective": True, "input_field_placeholder": placeholder}


def batal_input(kon):
    """Bersihkan state input Main Wallet saat pengguna berpindah ke perintah lain."""
    if _setting(kon, "pending"):
        _save_setting(kon, "pending", "")


def _menu(kon):
    wallet = _setting(kon, "wallet")
    warning = _setting(kon, "warning_pct", "30")
    critical = _setting(kon, "critical_pct", "50")
    address = wallet if wallet else "Belum diatur"
    return (
        "MAIN WALLET\n"
        f"Wallet: {address}\n"
        f"Price warning: -{warning}% | Critical: -{critical}%\n\n"
        "Pilih fitur:",
        {"inline_keyboard": [
            [{"text": "Overview / PnL", "callback_data": "mw:overview"},
             {"text": "Pool Aktif", "callback_data": "mw:pools"}],
            [{"text": "Rug Check Mint", "callback_data": "mw:rug"},
             {"text": "Atur Wallet", "callback_data": "mw:wallet"}],
            [{"text": "Atur Price Warning", "callback_data": "mw:threshold"},
             {"text": "Riwayat Rug Check", "callback_data": "mw:history"}],
            [{"text": "Refresh", "callback_data": "mw:menu"}],
            [{"text": "◀️ Kembali", "callback_data": "m:home"},
             {"text": "🏠 Menu", "callback_data": "m:home"}],
        ]},
    )


def handle_command(kon, args):
    if args:
        return "Gunakan /main-wallet tanpa argumen untuk membuka menu.", None
    return _menu(kon)


def handle_callback(kon, event):
    data = event.get("data", "")
    if data == "mw:menu":
        text, markup = _menu(kon)
        return text, markup, True
    if data == "mw:wallet":
        _save_setting(kon, "pending", "wallet")
        return (
            "Kirim alamat public wallet Solana yang akan dipakai khusus Main Wallet. "
            "Jangan kirim private key atau seed phrase.",
            _force_reply("Alamat public wallet Solana"),
            False,
        )
    if data == "mw:rug":
        _save_setting(kon, "pending", "mint")
        return (
            "Kirim token mint address untuk menjalankan Rug Check manual.",
            _force_reply("Alamat mint token"),
            False,
        )
    if data == "mw:threshold":
        _save_setting(kon, "pending", "threshold")
        return (
            "Kirim dua angka dipisahkan spasi: batas WARNING lalu CRITICAL.\n"
            "Contoh: 30 50 (rentang 5–90, critical harus lebih besar).",
            _force_reply("30 50"),
            False,
        )
    if data == "mw:history":
        rows = kon.execute(
            "SELECT mint,trigger,drawdown,result,checked_at FROM mw_rug_history "
            "ORDER BY checked_at DESC LIMIT 5"
        ).fetchall()
        if not rows:
            text = "Belum ada riwayat Rug Check."
        else:
            text = "RIWAYAT RUG CHECK\n" + "\n\n".join(
                f"{r[0]}\nPemicu: {r[1]} | Drop: {r[2] if r[2] is not None else 'N/A'}%\n"
                f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r[4]))}\n{r[3]}"
                for r in rows
            )
        return text, _menu(kon)[1], True
    if data in ("mw:overview", "mw:pools"):
        wallet = _setting(kon, "wallet")
        if not wallet:
            return "Atur alamat Main Wallet terlebih dahulu.", _menu(kon)[1], True
        portfolio = _open_portfolio(wallet)
        if portfolio is None:
            return "Tidak dapat mengambil data portofolio Meteora. Coba lagi nanti.", _menu(kon)[1], True
        if data == "mw:overview":
            return _portfolio_text(portfolio), _menu(kon)[1], True
        rows = portfolio.get("pools", [])
        if not rows:
            text = "Tidak ada posisi DLMM terbuka pada wallet ini."
        else:
            lines = ["POOL AKTIF — Main Wallet"]
            for p in rows[:15]:
                lines.append(
                    f"• {p.get('tokenX','?')}/{p.get('tokenY','?')} | "
                    f"PnL {_fmt_money(p.get('pnl'))} / {_fmt_sol(p.get('pnlSol'))} | "
                    f"{'OUT OF RANGE' if p.get('outOfRange') else 'IN RANGE'}\n"
                    f"  Pool: {p.get('poolAddress','N/A')}"
                )
            text = "\n\n".join(lines)
        return text, _menu(kon)[1], True
    return "Aksi Main Wallet tidak dikenal.", _menu(kon)[1], True


def handle_input(kon, teks):
    bersih = teks.strip()
    if bersih.startswith("/") and bersih.lower() not in ("/batal", "batal"):
        _save_setting(kon, "pending", "")
        return None
    pending = _setting(kon, "pending")
    if not pending:
        return None
    _save_setting(kon, "pending", "")
    if bersih.lower() in ("/batal", "batal"):
        return "Pengaturan Main Wallet dibatalkan.", _menu(kon)[1]
    if pending == "wallet":
        wallet = bersih
        if not WALLET_RE.fullmatch(wallet):
            _save_setting(kon, "pending", "wallet")
            return (
                "Alamat wallet tidak valid. Kirim alamat public Solana (Base58), atau /batal.",
                _force_reply("Alamat public wallet Solana"),
            )
        _save_setting(kon, "wallet", wallet)
        return f"Main Wallet berhasil disimpan: {wallet}\nWallet Tracking lama tidak berubah.", _menu(kon)[1]
    if pending == "mint":
        mint = bersih
        if not WALLET_RE.fullmatch(mint):
            _save_setting(kon, "pending", "mint")
            return (
                "Mint address tidak valid. Kirim alamat mint Solana, atau /batal.",
                _force_reply("Alamat mint token"),
            )
        result = _rug_check(kon, mint, trigger="manual")
        return f"RUG CHECK — {mint}\n{result}", _menu(kon)[1]
    if pending == "threshold":
        parts = bersih.replace(",", " ").split()
        try:
            warning, critical = (float(v) for v in parts)
        except (ValueError, TypeError):
            _save_setting(kon, "pending", "threshold")
            return "Format tidak valid. Contoh: 30 50", _force_reply("30 50")
        if len(parts) != 2 or not (5 <= warning < critical <= 90):
            _save_setting(kon, "pending", "threshold")
            return (
                "Batas tidak valid. Gunakan WARNING 5–89 dan CRITICAL lebih besar, maksimal 90.",
                _force_reply("30 50"),
            )
        _save_setting(kon, "warning_pct", warning)
        _save_setting(kon, "critical_pct", critical)
        return f"Price warning disimpan: -{warning:g}% / -{critical:g}%.", _menu(kon)[1]
    return "Input tidak dikenali.", _menu(kon)[1]


def _alert_level(drawdown, warning, critical):
    return 2 if drawdown >= critical else 1 if drawdown >= warning else 0


def monitor(kon, selang_fn=None):
    """Dipanggil satu kali per siklus bot. API fail-closed: tidak mengubah status jika data gagal."""
    wallet = _setting(kon, "wallet")
    if not wallet:
        return
    now = int(time.time())
    last = int(_setting(kon, "last_monitor", "0") or 0)
    if now - last < config.INTERVAL_DETIK:
        return
    _save_setting(kon, "last_monitor", now)
    portfolio = _open_portfolio(wallet)
    if portfolio is None:
        logging.warning("Main Wallet: gagal mengambil open portfolio; monitoring dilewati.")
        return
    warning = float(_setting(kon, "warning_pct", "30"))
    critical = float(_setting(kon, "critical_pct", "50"))
    for position in portfolio.get("pools", []):
        if selang_fn:
            selang_fn()
        pool_address = position.get("poolAddress")
        mint_x, mint_y = position.get("tokenXMint"), position.get("tokenYMint")
        if not pool_address or (mint_x == SOL_MINT) == (mint_y == SOL_MINT):
            continue
        mint = mint_y if mint_x == SOL_MINT else mint_x
        if not mint:
            continue
        price = _sol_price({
            "current_price": position.get("poolPrice"),
            "token_x": {"address": mint_x},
            "token_y": {"address": mint_y},
        })
        if price is None:
            continue
        row = kon.execute(
            "SELECT baseline,alert_level FROM mw_price_state WHERE wallet=? AND pool=?",
            (wallet, pool_address),
        ).fetchone()
        if row is None:
            with kon:
                kon.execute(
                    "INSERT INTO mw_price_state(wallet,pool,mint,baseline,current,alert_level,updated_at) "
                    "VALUES(?,?,?,?,?,0,?)", (wallet, pool_address, mint, price, price, now)
                )
            continue
        baseline, previous_level = row
        drawdown = max(0.0, (baseline - price) / baseline * 100)
        # Keep a high-water baseline; a fresh high starts a new reference point.
        if price > baseline:
            with kon:
                kon.execute(
                    "UPDATE mw_price_state SET baseline=?,current=?,alert_level=0,updated_at=? "
                    "WHERE wallet=? AND pool=?", (price, price, now, wallet, pool_address)
                )
            continue
        # Reset episode only after recovery to within 10% of its baseline.
        if drawdown <= 10 and previous_level:
            with kon:
                kon.execute(
                    "UPDATE mw_price_state SET baseline=?,current=?,alert_level=0,updated_at=? "
                    "WHERE wallet=? AND pool=?", (price, price, now, wallet, pool_address)
                )
            continue
        level = _alert_level(drawdown, warning, critical)
        with kon:
            kon.execute(
                "UPDATE mw_price_state SET current=?,updated_at=? WHERE wallet=? AND pool=?",
                (price, now, wallet, pool_address),
            )
        if level <= previous_level:
            continue
        rug = _rug_check(kon, mint, wallet, pool_address,
                         trigger="price_warning" if level == 1 else "price_critical",
                         drawdown=round(drawdown, 2))
        status = "WARNING" if level == 1 else "CRITICAL"
        message = (
            f"MAIN WALLET — PRICE {status}\n"
            f"Pool: {pool_address}\nToken mint: {mint}\n"
            f"Harga meme/SOL baseline: {baseline:.12g} SOL\n"
            f"Harga sekarang: {price:.12g} SOL\n"
            f"Penurunan: -{drawdown:.2f}%\n"
            f"Status posisi: {'OUT OF RANGE' if position.get('outOfRange') else 'IN RANGE'}\n\n"
            f"RUG CHECK OTOMATIS\n{rug}\n\n"
            "Catatan: peringatan harga tidak membuktikan rug pull. Periksa kondisi pool dan transaksi."
        )
        try:
            import notify
            terkirim = notify.kirim(message)
        except Exception:
            logging.exception("Main Wallet: gagal mengirim alert.")
            terkirim = False
        if terkirim:
            with kon:
                kon.execute(
                    "UPDATE mw_price_state SET alert_level=? WHERE wallet=? AND pool=?",
                    (level, wallet, pool_address),
                )
