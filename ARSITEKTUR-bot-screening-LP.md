# Arsitektur: Bot Screening LP Meteora DLMM

Dibaca bersama `SPEC-bot-screening-LP.md`. SPEC mengatur **apa** yang disaring, file ini mengatur **bagaimana** kodenya disusun.

## 1. Alur data

```mermaid
flowchart TD
    A[Meteora API: pool TVL >= $5k] --> B[db: simpan snapshot TVL]
    B --> C[cek_pool: SOL, TVL, fee, volume, umur, bin step]
    C --> D[cek_tvl_stabil]
    D --> E[cek_harga: Jupiter]
    E --> F[cek_pvp: Meteora, cari simbol]
    F --> G[cek_rug: RugCheck]
    G --> H{sudah dikirim < 6 jam?}
    H -- belum --> I[Telegram + catat]
    H -- sudah --> J[lewati]
```

Arahnya satu: ambil, saring, kirim. Pool yang gagal di satu tahap langsung berhenti.

## 2. Kontrak modul

| File | Fungsi | Masuk → Keluar | Boleh mengakses |
|---|---|---|---|
| `meteora.py` | `ambil_pool()` | - → list `Pool` | Meteora |
| `meteora.py` | `cari_simbol(simbol)` | str → list `Pool` | Meteora |
| `checks.py` | `cek_pool`, `cek_dasar`, `vol_jendela`, `cek_pantau`, `cek_tvl_stabil`, `cek_harga`, `cek_pvp`, `cek_rug`, `hitung_bintang` | → `Hasil` | tidak ada |
| `net.py` | `get_json(url, ttl=0)`, `get_json_status`, `cek_url` | → JSON atau `None` | internet (dipakai modul API) |
| `jupiter.py` | `ambil_token(mint)` | str → dict atau `None` | Jupiter |
| `rugcheck.py` | `ambil_laporan(mint)` | str → dict atau `None` | RugCheck |
| `wallet.py` | `ringkas`, `posisi_terbuka`, `posisi_tertutup`, `tvl_pool`, `cek_wallet` | str → dict atau `None` | Meteora Portfolio & Pool API |
| `main_wallet.py` | `init_db`, `handle_command`, `handle_callback`, `handle_input`, `monitor` | → Telegram / `mw_*` | Meteora Portfolio, RugCheck, SQLite `mw_*` |
| `db.py` | `buka`, `simpan_tvl`, `riwayat_tvl`, `sudah_dikirim`, `tandai_dikirim`, `wallet_*`, `pos_*`, `pengaturan_*` | | SQLite |
| `notify.py` | `kirim`, `ubah_pesan`, `jawab_callback`, `ambil_interaksi` | → Telegram | Telegram |
| `main.py` | `siklus()`, `siklus_wallet()`, `selang()`, UI Telegram | merangkai semuanya | semua modul |

File pendukung: `requirements.txt` dan `.env.example`.

## 3. Bentuk data & Pemetaan Field API

```python
Pool = dict(alamat, nama, simbol, mint, mint_quote, tvl, mcap,
            fee_tvl_30m, volume_24h, bin_step, dibuat,
            holders, vol_kumulatif)
Hasil = tuple(lolos: bool, alasan: str)
```

Respons API diubah ke `Pool` hanya di `meteora.py`, dan portofolio wallet di `wallet.py`. Kalau nama field API berubah, cukup satu file yang diperbaiki.

### Pemetaan Field Jupiter & Meteora untuk PANTAU (diverifikasi dengan data asli)
- `GET https://dlmm.datapi.meteora.ag/pools`:
  - `token_x.holders` / `token_y.holders` (token non-SOL) → `holders` (int atau `None`)
  - `cumulative_metrics.volume` → `vol_kumulatif` (float atau `None`)
- `GET https://api.jup.ag/tokens/v2/search?query=<mint>` (blok `stats1h` dan `stats5m`):
  - `stats1h.priceChange` (float %) → perubahan harga 1 jam
  - `stats1h.buyVolume` (float USD), `stats1h.sellVolume` (float USD) → rasio beli/jual Jupiter (juga tersedia `numBuys`, `numSells`, dan `stats5m.*`)

### Pemetaan Field Meteora Portfolio API (diverifikasi dengan data asli)
- `GET /portfolio/open?user=<wallet>&page_size=50` (default `pageSize=20`, dengan `page_size=50` → `pageSize=50`; paginasi via `hasNext` & `page`):
  - `pools[].poolAddress` → `pool` (str)
  - `pools[].tokenX`, `pools[].tokenY` → `pasangan` (`"{tokenX}-{tokenY}"`)
  - `pools[].balances` (str angka USD) → `saldo` (float)
  - `pools[].unclaimedFees` (str angka USD) → `fee` (float)
  - `pools[].pnl` (str angka USD) → `pnl` (float)
  - `pools[].pnlPctChange` (str angka %) → `pnl_pct` (float)
  - `pools[].feePerTvl24h` (str angka %) → `fee_tvl_24h` (float)
  - `pools[].openPositionCount` (int), `pools[].outOfRange` (bool) | `bool(pools[].positionsOutOfRange)` → `keluar_rentang` (bool)
- `GET /portfolio?user=<wallet>&days_back=90&page_size=50` (default `days_back=90`, default `pageSize=20`; paginasi via `hasNext` & `page`):
  - `pools[].poolAddress` → `pool` (str)
  - `pools[].pnlUsd` (str angka USD) → `pnl_usd` (float)
  - `pools[].totalDeposit`, `totalWithdrawal`, `totalFee` (str) → float
  - `pools[].lastClosedAt` (int unix detik) → `ditutup` (int)
- Fallback TVL pool: `GET /pools/<poolAddress>` → `tvl` (float).

## 4. Database

```sql
CREATE TABLE tvl (pool TEXT, waktu INTEGER, tvl REAL);
CREATE INDEX idx_tvl ON tvl (pool, waktu);
CREATE TABLE terkirim (pool TEXT PRIMARY KEY, waktu INTEGER);
CREATE TABLE pengaturan (kunci TEXT PRIMARY KEY, nilai REAL);
CREATE TABLE wallet (alamat TEXT PRIMARY KEY, label TEXT, dibuat INTEGER);
CREATE TABLE wallet_pos (wallet TEXT, pool TEXT, PRIMARY KEY (wallet, pool));
CREATE TABLE snap_token (mint TEXT, waktu INTEGER, holders INTEGER, t10 REAL, PRIMARY KEY (mint, waktu));
CREATE INDEX idx_snap_token_waktu ON snap_token (waktu);
CREATE TABLE snap_vol (pool TEXT, waktu INTEGER, vol REAL, PRIMARY KEY (pool, waktu));
CREATE INDEX idx_snap_vol_waktu ON snap_vol (waktu);
CREATE TABLE pantau (pool TEXT PRIMARY KEY, mint TEXT, simbol TEXT, masuk INTEGER);
CREATE TABLE mw_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE mw_price_state (wallet TEXT NOT NULL, pool TEXT NOT NULL, mint TEXT NOT NULL, baseline REAL NOT NULL, current REAL NOT NULL, alert_level INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, PRIMARY KEY (wallet, pool));
CREATE TABLE mw_rug_history (id INTEGER PRIMARY KEY AUTOINCREMENT, wallet TEXT, pool TEXT, mint TEXT NOT NULL, trigger TEXT NOT NULL, drawdown REAL, result TEXT NOT NULL, checked_at INTEGER NOT NULL);
```

Skema `callback_data` wallet (semua ≤ 64 byte):
`w:home`, `w:open:<alamat>`, `w:add`, `w:del:<alamat>`, `w:del:ok:<alamat>`, `w:notif`, `w:ref:<alamat>`, serta `m:home` untuk kembali ke panel utama.

Skema `callback_data` Main Wallet (semua ≤ 64 byte):
`mw:menu`, `mw:overview`, `mw:pools`, `mw:rug`, `mw:wallet`, `mw:threshold`, `mw:history`.

Skema `callback_data` PANTAU & pengaturan (semua ≤ 64 byte):
`p:home`, `p:open:<pool>`, `p:del:<pool>`, `p:notif`,
`ps:home`, `ps:pre:<longgar|seimbang|ketat>`, `ps:p:<kode>`, `ps:-:<kode>`, `ps:+:<kode>`, `ps:set:<kode>`, `ps:def:<kode>`, `ps:reset`, `ps:reset:ok`.

## 5. Aturan batas

1. `checks.py` tidak memanggil internet atau database, sehingga bisa diuji dengan data contoh.
2. Hanya `main.py` yang tahu urutan tahap.
3. Modul API tidak berisi aturan filter.
4. Satu proses, satu loop. Tanpa thread, async, atau queue.
5. File baru hanya boleh ditambah jika arsitektur ini diubah dulu.

## 6. Urutan pengerjaan

Kerjakan satu tahap, buktikan jalan, baru lanjut.

| Tahap | Dikerjakan | Bukti selesai |
|---|---|---|
| 1 | `config.py`, `meteora.py` | 5 pool tercetak, satuan sudah dicocokkan |
| 2 | `cek_pool` | angka pool yang lolos sesuai web Meteora |
| 3 | `db.py`, `cek_tvl_stabil` | snapshot bertambah tiap siklus |
| 4 | `jupiter.py`, `cek_harga`, `cek_pvp` | alasan gagal tercetak |
| 5 | `rugcheck.py`, `cek_rug` | 3 token dicocokkan manual di rugcheck.xyz |
| 6 | `notify.py`, loop | berjalan 24 jam tanpa mati dan tanpa duplikat |

## 7. Instruksi untuk AI coding

> Kerjakan hanya tahap yang saya sebut. Ikuti SPEC dan ARSITEKTUR. Jika ada yang tidak jelas atau bertentangan, tanyakan, jangan menebak. Setelah selesai, tunjukkan bukti tahap itu lalu berhenti.
