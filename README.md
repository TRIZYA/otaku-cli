# OtakuCli

Nonton anime subtitle Indonesia dari terminal, mirip [ani-cli](https://github.com/pystardust/ani-cli), dengan sumber dari Otakudesu.

Alur: **cari anime → pilih judul → pilih episode → pilih kualitas/mirror → putar**.

## Disclaimer

Proyek ini dibuat **hanya untuk pembelajaran** (belajar web scraping, otomasi CLI, dan pemrosesan data). Untuk menonton anime, **disarankan menonton lewat situs atau layanan resminya** agar mendukung kreator dan industri anime. Pengembang tidak menyimpan atau menyediakan konten apa pun; seluruh konten berasal dari situs pihak ketiga dan menjadi tanggung jawab penggunanya.

## Kebutuhan

| Kebutuhan | Fungsi |
|---|---|
| Python 3.8+ | menjalankan skrip |
| `requests`, `beautifulsoup4` | scraping (dipasang lewat `requirements.txt`) |
| [`fzf`](https://github.com/junegunn/fzf) | menu pilihan interaktif |
| [`mpv`](https://mpv.io) | pemutar video (di Termux: aplikasi mpv-android atau VLC) |
| [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) (opsional) | cadangan untuk mirror yang didukung yt-dlp |

## Instalasi

Pilih sistem operasimu, lalu lanjut ke [langkah bersama](#langkah-bersama-semua-os).

### Linux

**Arch / Manjaro / EndeavourOS**

```bash
sudo pacman -S python fzf mpv yt-dlp
```

**Debian / Ubuntu / Linux Mint / Kali**

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip fzf mpv yt-dlp
```

**Fedora**

```bash
sudo dnf install python3 python3-pip fzf mpv yt-dlp
```

> mpv di Fedora kadang butuh repositori RPM Fusion: <https://rpmfusion.org>

**openSUSE**

```bash
sudo zypper install python3 python3-pip fzf mpv yt-dlp
```

**Alpine**

```bash
sudo apk add python3 py3-pip fzf mpv yt-dlp
```

### macOS

Pakai [Homebrew](https://brew.sh):

```bash
brew install python fzf mpv yt-dlp
```

### Windows (PowerShell)

Gunakan **Windows Terminal** + **PowerShell** (bukan `cmd` lama) agar tampilan banner dan warna benar.

**Opsi A: Scoop (disarankan, satu perintah untuk semuanya)**

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
irm get.scoop.sh | iex
scoop install python fzf mpv yt-dlp
```

**Opsi B: Winget + Scoop**

```powershell
winget install Python.Python.3.12
winget install junegunn.fzf
scoop install mpv yt-dlp
```

**Opsi C: Chocolatey** (PowerShell sebagai Administrator)

```powershell
choco install python fzf mpv yt-dlp
```

Tutup lalu buka ulang PowerShell setelah instalasi supaya `PATH` diperbarui. Cek dengan `python --version`, `fzf --version`, dan `mpv --version`.

### Windows (WSL)

Buka distro WSL (misalnya Ubuntu), lalu ikuti langkah **Debian / Ubuntu** di atas. Jendela mpv butuh **WSLg** (Windows 11 atau Windows 10 terbaru). Kalau tidak ada, pakai instalasi Windows native.

### Android (Termux)

Pasang Termux dari [F-Droid](https://f-droid.org/packages/com.termux/) (versi Play Store sudah usang), lalu:

```bash
pkg update && pkg upgrade
pkg install python fzf git
```

Pasang pemutar sebagai aplikasi Android (salah satu):

- [mpv-android](https://f-droid.org/packages/is.xyz.mpv/) (default)
- [VLC](https://f-droid.org/packages/org.videolan.vlc/)

Di Termux, skrip otomatis membuka video lewat aplikasi pemutar tersebut. Untuk memakai VLC:

```bash
export OTAKU_PLAYER=vlc
```

Untuk memakai mpv CLI di dalam Termux (jarang berguna karena tidak ada layar): `export OTAKU_PLAYER=mpv`.

> Keterbatasan: aplikasi pemutar tidak menerima header `Referer` dari skrip. Mirror yang memerlukannya (misalnya sebagian stream HLS) bisa gagal diputar di Termux. Mirror Blogger/Ondesu tidak butuh referer.

### Langkah bersama (semua OS)

**1. Unduh proyek**

```bash
git clone https://github.com/TRIZYA/otaku-cli.git
cd otaku-cli
```

Tanpa git, taruh `otaku-cli.py` dan `requirements.txt` dalam satu folder lalu masuk ke folder itu.

**2. Pasang dependensi Python**

Linux / macOS (virtual environment, wajib di Arch dan distro lain yang menolak `pip install` ke sistem):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> Kalau muncul error *running scripts is disabled*, jalankan sekali: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Termux (tanpa venv):

```bash
pip install -r requirements.txt
```

Alternatif di Arch tanpa venv: `sudo pacman -S python-requests python-beautifulsoup4`.

**3. Jalankan**

```bash
python3 otaku-cli.py            # Windows: python otaku-cli.py
python3 otaku-cli.py yani neko  # langsung dengan kata kunci
```

## Membuat perintah `otaku-cli`

Ganti `/path/ke/otaku-cli` dengan lokasi proyekmu. Jika tidak memakai venv, ganti `.venv/bin/python` dengan `python3`.

**zsh** (`~/.zshrc`)

```bash
echo 'alias otaku-cli="/path/ke/otaku-cli/.venv/bin/python /path/ke/otaku-cli/otaku-cli.py"' >> ~/.zshrc
source ~/.zshrc
```

**bash** (`~/.bashrc`, termasuk Termux)

```bash
echo 'alias otaku-cli="python3 /path/ke/otaku-cli/otaku-cli.py"' >> ~/.bashrc
source ~/.bashrc
```

**fish**

```fish
alias --save otaku-cli="/path/ke/otaku-cli/.venv/bin/python /path/ke/otaku-cli/otaku-cli.py"
```

**PowerShell**

```powershell
if (!(Test-Path $PROFILE)) { New-Item -Path $PROFILE -ItemType File -Force }
notepad $PROFILE
```

Tambahkan baris ini di file yang terbuka, simpan, lalu buka ulang PowerShell:

```powershell
function otaku-cli { & "C:\path\ke\otaku-cli\.venv\Scripts\python.exe" "C:\path\ke\otaku-cli\otaku-cli.py" @args }
```

Setelah itu cukup ketik:

```bash
otaku-cli
otaku-cli yani neko
```

## Cara pakai

1. Ketik judul anime, lalu pilih hasilnya di fzf.
2. Pilih episode.
3. Pilih kualitas dan mirror (diurutkan dari kualitas tertinggi).
4. Video diputar. Setelah ditutup, menu kontrol muncul:

| Tombol | Fungsi |
|---|---|
| `n` | episode berikutnya |
| `p` | episode sebelumnya |
| `r` | putar ulang (bisa pilih mirror lain) |
| `e` | kembali ke daftar episode |
| `b` | kembali ke daftar hasil pencarian |
| `s` | cari anime lain |
| `q` | keluar |

Di menu fzf, **ESC** mundur satu tingkat. Di prompt pencarian, kosongkan input lalu Enter untuk keluar.

## Mirror yang didukung

Status ini berdasarkan percobaan selama pengembangan dan bisa berubah kapan saja:

| Mirror | Status |
|---|---|
| Blogger / Ondesu (googlevideo) | didukung lewat RPC Blogger |
| Vidhide / odvidhide | **belum didukung**: player-nya terenkripsi dan memeriksa klien non-browser |
| Filedon, archive.org | didukung bila halaman embed memuat link video |
| Mega | **tidak didukung** (dekripsi dilakukan di browser) |

Kalau satu mirror gagal, tekan `r` lalu pilih mirror lain.

## Pemecahan masalah

Jalankan dengan mode debug untuk melihat langkah yang gagal. File embed yang diunduh disimpan di folder sementara sistem (`/tmp` di Linux/macOS/Termux, `%TEMP%` di Windows).

```bash
DEBUG=1 python3 otaku-cli.py          # Linux / macOS / Termux
```

```powershell
$env:DEBUG = 1; python otaku-cli.py   # PowerShell
```

| Gejala | Kemungkinan penyebab dan solusi |
|---|---|
| `belum terpasang: fzf, mpv` | pasang lewat package manager (bagian Instalasi) |
| `ModuleNotFoundError: requests` | dependensi belum terpasang, atau venv belum aktif |
| `python` / `pip` tidak dikenali di Windows | buka ulang PowerShell setelah instalasi, atau centang "Add to PATH" saat memasang Python |
| Banner berantakan di Windows | pakai Windows Terminal + PowerShell, bukan `cmd` lama |
| Video tidak terbuka di Termux | pastikan mpv-android/VLC terpasang dan sudah pernah dibuka sekali; coba `OTAKU_PLAYER=vlc` |
| `anime tidak ditemukan` atau daftar kosong | domain atau selector CSS berubah; ubah `BASE` di `otaku-cli.py` dan cek struktur HTML situs |
| `403` dari `googlevideo` di mpv | link terikat ke IP; cek baris `[probe]` di mode debug, dan coba matikan IPv6 sementara |
| Gagal mengambil stream di semua mirror | nilai `ACTION_NONCE` / `ACTION_EMBED` mungkin sudah berganti; ambil yang baru dari DevTools → Network → Fetch/XHR saat klik mirror |
| Cloudflare / 403 saat scraping | coba `pip install cloudscraper` dan ganti `requests.Session()` dengan `cloudscraper.create_scraper()` |

Situs sumber sering berubah, jadi skrip ini bisa berhenti bekerja sewaktu-waktu dan perlu penyesuaian selector.