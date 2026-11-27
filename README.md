# QR Opener

Aplikasi desktop Windows kecil (`qr_screenshot_opener.pyw`, berjalan tanpa console) yang membantu alur kerja operator **SIAK Terpusat-Client**: membaca QR dari layar atau clipboard, membuka tautannya di browser, mengambil PIN 6 digit, lalu mengisi form PIN dan CAPTCHA, sambil mencatat setiap proses ke Google Spreadsheet.

Semua pengenalan gambar (QR, OCR, CAPTCHA) dilakukan **secara lokal**, tanpa API OCR/AI eksternal. Satu-satunya panggilan keluar adalah pengiriman baris log ke Google Apps Script (opsional, lihat [Penyimpanan ke Spreadsheet](#penyimpanan-ke-spreadsheet)).

## Fitur

- **Deteksi QR** dari seluruh layar (semua monitor) atau gambar di clipboard. Memakai `zxing-cpp` dan detektor QR OpenCV dengan beberapa varian gambar (padding, threshold Otsu, skala 0,5x dan 2x) supaya QR yang kecil atau tidak jelas tetap terbaca.
- **Buka URL otomatis** dari isi QR. QR berisi teks biasa ditampilkan di dialog dan disalin ke clipboard.
- **OCR PIN** dengan RapidOCR: mencari pola `PIN` diikuti 6 digit. Opsional menerima 6 digit tanpa label bila hanya ada satu kandidat di layar.
- **Salin teks SIAK** (Ctrl+A, Ctrl+C) untuk mengambil NIK, nama, dan PIN langsung dari teks, lebih akurat daripada OCR. Hanya dijalankan bila jendela aktif adalah `SIAKTerpusat-Client*.exe` (atau proses tambahan yang Anda daftarkan di konfigurasi).
- **Deteksi PIN lama**: PIN yang sama dengan QR sebelumnya dalam 24 jam dianggap basi dan diabaikan.
- **Isi form lewat browser terkontrol** (Chromium/Edge/Chrome/Brave, via Chrome DevTools Protocol): mengisi kolom `#PIN` dan kolom CAPTCHA, lalu opsional menekan Enter.
- **CAPTCHA**:
  - *Manual* (bawaan): dialog muncul menampilkan gambar CAPTCHA dengan zoom, Anda mengetik jawabannya.
  - *Otomatis (OCR)*: beberapa varian gambar dibaca lalu divoting. Hasilnya tetap ditampilkan untuk dikonfirmasi bila hasil baca meragukan. Jika gagal, otomatis kembali ke dialog manual.
  - Bila CAPTCHA berganti saat Anda mengisi, gambar diambil ulang.
- **Pencatatan ke Google Spreadsheet** (tanggal, jam mulai/selesai, NIK, nama, PIN, IP lokal, keterangan). Scan berulang untuk data yang sama memperbarui baris yang ada.
- **Ikon system tray**, hotkey global, jendela selalu di atas, dan satu instans saja.

## Persyaratan

- Windows (memakai `ctypes.windll`, `SendInput`, dan registry Windows)
- Python 3.9 atau lebih baru
- Browser berbasis Chromium sebagai browser default, agar fitur isi form otomatis bekerja. Untuk browser lain, tautan dibuka biasa dan PIN diketik lewat simulasi keyboard.

## Instalasi

```bash
python -m pip install opencv-python pillow rapidocr onnxruntime zxing-cpp websocket-client pystray
```

| Pustaka | Fungsi |
|---|---|
| `opencv-python`, `pillow` | Pemrosesan gambar dan detektor QR |
| `rapidocr`, `onnxruntime` | OCR lokal untuk PIN, NIK, nama, dan CAPTCHA |
| `zxing-cpp` | Pembaca QR utama (lebih andal dari OpenCV) |
| `websocket-client` | Kendali browser via DevTools Protocol |
| `pystray` | Ikon system tray (opsional) |

Bila ada pustaka wajib yang belum terpasang, program menampilkan pesan berisi perintah instalasi.

## Menjalankan

Klik dua kali `qr_screenshot_opener.pyw`, atau:

```bash
pythonw qr_screenshot_opener.pyw
```

Jendela kecil muncul di pojok kanan bawah layar dan program memantau clipboard setiap 0,5 detik.

> Kolom **Ket** (keterangan) **wajib diisi** sebelum tombol aksi aktif. Isinya ikut tercatat di spreadsheet.

## Cara pakai

1. Isi kolom **Ket**.
2. Ambil screenshot yang memuat QR (clipboard dipantau otomatis), atau tekan **Layar** / `Ctrl+Alt+Q` untuk memindai seluruh layar.
3. Program membaca QR, menyalin teks SIAK, mencari PIN, lalu membuka tautan di browser terkontrol.
4. PIN terisi otomatis. Isi CAPTCHA di dialog yang muncul (atau biarkan OCR membacanya jika diaktifkan).
5. Hasilnya dicatat ke spreadsheet bila opsi simpan aktif.

### Tombol

| Tombol | Fungsi |
|---|---|
| Layar | Pindai QR di seluruh layar (`Ctrl+Alt+Q`) |
| Clip | Pindai gambar yang ada di clipboard |
| Cari | Cari PIN di layar dengan OCR |
| Ketik | Ketik PIN ke jendela aktif setelah 3 detik |
| Jeda / Lanjut | Hentikan atau lanjutkan pemantauan clipboard |
| ⚙ | Tampilkan opsi |
| − | Sembunyikan jendela (`Ctrl+Alt+H`) |
| ✕ | Keluar |

### Opsi (⚙)

| Opsi | Bawaan |
|---|---|
| Ketik PIN otomatis di browser | Aktif |
| Tekan Enter setelah PIN | Mati |
| Terima 6 digit tanpa label PIN | Mati |
| Simpan ke Spreadsheet | Aktif |
| Salin teks SIAK dulu (Ctrl+A, Ctrl+C) | Aktif |
| Isi form + captcha (browser terkontrol) | Aktif |
| Baca CAPTCHA otomatis (OCR, tanpa API) | Mati |
| Jeda sebelum ketik (detik) | 4 |

Tombol **Update program** menjalankan `update.bat` di folder yang sama (jika ada), lalu menutup program.

## Konfigurasi

File `qr_opener_config.json` dibuat otomatis di folder skrip pada saat pertama dijalankan.

| Kunci | Keterangan |
|---|---|
| `sheet_url` | URL Google Apps Script web app untuk pencatatan |
| `token` | Token rahasia yang dikirim bersama setiap data |
| `keterangan` | Isi kolom Ket terakhir |
| `ingat_keterangan` | `true` agar Ket diingat saat program dibuka lagi |
| `captcha_selector` | Selector CSS gambar CAPTCHA (bawaan `img.captchaImage`) |
| `copy_proses_tambahan` | Daftar nama proses `.exe` tambahan yang boleh disalin teksnya |
| `auto_captcha` | Aktifkan pembacaan CAPTCHA otomatis |
| `captcha_min_agree` | Jumlah kandidat OCR yang harus sepakat (bawaan 2) |
| `captcha_charset` | `alnum`, `digits`, atau `letters` |
| `captcha_case` | `""`, `upper`, atau `lower` |
| `captcha_len` | Panjang CAPTCHA tetap (4/5/6), `0` = bebas |
| `scan_tanggal`, `scan_jumlah` | Penghitung scan harian (dikelola otomatis) |

## Penyimpanan ke Spreadsheet

Bila **Simpan ke Spreadsheet** aktif dan `sheet_url` terisi, tiap proses mengirim data berikut lewat HTTP POST (JSON) ke Google Apps Script:

`tanggal`, `jam_mulai`, `jam_selesai`, `nik`, `nama`, `pin`, `ip`, `keterangan`, beserta `token`.

Skrip Apps Script di sisi Anda bertugas memeriksa token, menambah baris, atau memperbarui baris yang sudah ada, lalu mengembalikan JSON `{"ok": true, "no": ..., "scan": ..., "updated": ...}`.

## File yang dihasilkan

Semua file dibuat di folder yang sama dengan skrip:

| File | Isi |
|---|---|
| `qr_opener.log` | Log aktivitas dan error |
| `qr_opener_config.json` | Konfigurasi |
| `browser_profile/` | Profil browser terkontrol (port debug `9222`) |
| `captcha_last.png` | Gambar CAPTCHA terakhir |
| `halaman_debug.png`, `diagnosa_captcha.txt` | Dibuat saat gambar CAPTCHA tidak ditemukan, untuk diagnosa |

## Data dan privasi

Program ini memproses data pribadi (NIK, nama, PIN) dan mengirimkannya ke spreadsheet. Beberapa hal yang perlu diperhatikan:

- Gunakan hanya oleh pihak yang berwenang dan sesuai ketentuan instansi.
- Batasi akses ke spreadsheet tujuan, serta ke `qr_opener.log`, `captcha_last.png`, dan `halaman_debug.png` karena bisa memuat data sensitif.
- Jangan membagikan folder ini apa adanya. `qr_opener_config.json` berisi URL dan token.
- Matikan **Simpan ke Spreadsheet** bila pencatatan tidak diperlukan.

## Pemecahan masalah

| Masalah | Solusi |
|---|---|
| "QR Opener sudah berjalan" | Akhiri proses lama di Task Manager (program memakai port lokal `48653` sebagai kunci instans tunggal) |
| Tombol tidak bisa diklik | Isi kolom **Ket** terlebih dahulu |
| "OCR belum terpasang" | Pasang `rapidocr` dan `onnxruntime`. Pembacaan QR tetap berjalan tanpa OCR |
| Hotkey `Ctrl+Alt+Q` tidak bekerja | Kombinasi itu mungkin dipakai aplikasi lain. Cek `qr_opener.log` |
| Gambar CAPTCHA tidak ketemu | Sesuaikan `captcha_selector`, lalu lihat `diagnosa_captcha.txt` dan `halaman_debug.png` |
| Form tidak terisi otomatis | Pastikan browser default berbasis Chromium dan opsi "Isi form + captcha" aktif |
| Masalah lain | Buka `qr_opener.log` |
<img width="340" height="132" alt="image" src="https://github.com/user-attachments/assets/c7b50dc7-2827-4d6a-a2c8-0bc7763cda35" /> <img width="337" height="365" alt="image" src="https://github.com/user-attachments/assets/76cb5d54-de2d-41fc-bb7c-01b492576a41" />

