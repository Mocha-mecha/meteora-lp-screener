# Bot Screening LP Meteora DLMM

Bot Python satu-proses untuk memantau pool **Meteora DLMM** berpasangan **SOL**, menyaring kandidat berdasarkan metrik pool, kestabilan TVL, perubahan harga token, anti-PvP, dan keamanan RugCheck, lalu mengirim sinyal serta menyediakan kontrol interaktif lewat **Telegram**.

---

## Fitur Utama

- **Screening Otomatis Berjadwal** setiap `120` detik (`INTERVAL_DETIK`):
  1. **Filter Pool (Meteora):** pasangan quote `SOL`, rentang TVL, Market Cap minimum (`>= $300.000`), `fee/TVL 30m`, `volume 24h`, umur pool, dan `bin_step`.
  2. **Kestabilan TVL (SQLite):** mencatat snapshot TVL (pool `>= $5.000`) dan menolak pool dengan penurunan TVL melebihi batas dalam jendela 6 jam.
  3. **Filter Harga (Jupiter):** membatasi kenaikan harga 1 jam dan 24 jam agar terhindar dari puncak pump.
  4. **Anti-PvP (Meteora):** memastikan token memiliki TVL terbesar di antara simbol kembar berpasangan SOL.
  5. **Keamanan Token (RugCheck):** cek mint/freeze authority, risiko `danger`, skor normalisasi, top 10 holder, kepemilikan dev, dan jaringan insider.
- **Skor Bintang (`⭐`)** berdasarkan momentum harga 1j/24j dan umur token untuk mengurutkan kualitas sinyal.
- **Pembeda Sinyal & Kandidat Berpotensi:**
  - `🚨 SINYAL LP [TERVALIDASI]`: pool yang lolos seluruh tahap screening.
  - `⚠️ KANDIDAT BERPOTENSI (BELUM TERVALIDASI)`: pool yang lolos filter awal (`cek_pool`) namun gagal di tahap lanjutan, lengkap dengan alasan gagalnya (deduplikasi terpisah agar tidak memblokir sinyal tervalidasi).
- **Sinyal `👀 PANTAU` (Indikasi Akumulasi, Data Gratis):**
  - Menandai pool yang lolos filter dasar (`SOL`, rentang `TVL`, `umur`, `bin step`, `is_blacklisted=false`) saat volume 15 menit melonjak (`>= 3.0x`), tekanan beli Jupiter dominan (`>= 1.2x`), harga 1j masih datar (`-10%` s/d `+5%`), holder naik (`>= 3%`), dan lolos keamanan RugCheck terkunci + `T10` stabil.
  - **Batasan jujur:** tanpa data wallet/smart money, ini hanya **proksi** dari volume, arah transaksi, dan jumlah holder. Aktivitas bundler/insider bisa terlihat serupa, sehingga seluruh filter keamanan tetap wajib lolos.
  - **Syarat riwayat ~1 jam:** kondisi lonjakan volume 15m, kenaikan holder, dan stabilitas T10 membutuhkan snapshot ~1 jam. Selama ~1 jam pertama sejak bot dinyalakan, sinyal `👀 PANTAU` belum aktif (status kesiapan terlihat di `/status`).
  - Watchlist dapat dipantau & diatur langsung dari Telegram lewat `/pantau` dan `/pantau_atur` (preset `Longgar` / `Seimbang` / `Ketat`, tombol `➖`/`➕`, atau ketik angka).
- **Pemantau Wallet LP (Meteora DLMM, Read-Only):**
  - Simpan hingga `20` alamat wallet Solana publik (tanpa private key/transaksi) via panel `/wallet`.
  - Menampilkan posisi terbuka (pasangan token, TVL, saldo USD, fee belum diklaim, PnL, status keluar rentang), winrate per pool tertutup 90 hari, dan tombol link langsung ke Meteora.
  - Polling otomatis tiap `300` detik untuk mengirim notifikasi saat wallet membuka posisi di pool baru (bisa ON/OFF dari panel wallet).
- **Main Wallet (`/mainAddress`, Read-Only & Terisolasi):**
  - Menyimpan 1 alamat wallet pribadi terpisah dari daftar `/wallet` (`mw_settings`, `mw_price_state`, `mw_rug_history`).
  - Menampilkan Overview/PnL agregat Meteora, pool aktif (`IN RANGE` / `OUT OF RANGE`), Rug Check manual per mint beserta riwayatnya, dan peringatan penurunan harga meme/SOL (`WARNING` / `CRITICAL` yang dapat diatur).
- **Kontrol Telegram Lengkap:**
  - **Reply Keyboard** persisten dan **Inline Keyboard** interaktif (termasuk pembatasan akses opsional `TELEGRAM_ALLOWED_IDS`).
  - Ubah ambang filter langsung dari Telegram (`/filter`) via tombol `✏️` (**Force Reply** + validasi nilai wajar) atau preset; tersimpan permanen di `bot.db`.
  - **Cek pool cepat:** cukup tempel alamat pool, CA token, atau link URL Meteora langsung ke chat tanpa mengetik `/cek`.
  - Lihat daftar pool aktif (`/trending`, `/kandidat`), tes koneksi & latensi API (`/ping`), dan pemicu scan manual (`/scan`).

---

## Struktur Proyek

| File | Fungsi |
|---|---|
| `main.py` | Loop utama screening, polling wallet, dan UI/keyboard Telegram |
| `wallet.py` | Pengambilan posisi terbuka, winrate per pool tertutup, dan TVL wallet (read-only) |
| `main_wallet.py` | Fitur Main Wallet terpisah: overview PnL, pool aktif, monitoring drawdown, dan Rug Check |
| `config.py` | Nilai default ambang filter, konfigurasi wallet, interval, dan definisi kunci `/filter` |
| `meteora.py` | Pengambilan data pool & pencarian simbol dari Meteora DLMM API |
| `checks.py` | Seluruh fungsi logika filter pool, TVL stabil, harga, anti-PvP, RugCheck, dan bintang |
| `jupiter.py` | Pengambilan data harga & umur token dari Jupiter API |
| `rugcheck.py` | Pengambilan laporan keamanan token dari RugCheck API |
| `net.py` | HTTP client (`requests.Session`), retry/rate-limit handling, cache TTL, dan cek latensi |
| `db.py` | Penyimpanan SQLite (`bot.db`) untuk snapshot TVL, notifikasi, filter, `wallet`, dan `wallet_pos` |
| `notify.py` | Integrasi Telegram Bot API (`sendMessage`, `editMessageText`, `getUpdates`, `setMyCommands`) & hak akses |
| `diagnosa.py` | Skrip pemeriksaan koneksi API, kecocokan satuan data, dan breakdown tahap filter |
| `tests/test_wallet.py` | Unit test data tiruan (tanpa internet) untuk fitur wallet dan regresi screening LP |
| `tests/test_pantau.py` | Unit test data tiruan (tanpa internet) untuk sinyal `👀 PANTAU` & pengaturan `/pantau_atur` |
| `tests/test_main_wallet.py` | Unit test data tiruan (tanpa internet) untuk fitur Main Wallet & isolasi tabel |
| `.env.example` | Template variabel environment rahasia |
| `requirements.txt` | Daftar dependensi Python (`requests`, `python-dotenv`) |
| `SPEC-bot-screening-LP.md` | Spesifikasi dasar kebutuhan bot |
| `ARSITEKTUR-bot-screening-LP.md` | Rancangan arsitektur dan kontrak antar modul |

---

## Persyaratan & Instalasi

1. Pastikan **Python 3.10+** sudah terpasang.
2. Clone repository dan masuk ke direktori proyek:
   ```zsh
   git clone https://github.com/Mocha-mecha/meteora-lp-screener.git
   cd meteora-lp-screener
   ```
3. Buat virtual environment dan pasang dependensi:
   ```zsh
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

---

## Konfigurasi Environment (`.env`)

1. Salin template `.env.example` menjadi `.env`:
   ```zsh
   cp .env.example .env
   ```
2. Isi variabel di dalam `.env`:
   ```env
   TELEGRAM_TOKEN=1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   TELEGRAM_CHAT_ID=123456789
   JUPITER_API_KEY=
   TELEGRAM_ALLOWED_IDS=
   ```
   - **`TELEGRAM_TOKEN`**: token bot lengkap dari `@BotFather` (format `<id_bot>:<token>`).
   - **`TELEGRAM_CHAT_ID`**: User ID Telegram Anda (cek lewat `@userinfobot`) atau ID grup/channel tujuan. Jangan lupa kirim `/start` ke bot Anda terlebih dahulu.
   - **`JUPITER_API_KEY`**: opsional, isi jika terkena pembatasan rate limit atau `HTTP 401` dari Jupiter API.
   - **`TELEGRAM_ALLOWED_IDS`**: opsional, daftar User ID Telegram yang diizinkan mengontrol bot (pisahkan koma) jika bot dipakai di grup.

> **Keamanan:** File `.env`, `bot.db`, `bot.log`, `.venv/`, dan `__pycache__/` sudah otomatis dikecualikan di `.gitignore` agar token, chat ID, dan log lokal Anda tidak ikut terpublikasi ke GitHub.

---

## Cara Menjalankan

### 1. Uji Coba Sekali Jalan (Tanpa Telegram)
Menjalankan 1 siklus screening dan mencetak hasilnya langsung ke terminal:
```zsh
.venv/bin/python main.py --once
```

### 2. Cek Kesehatan API & Breakdown Filter
Menguji koneksi ke Telegram, Meteora, Jupiter, RugCheck, serta melihat berapa pool yang gugur di setiap tahap filter:
```zsh
.venv/bin/python diagnosa.py
```

### 3. Jalankan Normal (Foreground di Terminal)
Menjalankan loop screening setiap `120` detik + menerima perintah Telegram:
```zsh
source .venv/bin/activate
python main.py
```
Tekan `Ctrl + C` untuk menghentikan.

### 4. Jalankan di Background dengan `nohup` (Linux / macOS)
Tetap berjalan meskipun jendela terminal ditutup:
```zsh
nohup .venv/bin/python main.py > bot.log 2>&1 &
```

### 5. Jalankan di Background Anti-Sleep di macOS (`nohup` + `caffeinate`)
Direkomendasikan jika bot dijalankan semalaman di Mac agar proses tidak terjeda saat layar mati/Mac idle:
```zsh
nohup caffeinate -i .venv/bin/python main.py > bot.log 2>&1 &
```

### 6. Jalankan di Sesi Terpisah dengan `tmux` (Opsional untuk VPS/Server)
```zsh
tmux new -s bot-lp ".venv/bin/python main.py"
```
- Keluar tanpa mematikan bot: tekan `Ctrl + B`, lalu `D`.
- Masuk kembali ke sesi: `tmux attach -t bot-lp`.

---

## Memantau & Menghentikan Bot (Background)

- **Pantau log secara live:**
  ```zsh
  tail -f bot.log
  ```
  *(Tekan `Ctrl + C` untuk keluar dari tampilan log tanpa mematikan bot.)*
- **Cek proses yang sedang berjalan:**
  ```zsh
  pgrep -fl "main.py"
  ```
  *(Pastikan hanya ada **1** proses `main.py` berjalan agar Telegram `getUpdates` tidak bentrok `HTTP 409`.)*
- **Hentikan bot:**
  ```zsh
  pkill -f "main.py"
  ```
- **Restart bot:**
  ```zsh
  pkill -f "main.py"
  nohup caffeinate -i .venv/bin/python main.py > bot.log 2>&1 &
  ```

---

## Perintah & Keyboard Telegram

Kirim `/start` di chat bot Anda untuk memunculkan **Reply Keyboard** dan menu **Inline Keyboard**.

| Perintah | Keterangan |
|---|---|
| `/start` / `/help` | Memunculkan Reply Keyboard bawah & menu tombol inline |
| `/scan` | Menjalankan 1 siklus screening saat itu juga |
| `/trending [N]` | Top `N` pool SOL dengan `fee/TVL 30m` tertinggi (default 5, maks 10) |
| `/kandidat [N]` | Top `N` pool SOL di rentang TVL target beserta alasan gagal `cek_pool` |
| `/cek <pool\|simbol>` | Cek detail 1 pool melalui seluruh 5 tahap filter (atau cukup tempel alamat pool/CA/URL langsung di chat) |
| `/filter` | Lihat nilai filter aktif & ubah via tombol `✏️` (Force Reply), preset, atau teks (mis. `/filter mcap 300k fee 0.3`) |
| `/filter reset` | Kembalikan seluruh filter ke nilai default `config.py` |
| `/wallet` | Buka panel pemantau wallet LP (daftar wallet, posisi terbuka, winrate, toggle notifikasi) |
| `/wallet_tambah <alamat> [label]` | Tambah alamat wallet Solana untuk dipantau (maks 20 wallet) |
| `/wallet_hapus <alamat\|label>` | Hapus wallet beserta riwayat posisinya dari pemantauan |
| `/mainAddress` (di menu `/` tampil `/mainaddress`) | Buka menu Main Wallet (Overview/PnL, Pool Aktif, Rug Check, Price Warning) |
| `/pantau` | Buka watchlist sinyal akumulasi `👀 PANTAU` & sakelar notifikasi |
| `/pantau_atur` | Atur preset (`Longgar`/`Seimbang`/`Ketat`) dan ambang filter PANTAU + lihat corong siklus terakhir |
| `/status` | Cek uptime, hasil siklus terakhir, jumlah snapshot TVL di DB, dan filter aktif |
| `/ping` | Tes koneksi & latensi (ms) ke Meteora, Jupiter, RugCheck, dan Telegram |

---

## Ambang Filter Default (`config.py`)

| Parameter | Nilai Default | Kunci `/filter` |
|---|---|---|
| TVL Pool | `$10.000` – `$40.000` | `tvl_min`, `tvl_max` |
| Market Cap Token | `>= $300.000` | `mcap_min` / `mcap` |
| Fee/TVL 30 menit | `>= 1.0%` | `fee` |
| Volume 24 jam | `>= 2.5x` TVL | `vol` |
| Umur Pool | `0.5` – `400` jam | `umur_min`, `umur_max` |
| Bin Step | `80` – `400` | `bin_min`, `bin_max` |
| Penurunan TVL (6j) | `<= 45%` | `tvl_turun` |
| Perubahan Harga 1j / 24j | `<= +13.5%` / `<= +200%` | `harga_1j`, `harga_24j` |
| Skor RugCheck | `< 50` | `skor_rug` |
| Top 10 / Dev / Insider | `<= 30%` / `<= 10%` / `<= 25%` | `top10`, `dev`, `insider` |

---

## Riwayat Update

### Sinyal `👀 PANTAU` (Indikasi Akumulasi)
- Menambahkan deteksi proksi akumulasi (`checks.cek_pantau`, `checks.vol_jendela`, `checks.cek_dasar`) pada pipeline yang sama tanpa fetch daftar pool baru.
- Menambahkan snapshot `snap_token` & `snap_vol` serta watchlist `pantau` di `db.py`.
- Menambahkan panel `/pantau` dan pengaturan interaktif `/pantau_atur` (preset, `➖`/`➕`, ketik angka via Force Reply, serta corong siklus terakhir).

### `v0.2.0` — Pemantau Wallet LP Meteora DLMM
- Menambahkan [wallet.py](wallet.py) dan panel `/wallet` (`/wallet_tambah`, `/wallet_hapus`, tombol inline `👛 Wallet`) untuk memantau hingga 20 wallet Solana publik (read-only).
- Menampilkan daftar posisi terbuka (TVL, saldo USD, fee belum diklaim, PnL, status keluar rentang) dan winrate per pool tertutup 90 hari.
- Polling posisi baru tiap 300 detik (`siklus_wallet`) dengan baseline awal saat tambah wallet, sakelar `🔔 Notifikasi: ON/OFF`, proteksi gagal API/halaman terpotong, serta cache TTL di `net.py`.
- Menambahkan dukungan `parse_mode="HTML"`, pembatasan akses `TELEGRAM_ALLOWED_IDS` di `notify.py`, `selang()` agar tombol tetap responsif saat siklus berjalan, serta unit test lengkap di `tests/test_wallet.py`.

### Update Sebelumnya (`v0.1.x`)
- **Force Reply `/filter` & Cek Langsung:** tombol edit `✏️` sejajar di `/filter` dengan validasi batas wajar & pasangan min/max sebelum tersimpan ke `bot.db`; tempel alamat pool, CA token, atau link URL langsung di chat untuk menjalankan `/cek` tanpa mengetik perintah.
- **Pembeda Sinyal & Kandidat Berpotensi:** push Telegram dibedakan antara `🚨 SINYAL LP [TERVALIDASI]` dan `⚠️ KANDIDAT BERPOTENSI (BELUM TERVALIDASI)` dengan deduplikasi terpisah di `bot.db`.
- **Rilis Awal (`v0.1.0`):** screening otomatis pool Meteora DLMM pasangan SOL (termasuk filter `MCap >= $300k`), filter dinamis `/filter`, serta Reply & Inline Keyboard Telegram.

---

## Pengujian Lokal

Menjalankan seluruh unit test (data tiruan, tanpa internet):
```zsh
.venv/bin/python -m unittest discover -s tests -v
```

---

## Disclaimer

Sinyal dari bot ini hanyalah hasil penyaringan otomatis berdasarkan metrik on-chain dan API publik, **bukan saran finansial**. Selalu lakukan verifikasi manual sebelum menyediakan likuiditas (LP).
