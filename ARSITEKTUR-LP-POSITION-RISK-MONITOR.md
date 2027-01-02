# Architecture — LP Position & Slow-Rug Monitor

## Integration boundary
The current application is a single-process Python Telegram bot. The existing screening flow is:
`main.py -> meteora.py / checks.py / jupiter.py / rugcheck.py -> db.py -> notify.py`.

The monitor is an optional, read-only sidecar in the same process:
`main.py -> position_monitor.py -> Meteora DLMM Data API`
and
`main.py -> behavior_monitor.py -> Meteora pool state + SQLite history + cached RugCheck report`.

The existing candidate screening functions must not be repurposed for open-position monitoring.

## Polling
1. Existing screening continues on its current interval.
2. Position monitor has its own configurable interval (initial recommendation: 300 seconds).
3. One portfolio request obtains the open pool list.
4. For each monitored pool, request the wallet-specific open position PnL page and current pool state.
5. Refresh RugCheck only on its own slower cache interval.
6. Store compact snapshots and evaluate alerts.
7. Send deduplicated Telegram notifications.

Use a per-cycle pool cap and API timeout. Never run one request per position if the pool-level endpoint already returns all positions for that pool.

## Data contracts
- Wallet identity: `.env: WALLET_ADDRESS`.
- Portfolio source: `GET /portfolio/open`, required query `user`.
- Position source: `GET /positions/{pool_address}/pnl`, required query `user`, `status=open`.
- Pool source: `GET /pools/{address}`.
- Optional candle source: `GET /pools/{address}/ohlcv`.
- Price orientation must be normalized from token mints. For meme/SOL, store meme units priced in SOL; if the SOL mint is token X, invert the API pair price only after validating API price orientation against token X/Y metadata.

## SQLite isolation
Add new tables with a dedicated prefix, for example:
- `lp_position_state`: position address, pool, token mint, first-seen time, baseline pair price, last alert levels.
- `lp_pool_snapshots`: pool, timestamp, pair price, TVL, SOL-side reserve, fee/volume metrics, source freshness.
- `lp_wallet_snapshots`: pool, timestamp, creator balance, holder/insider summary and report timestamp.
- `lp_alerts`: deduplication key, severity, alert type, first/last sent time.

Create indexes on pool/time, position address, and alert key. Keep existing schema and rows intact.

## Risk model
Use independent rules before any aggregate score:
- Meme/SOL drawdown thresholds are hard threshold alerts (30% WARNING, 50% CRITICAL by default).
- Position out-of-range is a status, not a rug signal.
- TVL decline, SOL reserve decline, fee deterioration, creator balance reduction and insider concentration contribute to behavior risk only when the relevant observations exist.
- Risk score must include a reason list and source timestamps. Unknown fields are excluded from scoring and shown as unknown.
- Pool TVL/reserve movement is not labelled as a confirmed liquidity withdrawal unless the transaction evidence identifies a withdrawal event.

## Reliability
- Every API call uses existing `net.get_json`.
- Catch errors per pool; do not abort the whole screening cycle.
- No new threads, async runtime, database server, web dashboard, or trading dependencies.
- Position monitor disabled by default until `WALLET_ADDRESS` is configured.
- No private keys, signing, swaps, or position management actions.

## Validation sequence
1. Verify Meteora API field semantics using a live read-only wallet response.
2. Test wallet scoping and pagination.
3. Verify token X/Y price orientation on at least two meme/SOL pools.
4. Compare one position's SOL/USD PnL, range and fee values with Meteora UI.
5. Test simulated price decline thresholds and cooldown behavior.
6. Run existing `--once` and compare screening output before/after.
7. Run monitor with API failures injected and confirm screening continues.
