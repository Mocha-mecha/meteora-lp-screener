"""Read-only Meteora DLMM wallet position and pool-risk monitor."""
import logging
import time

import config
import net
import notify
import rugcheck

BASE = "https://dlmm.datapi.meteora.ag"
SOL_MINT = config.SOL_MINT


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _get(path, params=None):
    return net.get_json(f"{BASE}{path}", params=params)


def _pages(path, params, key, max_pages=4):
    rows = []
    for page in range(1, max_pages + 1):
        query = dict(params, page=page, page_size=50)
        data = _get(path, query)
        if not isinstance(data, dict) or not isinstance(data.get(key), list):
            return None
        rows.extend(data[key])
        if not data.get("hasNext"):
            break
    return rows


def _ensure(kon):
    kon.executescript("""
        CREATE TABLE IF NOT EXISTS lpmon_position (
            position TEXT PRIMARY KEY, pool TEXT NOT NULL, mint TEXT,
            first_seen INTEGER NOT NULL, baseline_price REAL,
            warning_sent INTEGER DEFAULT 0, critical_sent INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_lpmon_position_pool ON lpmon_position(pool);
        CREATE TABLE IF NOT EXISTS lpmon_snapshot (
            pool TEXT NOT NULL, ts INTEGER NOT NULL, price REAL,
            tvl REAL, sol_reserve REAL, volume_24h REAL, fees_24h REAL,
            tvl_sol REAL, volume_tvl REAL, fee_tvl REAL,
            PRIMARY KEY(pool, ts)
        );
        CREATE INDEX IF NOT EXISTS idx_lpmon_snapshot_pool_ts ON lpmon_snapshot(pool, ts);
        CREATE TABLE IF NOT EXISTS lpmon_alert (
            alert_key TEXT PRIMARY KEY, last_sent INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lpmon_settings (kunci TEXT PRIMARY KEY, nilai TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS lpmon_token_behavior (
            mint TEXT PRIMARY KEY, ts INTEGER NOT NULL,
            creator_pct REAL, insider_pct REAL
        );
    """)
    columns = {row[1] for row in kon.execute("PRAGMA table_info(lpmon_snapshot)")}
    for name in ("tvl_sol", "volume_tvl", "fee_tvl"):
        if name not in columns:
            kon.execute(f"ALTER TABLE lpmon_snapshot ADD COLUMN {name} REAL")
    kon.commit()


def muat_pengaturan(kon):
    _ensure(kon)
    rows = dict(kon.execute("SELECT kunci, nilai FROM lpmon_settings").fetchall())
    if "wallet" in rows:
        config.WALLET_ADDRESS = str(rows["wallet"] or "").strip()
    for key, attr in (("warn", "LPMON_DROP_WARN"), ("critical", "LPMON_DROP_CRITICAL")):
        if key in rows:
            setattr(config, attr, float(rows[key]))
    return pengaturan(kon)


def _save_setting(kon, key, value):
    _ensure(kon)
    with kon:
        kon.execute("INSERT OR REPLACE INTO lpmon_settings(kunci, nilai) VALUES (?, ?)", (key, str(value)))


def set_wallet(kon, wallet):
    wallet = (wallet or "").strip()
    _save_setting(kon, "wallet", wallet)
    config.WALLET_ADDRESS = wallet
    return wallet


def set_threshold(kon, key, value):
    limits = {"warn": (5.0, 90.0, "LPMON_DROP_WARN"), "critical": (10.0, 95.0, "LPMON_DROP_CRITICAL")}
    if key not in limits:
        raise ValueError("Ambang tidak dikenal.")
    low, high, attr = limits[key]
    number = float(value)
    if not low <= number <= high:
        raise ValueError(f"Ambang {key} harus antara {low:g}% dan {high:g}%.")
    other = config.LPMON_DROP_CRITICAL if key == "warn" else config.LPMON_DROP_WARN
    if (key == "warn" and number >= other) or (key == "critical" and number <= other):
        raise ValueError("Ambang WARNING harus lebih kecil daripada CRITICAL.")
    _save_setting(kon, key, number)
    setattr(config, attr, number)
    return number


def pengaturan_runtime():
    return {"wallet": config.WALLET_ADDRESS, "warn": config.LPMON_DROP_WARN, "critical": config.LPMON_DROP_CRITICAL}


def pengaturan(kon):
    return {"wallet": config.WALLET_ADDRESS, "warn": config.LPMON_DROP_WARN, "critical": config.LPMON_DROP_CRITICAL}

def _portfolio(wallet):
    return _pages("/portfolio/open", {"user": wallet}, "pools")


def _position_rows(pool, wallet):
    return _pages(f"/positions/{pool}/pnl", {"user": wallet, "status": "open"}, "positions", 2)


def _pool_state(pool):
    data = _get(f"/pools/{pool}")
    if not isinstance(data, dict):
        return None
    # API current_price is token Y per token X.
    return data


def _pair_price_sol(pool_data):
    x = (pool_data.get("token_x") or {}).get("address")
    y = (pool_data.get("token_y") or {}).get("address")
    price = _num(pool_data.get("current_price"))
    if not price or price <= 0:
        return None, None
    if y == SOL_MINT:
        return price, x
    if x == SOL_MINT:
        return 1.0 / price, y
    return None, None


def _snapshot(kon, pool, state, pair_price):
    now = int(time.time())
    token_x = state.get("token_x") or {}
    token_y = state.get("token_y") or {}
    sol_reserve = None
    if token_x.get("address") == SOL_MINT:
        sol_reserve = _num(state.get("token_x_amount"))
    elif token_y.get("address") == SOL_MINT:
        sol_reserve = _num(state.get("token_y_amount"))
    volume = state.get("volume") or {}
    fees = state.get("fees") or {}
    volume_24h = _num(volume.get("24h"))
    fees_24h = _num(fees.get("24h"))
    tvl = _num(state.get("tvl"))
    sol_metrics = token_x if token_x.get("address") == SOL_MINT else token_y if token_y.get("address") == SOL_MINT else {}
    sol_usd = _num(sol_metrics.get("price"))
    tvl_sol = tvl / sol_usd if tvl is not None and sol_usd and sol_usd > 0 else None
    volume_tvl = volume_24h / tvl if volume_24h is not None and tvl and tvl > 0 else None
    fee_tvl = fees_24h / tvl if fees_24h is not None and tvl and tvl > 0 else None
    kon.execute(
        "INSERT OR REPLACE INTO lpmon_snapshot "
        "(pool, ts, price, tvl, sol_reserve, volume_24h, fees_24h, tvl_sol, volume_tvl, fee_tvl) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (pool, now, pair_price, tvl, sol_reserve, volume_24h, fees_24h, tvl_sol, volume_tvl, fee_tvl),
    )
    kon.execute("DELETE FROM lpmon_snapshot WHERE ts < ?", (now - 7 * 86400,))
    return now, sol_reserve, volume_tvl, fee_tvl, tvl_sol


def _risk_signals(kon, pool, now, tvl, sol_reserve, volume_24h, fees_24h, blacklisted):
    rows = kon.execute(
        "SELECT ts, tvl_sol, sol_reserve, volume_tvl, fee_tvl FROM lpmon_snapshot "
        "WHERE pool=? AND ts>=? ORDER BY ts",
        (pool, now - 6 * 3600),
    ).fetchall()
    reasons = []
    if blacklisted:
        reasons.append("pool ditandai blacklisted oleh Meteora")
    if len(rows) >= 3:
        tvls = [r[1] for r in rows if r[1] is not None]
        reserves = [r[2] for r in rows if r[2] is not None]
        volumes = [r[3] for r in rows if r[3] is not None]
        fees = [r[4] for r in rows if r[4] is not None]
        if tvl is not None and tvls and max(tvls) > 0:
            drop = (max(tvls) - tvl) / max(tvls) * 100
            if drop >= config.LPMON_TVL_DROP_WARN:
                reasons.append(f"TVL dalam satuan SOL turun {drop:.1f}% dari puncak 6j (dinormalisasi terhadap harga SOL)")
        if sol_reserve is not None and reserves and max(reserves) > 0:
            drop = (max(reserves) - sol_reserve) / max(reserves) * 100
            if drop >= config.LPMON_SOL_RESERVE_DROP_WARN:
                reasons.append(f"cadangan SOL turun {drop:.1f}% dari puncak 6j")
        if volume_24h is not None and len(volumes) >= 2:
            baseline = max(volumes[:-1])
            if baseline > 0 and volume_24h <= baseline * config.LPMON_ACTIVITY_RATIO_WARN:
                reasons.append("rasio volume/TVL merosot dibanding snapshot sebelumnya")
        if fees_24h is not None and len(fees) >= 2:
            baseline = max(fees[:-1])
            if baseline > 0 and fees_24h <= baseline * config.LPMON_ACTIVITY_RATIO_WARN:
                reasons.append("rasio fee/TVL merosot dibanding snapshot sebelumnya")
    return reasons



def _token_behavior(kon, mint):
    """Compare cached RugCheck creator and insider percentages."""
    if not mint:
        return []
    row = kon.execute(
        "SELECT ts, creator_pct, insider_pct FROM lpmon_token_behavior WHERE mint=?",
        (mint,),
    ).fetchone()
    now = int(time.time())
    if row and now - row[0] < config.LPMON_RUGCHECK_CACHE:
        return []
    report = rugcheck.ambil_laporan(mint)
    if not isinstance(report, dict):
        return []
    token = report.get("token") or {}
    supply = _num(token.get("supply"))
    if not supply or supply <= 0:
        return []
    creator = _num(report.get("creatorBalance"))
    creator_pct = creator / supply * 100 if creator is not None else None
    networks = report.get("insiderNetworks") or []
    insider_pct = sum(_num(x.get("tokenAmount"), 0) for x in networks) / supply * 100
    reasons = []
    if row:
        if row[1] is not None and creator_pct is not None:
            delta = row[1] - creator_pct
            if delta >= config.LPMON_DEV_BALANCE_DROP_WARN:
                reasons.append(
                    f"saldo token creator turun {delta:.2f} poin persentase; belum membuktikan penjualan"
                )
        if row[2] is not None and insider_pct - row[2] >= config.LPMON_INSIDER_RISE_WARN:
            reasons.append(
                f"porsi token insider naik {insider_pct - row[2]:.2f} poin persentase"
            )
    kon.execute(
        "INSERT OR REPLACE INTO lpmon_token_behavior VALUES (?, ?, ?, ?)",
        (mint, now, creator_pct, insider_pct),
    )
    kon.commit()
    return reasons


def _alert_once(kon, key, text, cooldown):
    now = int(time.time())
    row = kon.execute("SELECT last_sent FROM lpmon_alert WHERE alert_key=?", (key,)).fetchone()
    if row and now - row[0] < cooldown:
        return False
    if notify.kirim(text):
        kon.execute("INSERT OR REPLACE INTO lpmon_alert VALUES (?, ?)", (key, now))
        kon.commit()
        return True
    return False


def _register_position(kon, position, pool, mint, price):
    row = kon.execute(
        "SELECT first_seen, baseline_price, warning_sent, critical_sent "
        "FROM lpmon_position WHERE position=?", (position,)
    ).fetchone()
    if row:
        return row
    now = int(time.time())
    kon.execute(
        "INSERT INTO lpmon_position(position,pool,mint,first_seen,baseline_price) VALUES(?,?,?,?,?)",
        (position, pool, mint, now, price),
    )
    kon.commit()
    return now, price, 0, 0


def _position_text(pool_name, pool, pos):
    pnl_usd = _num(pos.get("pnlUsd"))
    pnl_sol = _num(pos.get("pnlSol"))
    pnl_pct = _num(pos.get("pnlPctChange"))
    pnl_sol_pct = _num(pos.get("pnlSolPctChange"))
    fees = pos.get("allTimeFees") or {}
    fee_total = fees.get("total") or {}
    unrealized = pos.get("unrealizedPnl") or {}
    fee_x = unrealized.get("unclaimedFeeTokenX") or {}
    fee_y = unrealized.get("unclaimedFeeTokenY") or {}
    fee_usd = _num(fee_x.get("usd"), 0) + _num(fee_y.get("usd"), 0)
    fee_sol = _num(fee_x.get("amountSol"), 0) + _num(fee_y.get("amountSol"), 0)
    fee_total_usd = _num(fee_total.get("usd"))
    fee_total_sol = _num(fee_total.get("sol"))
    balance_usd = _num(unrealized.get("balances"))
    balance_sol = _num(unrealized.get("balancesSol"))
    status = pos.get("isOutOfRange")
    status_text = "OUT OF RANGE" if status is True else "IN RANGE" if status is False else "UNKNOWN"
    lines = [
        f"{pool_name}",
        f"Pool: {pool}",
        f"Position: {pos.get('positionAddress')}",
        f"PnL: {pnl_sol if pnl_sol is not None else 'N/A'} SOL | "
        f"${pnl_usd:,.2f} USD" if pnl_usd is not None else "PnL: N/A",
    ]
    if pnl_pct is not None or pnl_sol_pct is not None:
        lines.append(f"PnL %: USD {pnl_pct if pnl_pct is not None else 'N/A'}% | SOL {pnl_sol_pct if pnl_sol_pct is not None else 'N/A'}%")
    if balance_usd is not None:
        lines.append(f"Nilai posisi: ${balance_usd:,.2f} USD | {balance_sol if balance_sol is not None else 'N/A'} SOL")
    lines.append(
        f"Fee belum diklaim: {fee_sol:.6f} SOL | ${fee_usd:,.2f} USD"
    )
    if fee_total_usd is not None or fee_total_sol is not None:
        lines.append(
            f"Fee terkumpul all-time: {fee_total_sol if fee_total_sol is not None else 'N/A'} SOL | "
            f"${fee_total_usd:,.2f} USD"
        )
    lines.extend([
        f"Range: {pos.get('minPrice', 'N/A')} – {pos.get('maxPrice', 'N/A')}",
        f"Status range: {status_text}",
        f"https://app.meteora.ag/dlmm/{pool}",
    ])
    return "\n".join(lines)


def laporan(kon):
    wallet = config.WALLET_ADDRESS.strip()
    if not wallet:
        return "LP Monitor belum aktif. Isi WALLET_ADDRESS di .env."
    pools = _portfolio(wallet)
    if pools is None:
        return "Data portfolio Meteora tidak tersedia saat ini."
    lines = [f"OPEN METEORA POSITIONS — {len(pools)} pool"]
    for item in pools[:config.LPMON_MAX_POOLS]:
        pool = item.get("poolAddress")
        if not pool:
            continue
        positions = _position_rows(pool, wallet)
        if positions is None:
            lines.append(f"\n{pool}: data posisi tidak tersedia.")
            continue
        for pos in positions:
            if not pos.get("isClosed"):
                lines.append("\n" + _position_text(
                    f"{item.get('tokenX', 'Token X')} / {item.get('tokenY', 'Token Y')}",
                    pool, pos,
                ))
    return "\n".join(lines)[:3900]


def siklus(kon):
    wallet = config.WALLET_ADDRESS.strip()
    if not wallet:
        return {"enabled": False, "pools": 0, "positions": 0}
    _ensure(kon)
    pools = _portfolio(wallet)
    if pools is None:
        logging.warning("LP monitor: portfolio endpoint gagal; screening utama tetap berjalan")
        return {"enabled": True, "error": "portfolio unavailable"}

    checked = 0
    for item in pools[:config.LPMON_MAX_POOLS]:
        pool = item.get("poolAddress")
        if not pool:
            continue
        try:
            state = _pool_state(pool)
            positions = _position_rows(pool, wallet)
            if not state or positions is None:
                logging.warning("LP monitor: data tidak lengkap untuk pool %s", pool)
                continue
            pair_price, meme_mint = _pair_price_sol(state)
            now, sol_reserve, volume_tvl, fee_tvl, tvl_sol = _snapshot(
                kon, pool, state, pair_price
            )
            risk = _risk_signals(
                kon, pool, now, tvl_sol, sol_reserve,
                volume_tvl, fee_tvl, bool(state.get("is_blacklisted")),
            )
            risk.extend(_token_behavior(kon, meme_mint))
            if risk:
                _alert_once(
                    kon, f"behavior:{pool}",
                    "⚠️ BEHAVIOR RISK — " + str(item.get("tokenX", "")) + "/" + str(item.get("tokenY", "")) +
                    f"\nPool: {pool}\n" + "\n".join(f"• {x}" for x in risk) +
                    f"\nTVL: ${_num(state.get('tvl'), 0):,.0f}" +
                    f"\nhttps://app.meteora.ag/dlmm/{pool}",
                    config.LPMON_ALERT_COOLDOWN,
                )

            for pos in positions:
                if pos.get("isClosed"):
                    continue
                position = pos.get("positionAddress")
                if not position:
                    continue
                checked += 1
                _register_position(kon, position, pool, meme_mint, pair_price)
                row = kon.execute(
                    "SELECT baseline_price, warning_sent, critical_sent FROM lpmon_position WHERE position=?",
                    (position,),
                ).fetchone()
                baseline, warning_sent, critical_sent = row
                if meme_mint and pair_price and baseline and baseline > 0:
                    drawdown = (1 - pair_price / baseline) * 100
                    level = 2 if drawdown >= config.LPMON_DROP_CRITICAL else 1 if drawdown >= config.LPMON_DROP_WARN else 0
                    already = critical_sent if level == 2 else warning_sent
                    if level and not already:
                        label = "CRITICAL" if level == 2 else "WARNING"
                        text = (
                            f"🚨 MEME/SOL PRICE DROP — {label}\n"
                            f"{item.get('tokenX','')}/{item.get('tokenY','')}\n"
                            f"Penurunan pair meme/SOL: {drawdown:.1f}%\n"
                            f"Baseline: {baseline:.10f} SOL | Sekarang: {pair_price:.10f} SOL\n"
                            f"Range: {pos.get('minPrice','N/A')} – {pos.get('maxPrice','N/A')}\n"
                            f"Status: {'OUT OF RANGE' if pos.get('isOutOfRange') else 'MASIH DI DALAM RANGE' if pos.get('isOutOfRange') is False else 'UNKNOWN'}\n"
                            + _position_text(item.get("tokenX","")+" / "+item.get("tokenY",""), pool, pos, None) +
                            f"\nhttps://app.meteora.ag/dlmm/{pool}"
                        )
                        if notify.kirim(text):
                            kon.execute(
                                "UPDATE lpmon_position SET warning_sent=CASE WHEN ?=1 THEN 1 ELSE warning_sent END, "
                                "critical_sent=CASE WHEN ?=2 THEN 1 ELSE critical_sent END WHERE position=?",
                                (level, level, position),
                            )
                            kon.commit()
            kon.commit()
        except Exception:
            logging.exception("LP monitor gagal untuk pool %s", pool)
    return {"enabled": True, "pools": len(pools), "positions": checked}


def ringkasan(kon):
    _ensure(kon)
    return kon.execute(
        "SELECT COUNT(*), COUNT(DISTINCT pool) FROM lpmon_position"
    ).fetchone()
