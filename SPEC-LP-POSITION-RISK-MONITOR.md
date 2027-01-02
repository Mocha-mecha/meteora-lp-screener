# SPEC — LP Position & Slow-Rug Monitor

## Status
Design contract for the isolated feature branch `feature/lp-position-risk-monitor`. This document does not claim that the monitor is implemented or production-tested.

## Goal
Monitor only open Meteora DLMM positions owned by the configured wallet. Preserve the existing candidate screener behavior and keep monitoring read-only: no signing, swaps, deposits, withdrawals, claims, or private keys.

## Identity and security
- Set the main public wallet address through Telegram `/wallet` or `/wallet <address>`; `/wallet clear` disables monitoring. `.env` remains an optional bootstrap fallback only.
- Set drawdown thresholds through Telegram `/risk`, `/risk warn <percent>`, and `/risk critical <percent>`. Settings persist in a dedicated `lpmon_settings` SQLite table.
- The wallet is passed as the required `user` query parameter to Meteora's read-only portfolio endpoints.
- If it is empty or invalid, the position monitor is disabled and the existing screener continues normally.
- Never log API secrets or wallet private material. Never add `.env` or `bot.db` to Git.

## Position monitoring requirements
For each pool in `GET /portfolio/open?user=<WALLET_ADDRESS>`:
- Retrieve the wallet's open positions with `GET /positions/{pool_address}/pnl?user=<WALLET_ADDRESS>&status=open`.
- Track each `positionAddress` independently.
- Display current position value, PnL in SOL and USD, PnL percentage, unclaimed fees, all-time fees, lower/upper price range, active price, and out-of-range state.
- Display fee amounts in both SOL and USD using Meteora's supplied conversions. Do not estimate fee amounts from pool-wide fees.
- Keep SOL-denominated PnL as the SOL-relative performance measure. USD PnL is a separate fiat valuation and naturally changes with SOL/USD.
- Aggregate all positions per pool without double-counting.

## Meme/SOL drawdown alert
- Only evaluate pools where one side is the wrapped SOL mint `So11111111111111111111111111111111111111112`.
- Normalize the pool price to meme-token priced in SOL, regardless of token X/Y ordering.
- Save a baseline when a position is first observed by this monitor. For positions that existed before activation, this is the first-observed price, not a reconstructed original entry price.
- Defaults: warning at 30% decline and critical at 50% decline from baseline. Both are configurable.
- Alert even when the position is still in range. Include current range and whether price is in range.
- Add cooldown/state-transition logic: send once when crossing a threshold; do not repeat every polling cycle. Re-arm only after recovery below the configured recovery boundary or a new position lifecycle.
- Do not trigger this alert merely because SOL/USD declined. The measured pair price is meme/SOL.

## Behavior-based early warning
Use independent evidence categories and show the observed facts in every alert:
1. Pool TVL decline versus rolling peak.
2. SOL-side reserve decline (where the quote side is SOL), treated as a supporting signal rather than proof of LP withdrawal.
3. Abnormal fee/volume deterioration.
4. Creator balance decline from RugCheck snapshots.
5. Insider/holder concentration or related-wallet changes when the source returns sufficient data.
6. Pool state/blacklist and missing/stale data.
- A falling TVL or reserve alone is not proof of a rug pull: swaps, price movement, and range composition can change reserves. Label it as a risk indicator.
- Do not claim wallet relationships unless on-chain funding/transfer evidence supports them.
- Missing API data is "unknown", never "safe".
- Score should be explainable. Every point must map to a named observed indicator and timestamp.

## Alert policy
- Severity levels: INFO, WARNING, HIGH, CRITICAL.
- Use per-position and per-pool cooldowns, plus alert deduplication in SQLite.
- A price-drop warning and a behavior-risk alert are separate alert types.
- Telegram alert must include pool address, token mint, position address, baseline/current meme-SOL price, drawdown, active bin/range status, PnL SOL/USD, fee SOL/USD, TVL, indicators, timestamp, and Meteora link.
- No auto-close or trading action.

## Performance and resilience
- Reuse the existing `net.get_json` session, timeout and retry policy.
- Keep portfolio polling interval configurable and independent from the existing screening interval.
- Run position monitoring in a dedicated worker thread with its own SQLite connection so slow monitoring API calls cannot block the candidate screening loop.
- Validate Telegram inputs and persist wallet/threshold changes atomically; enforce WARNING < CRITICAL.
- One API failure for one pool must not stop other pools or the original screening loop.
- Paginate using `hasNext`; impose a configurable maximum page/pool count per cycle.
- Cache RugCheck reports and refresh them less frequently than position snapshots.
- Use SQLite tables/indexes dedicated to monitoring. Do not change or reinterpret existing `tvl`, `terkirim`, or `pengaturan` rows.
- Keep the feature read-only and optional when no wallet is configured.

## Data sources
Official Meteora DLMM API (no API key):
- `GET /portfolio/open?user=...`
- `GET /positions/{pool_address}/pnl?user=...&status=open`
- `GET /pools/{address}`
- `GET /pools/{address}/ohlcv?timeframe=5m|30m|1h...`
- `GET /positions/{position_address}/historical`

RugCheck:
- Existing project integration: `rugcheck.ambil_laporan(mint)`
- Treat creator balance and insider data as evidence only when fields are present and valid.

## Acceptance criteria
- Existing `python main.py --once` and screening results remain unchanged when `WALLET_ADDRESS` is blank.
- Configured wallet returns only that wallet's positions.
- SOL and USD PnL are shown separately; SOL/USD depreciation does not create a meme/SOL drawdown alert.
- Fee generated and unclaimed fees are separately labelled and shown in SOL/USD.
- Range and out-of-range status match Meteora API data.
- 30% and 50% alerts fire while still in range when pair price crosses thresholds.
- Alert deduplication prevents repeated messages each polling cycle.
- API failure, malformed response, and stale data never produce a "safe" result.
- Unit tests cover token orientation, price drawdown, alert transitions, PnL formatting and missing fields.
