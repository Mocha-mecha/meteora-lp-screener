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
- **Kontrol Telegram Lengkap:**
  - **Reply Keyboard** persisten dan **Inline Keyboard** interaktif.
  - Ubah ambang filter langsung dari Telegram (`/filter`) tanpa mengedit kode; tersimpan permanen di `bot.db`.
  - Cek manual 1 pool (`/cek`), lihat daftar pool aktif (`/trending`, `/kandidat`), tes koneksi & latensi API (`/ping`), dan pemicu scan manual (`/scan`).

---

## Struktur Proyek

| File | Fungsi |
|---|---|
| `main.py` | Loop utama screening, format pesan sinyal, dan handler perintah/keyboard Telegram |
| `config.py` | Nilai default ambang filter, interval, dan definisi kunci `/filter` |
| `meteora.py` | Pengambilan data pool & pencarian simbol dari Meteora DLMM API |
| `checks.py` | Seluruh fungsi logika filter pool, TVL stabil, harga, anti-PvP, RugCheck, dan bintang |
| `jupiter.py` | Pengambilan data harga & umur token dari Jupiter API |
| `rugcheck.py` | Pengambilan laporan keamanan token dari RugCheck API |
| `position_monitor.py` | Monitor posisi DLMM wallet, PnL SOL/USD, fee, range, drawdown meme/SOL, dan sinyal perilaku pool |
| `net.py` | HTTP client (`requests.Session`), retry/rate-limit handling, dan cek latensi |
| `db.py` | Penyimpanan SQLite (`bot.db`) untuk snapshot TVL, riwayat notifikasi, dan override filter |
| `notify.py` | Integrasi Telegram Bot API (`sendMessage`, `editMessageText`, `getUpdates`, `setMyCommands`) |
| `diagnosa.py` | Skrip pemeriksaan koneksi API, kecocokan satuan data, dan breakdown tahap filter |
| `.env.example` | Template variabel environment rahasia |
| `requirements.txt` | Daftar dependensi Python (`requests`, `python-dotenv`) |
| `SPEC-bot-screening-LP.md` | Spesifikasi dasar kebutuhan bot |
| `ARSITEKTUR-bot-screening-LP.md` | Rancangan arsitektur dan kontrak antar modul |

---

## Persyaratan & Instalasi

1. Pastikan **Python 3.10+** sudah terpasang.
2. Clone repository dan masuk ke direktori proyek:
   ```zsh
   git clone (https://github.com/Mocha-mecha/meteora-lp-screener.git)
   cd bot-lp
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
   ```
   - **`TELEGRAM_TOKEN`**: token bot lengkap dari `@BotFather` (format `<id_bot>:<token>`).
   - **`TELEGRAM_CHAT_ID`**: User ID Telegram Anda (cek lewat `@userinfobot`) atau ID grup/channel tujuan. Jangan lupa kirim `/start` ke bot Anda terlebih dahulu.
   - **`JUPITER_API_KEY`**: opsional, isi jika terkena pembatasan rate limit atau `HTTP 401` dari Jupiter API.

> **Keamanan:** File `.env`, `bot.db`, `bot.log`, `.venv/`, dan `__pycache__/` sudah otomatis dikecualikan di `.gitignore` agar token, chat ID, dan log lokal Anda tidak ikut terpublikasi ke GitHub.

---

## LP Position & Slow-Rug Monitor (opsional)

Fitur ini memantau posisi DLMM yang dimiliki wallet publik Anda. Monitor bersifat **read-only**: tidak meminta private key/seed phrase dan tidak melakukan transaksi.

1. Tambahkan wallet address publik ke `.env`:
   ```env
   WALLET_ADDRESS=AlamatWalletSolanaAnda
   ```
2. Restart bot. Jika `WALLET_ADDRESS` kosong, fitur ini nonaktif dan screening lama tetap berjalan.
3. Ketik `/positions` di Telegram untuk melihat posisi terbuka, PnL SOL/USD, fee yang belum diklaim dan fee all-time, range, serta status in-range.
4. Monitor otomatis berjalan terpisah setiap 300 detik.

Ambang awal di `config.py`:
- Meme/SOL turun 30%: WARNING.
- Meme/SOL turun 50%: CRITICAL.
- TVL (dinormalisasi ke SOL) turun 30% dari puncak 6 jam.
- Cadangan SOL turun 35% dari puncak 6 jam.
- Rasio volume/TVL atau fee/TVL turun menjadi 25% dari snapshot tertinggi.
- Cooldown peringatan perilaku: 30 menit.

**Catatan baseline:** jika posisi sudah terbuka sebelum monitor pertama kali diaktifkan, baseline harga adalah harga saat pertama kali terdeteksi, bukan harga entry historis. Drawdown 30%/50% berlaku terhadap baseline tersebut. Pastikan bot sudah mengamati posisi sebelum mengandalkan ambang ini.

**Interpretasi risiko:** TVL dan cadangan SOL dapat berubah karena swap, pergerakan harga, serta komposisi bin; bukan bukti tunggal liquidity withdrawal atau rug pull. Peringatan ini adalah indikator untuk pemeriksaan manual. Data creator/insider hanya dapat dipakai jika tersedia dan tervalidasi; monitor ini belum melacak transfer antar-wallet atau membuktikan hubungan wallet.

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
| `/cek <pool\|simbol>` | Cek detail 1 pool melalui seluruh 5 tahap filter |
| `/filter` | Lihat nilai filter aktif & ubah via tombol preset atau teks (mis. `/filter mcap 300k fee 0.3`) |
| `/filter reset` | Kembalikan seluruh filter ke nilai default `config.py` |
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

## Disclaimer

Sinyal dari bot ini hanyalah hasil penyaringan otomatis berdasarkan metrik on-chain dan API publik, **bukan saran finansial**. Selalu lakukan verifikasi manual sebelum menyediakan likuiditas (LP).
