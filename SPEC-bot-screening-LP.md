# Spesifikasi: Bot Screening LP Meteora DLMM

File ini adalah batasan kerja untuk siapa pun (manusia atau AI) yang menulis kode bot ini.

## 1. Tujuan

Mencari pool meme coin berpasangan SOL yang layak dijadikan LP, lalu mengirim notifikasi Telegram. **Hanya itu.**

## 2. Aturan kode

- Tulis hanya yang diperlukan oleh bagian 4 sampai 8. Jika tidak tertulis di sini, jangan dibuat.
- Satu fungsi untuk satu tugas. Tanpa class, kecuali benar-benar perlu.
- Jangan membuat abstraksi untuk kebutuhan "nanti".
- Dependency maksimal: `requests` dan `python-dotenv`. Sisanya pakai pustaka bawaan (`sqlite3`, `time`, `logging`).
- Semua angka ambang ada di `config.py`, tidak ditulis langsung di logika.
- Komentar hanya untuk hal yang tidak jelas dari kodenya.
- Jangan mengarang nama field API. Cek dengan respons asli sebelum dipakai.
- Data tidak ada atau API gagal berarti pool **tidak lolos**. Jangan dianggap aman.

**Tidak boleh dibuat:** dashboard atau web UI, auto open/close posisi, private key, swap, backtest, machine learning, ORM, Docker, multi-chain, DEX selain Meteora DLMM.

## 3. Struktur file

```
config.py    # ambang dan interval
main.py         # loop utama dan UI Telegram
wallet.py       # pemantau posisi & winrate wallet Meteora DLMM (read-only)
main_wallet.py  # fitur Main Wallet terpisah: overview, monitoring harga SOL, RugCheck manual & otomatis
meteora.py   # ambil pool
checks.py    # semua filter
jupiter.py   # ambil data harga token
rugcheck.py  # ambil laporan keamanan
net.py       # request dengan timeout, rate limit, dan cache ttl
db.py        # snapshot TVL, riwayat notifikasi, filter, wallet, wallet_pos
notify.py    # kirim & terima interaksi Telegram
.env         # token bot, chat id, API key Jupiter, allowed user IDs
```

## 4. Filter pool (Meteora, dijalankan pertama)

Sumber: `GET https://dlmm.datapi.meteora.ag/pools`

| Kriteria | Syarat |
|---|---|
| Quote | SOL (cocokkan alamat mint `So11111111111111111111111111111111111111112`, bukan nama) |
| TVL | $10.000 sampai $40.000 |
| Market Cap | minimal $300.000 |
| Fee/TVL 30 menit | minimal 1,0% |
| Volume 24 jam | minimal 2,5 x TVL |
| Umur pool | 0,5 sampai 400 jam |
| Bin step | 80 sampai 400 |

## 5. TVL stabil (database)

- Simpan `(pool, waktu, tvl)` setiap siklus untuk pool yang TVL-nya $5.000 ke atas, supaya penurunan tetap terlihat.
- Penurunan = (TVL tertinggi 6 jam terakhir - TVL sekarang) / TVL tertinggi. Maksimal 45%.
- Jika data belum 6 jam, pakai data yang ada dan tandai "riwayat TVL belum lengkap" di notifikasi.
- Hapus data yang lebih tua dari 24 jam.

## 6. Filter token (hanya untuk pool yang lolos bagian 4 dan 5)

| Kriteria | Syarat | Sumber |
|---|---|---|
| Harga 1 jam | perubahan ≤ +13,5% | Jupiter |
| Harga 24 jam | perubahan ≤ +200% | Jupiter |
| Anti PvP | jika simbol sama tetapi mint beda, hanya token dengan TVL terbesar | Meteora, semua pool SOL dengan simbol itu |
| Mint & freeze authority | keduanya mati | RugCheck |
| Risiko | tidak ada level `danger` | RugCheck |
| Skor | di bawah 50 | RugCheck |
| Top 10 holder | ≤ 30%, tanpa akun pool/AMM | RugCheck |
| Dev/creator | ≤ 10% | RugCheck |
| Insider/cluster | ≤ 25% supply | RugCheck |

Urutan cek: harga dulu, RugCheck terakhir. Berhenti di kriteria pertama yang gagal dan catat alasannya di log.

## 7. Bintang (tidak menggugurkan, hanya untuk urutan)

- ⭐ Harga 1 jam ≤ +5%
- ⭐ Umur token ≤ 72 jam
- ⭐ Harga 24 jam ≥ +30%

## 8. Notifikasi dan loop

- Siklus setiap 120 detik.
- Pool yang sama tidak dikirim ulang selama 6 jam.
- Isi pesan: nama, alamat pool, TVL, fee/TVL 30m, volume 24 jam, bin step, umur, perubahan harga 1j dan 24j, jumlah bintang, link pool.
- Jika satu request gagal, catat di log dan lanjutkan. Bot tidak boleh mati.
- Beri timeout 10 detik dan jeda saat terkena rate limit (HTTP 429).

## 9. Pemantau Wallet LP (Meteora DLMM, read-only)

- Menyimpan hingga 20 alamat wallet Solana publik (tanpa private key/transaksi).
- Menampilkan posisi terbuka (pool, pasangan token, TVL, saldo USD, fee belum diklaim, PnL, keluar rentang), winrate per pool tertutup (jendela 90 hari), dan link ke `app.meteora.ag/dlmm/<pool>`.
- Polling otomatis tiap 300 detik untuk mengirim notifikasi saat wallet membuka posisi di pool baru (hanya jika `notif_wallet` aktif; gagal API tidak mengubah `wallet_pos`).

## 10. Sinyal 👀 PANTAU (indikasi akumulasi, data gratis)

- Menandai pool yang lolos filter dasar (`SOL`, rentang `TVL`, `umur`, `bin step`, `is_blacklisted=false`) dengan indikasi akumulasi: harga 1j datar (`-10%` s/d `+5%`), lonjakan volume 15m (`>= 3x` rata-rata 1j sebelumnya), rasio beli/jual Jupiter (`>= 1.2x`), kenaikan holder 1j (`>= 3%`), dan keamanan RugCheck terkunci + T10 naik maks `1.0` poin.
- Catatan jujur: tanpa data wallet/smart money, ini hanya proksi dari volume, arah transaksi, dan holder.
- Butuh snapshot ~1 jam sebelum sinyal PANTAU aktif. Ambang dapat diatur dari Telegram (`/pantau_atur`), kecuali aturan keamanan RugCheck yang terkunci.

## 11. Main Wallet (terpisah dari Wallet Tracking)

- Menyimpan satu alamat wallet publik pribadi di `mw_settings` (read-only, tanpa private key/seed phrase/transaksi).
- Menampilkan Overview / PnL agregat Meteora, daftar pool aktif (`IN RANGE` / `OUT OF RANGE`), Rug Check manual per mint, riwayat 5 Rug Check terakhir, dan monitoring penurunan harga meme/SOL (`WARNING` / `CRITICAL` yang dapat diatur).
- Fail-closed saat API gagal atau data RugCheck tidak lengkap; tidak pernah mencampur data dengan tabel `wallet` / `wallet_pos`.

## 12. Selesai jika

- [ ] `python main.py --once` menampilkan pool lolos dan alasan pool yang gagal
- [ ] Satuan `fee_tvl_ratio` dan `created_at` sudah dicocokkan dengan data asli
- [ ] 3 pool hasil bot dicek manual dan angkanya sesuai
- [ ] Notifikasi Telegram terkirim tanpa duplikat
