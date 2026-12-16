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
| `checks.py` | `cek_pool(pool)` | `Pool` → `Hasil` | tidak ada |
| `checks.py` | `cek_tvl_stabil(pool, riwayat)` | → `Hasil` | tidak ada |
| `checks.py` | `cek_harga(data)` | → `Hasil` | tidak ada |
| `checks.py` | `cek_pvp(pool, kembaran)` | → `Hasil` | tidak ada |
| `checks.py` | `cek_rug(laporan, pool)` | → `Hasil` | tidak ada |
| `checks.py` | `hitung_bintang(data)` | → int | tidak ada |
| `net.py` | `get_json(url)` | → JSON atau `None` | internet (dipakai modul API) |
| `jupiter.py` | `ambil_token(mint)` | str → dict atau `None` | Jupiter |
| `rugcheck.py` | `ambil_laporan(mint)` | str → dict atau `None` | RugCheck |
| `db.py` | `buka`, `simpan_tvl`, `riwayat_tvl`, `sudah_dikirim`, `tandai_dikirim` | | SQLite |
| `notify.py` | `kirim(teks)` | str → bool | Telegram |
| `main.py` | `siklus()` | merangkai semuanya | semua modul |

File pendukung: `requirements.txt` dan `.env.example`.

## 3. Bentuk data

```python
Pool = dict(alamat, nama, simbol, mint, mint_quote, tvl,
            fee_tvl_30m, volume_24h, bin_step, dibuat)
Hasil = tuple(lolos: bool, alasan: str)
```

Respons API diubah ke `Pool` hanya di `meteora.py`. Kalau nama field API berubah, cukup satu file yang diperbaiki.

## 4. Database

```sql
CREATE TABLE tvl (pool TEXT, waktu INTEGER, tvl REAL);
CREATE INDEX idx_tvl ON tvl (pool, waktu);
CREATE TABLE terkirim (pool TEXT PRIMARY KEY, waktu INTEGER);
```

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
