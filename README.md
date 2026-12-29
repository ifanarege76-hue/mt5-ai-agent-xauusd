# MT5 AI Agent untuk HP Android (XAUUSD · Gemini API)

Asisten trading **XAUUSD (Gold)** berbasis **Python murni (tanpa `pip install` berat)** + **Gemini API** + **Web App Android (PWA)** yang dirancang khusus untuk pengguna **MetaTrader 5 di HP Android** dengan mode **Dry-Run & Demo** terlebih dahulu.

## Kenapa Arsitektur Ini untuk HP Android?
Aplikasi **MetaTrader 5 di HP Android** tidak menyediakan dukungan *Expert Advisor (EA)* atau API lokal. Oleh karena itu, proyek ini menggunakan arsitektur yang benar-benar bisa berjalan bersama Android:

1. **Aplikasi Mobile PWA (layar HP Android)** — Menampilkan grafik candlestick XAUUSD + EMA 20/50 + level Entry/SL/TP, tombol **Analisis AI (Gemini)**, **1-tap Salin ke MT5 Android**, manajemen posisi demo, jurnal sinyal, serta panel **Risk Control & Kill Switch**.
2. **Backend Python ringan** — Bisa langsung dijalankan di **Termux Android** atau di server/VPS kecil (nol dependensi eksternal, tidak butuh `pandas`/`numpy`).
3. **2 Pilihan Koneksi ke Akun MT5 yang Sama dengan HP Android:**
   - **Opsi A — Dry-Run / Manual Assist (paling mudah):** Analisis AI & simulasi paper trading penuh di HP, lalu tekan **Salin ke MT5** untuk tempel Entry/SL/TP ke aplikasi MT5 Android Anda.
   - **Opsi B — MetaApi Cloud (`EXECUTION_MODE=metaapi_demo`):** Order dieksekusi ke akun MT5 Demo broker Anda via cloud REST API — posisi otomatis langsung muncul di aplikasi MT5 Android Anda tanpa perlu PC menyala.
   - **Opsi C — VPS Windows + `mql5/MT5_AI_Bridge.mq5`:** EA opsional yang melakukan polling `/api/mql5/latest-signal` dari server Python ini.

## Fitur Keamanan & Manajemen Risiko
- Default **`EXECUTION_MODE=dry_run`** (tidak pernah membuka order live tanpa konfigurasi eksplisit).
- **SL & TP wajib valid** (`BUY`: SL < Entry < TP, `SELL`: TP < Entry < SL).
- **Kalkulasi lot XAUUSD otomatis** berdasarkan `% Risiko / Trade` dari saldo (`1.00 lot = 100 oz`, `$1` gerak harga = `$100/lot`).
- **Batas rugi harian (`max_daily_loss_percent`)**, **maks. posisi terbuka**, **cooldown antar trade**, **min. Risk/Reward**, **min. confidence AI**, dan **Kill Switch** 1 ketuk.
- Jika `GEMINI_API_KEY` belum diisi, agent otomatis memakai **Fallback Teknikal Lokal** dan menandainya secara transparan di layar.

## Cara Menjalankan di HP Android (Termux)

1. Install **Termux** (disarankan dari F-Droid).
2. Jalankan perintah berikut:
   ```bash
   pkg update && pkg install -y python
   cd mt5-ai-agent
   cp .env.example .env
   ```
3. *(Opsional namun disarankan)* Edit `.env` untuk mengisi `GEMINI_API_KEY` (dapatkan dari Google AI Studio):
   ```bash
   nano .env
   ```
4. Jalankan server:
   ```bash
   python3 -m backend.server
   ```
5. Buka **Chrome Android** ke `http://127.0.0.1:8080`.
6. Ketuk menu **⋮ → Tambahkan ke layar utama (Add to Home Screen)** agar terasa seperti aplikasi Android native!

## Struktur Proyek
```text
mt5-ai-agent/
├── backend/
│   ├── config.py          # Loader .env & konfigurasi aman
│   ├── indicators.py      # EMA 20/50/200, RSI 14, ATR 14, MACD, S/R, sesi pasar
│   ├── market_data.py     # Mock, Yahoo Finance (GC=F), TwelveData, MetaApi
│   ├── gemini_agent.py    # Gemini REST API JSON schema + fallback teknikal
│   ├── risk_manager.py    # Lot sizing XAUUSD & semua guard risiko
│   ├── executor.py        # Dry-Run paper trading + MetaApi MT5 Demo executor
│   ├── storage.py         # Database SQLite sinyal, posisi, jurnal & setting
│   └── server.py          # HTTP API + server statis PWA
├── frontend/              # Antarmuka mobile-first Android PWA (Chart/Posisi/Jurnal/Atur)
├── mql5/
│   └── MT5_AI_Bridge.mq5  # EA opsional untuk VPS Windows/MT5 Desktop
└── tests/
    └── test_agent.py      # Unit test
```

## Menjalankan Unit Test
```bash
python3 -m unittest tests/test_agent.py -v
```

> **Peringatan risiko:** Perangkat lunak ini dibuat untuk edukasi, analisis, dan pengujian akun **Demo**. Trading XAUUSD dengan leverage berisiko tinggi — selalu uji secara menyeluruh di mode *dry-run*/demo terlebih dahulu.
