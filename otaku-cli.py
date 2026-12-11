#!/usr/bin/env python3
"""otaku-cli: mirip ani-cli, tapi scraping dari otakudesu.

Dependensi: requests, beautifulsoup4, fzf, mpv
Debug     : DEBUG=1 python3 otaku-cli.py
"""
import atexit
import base64
import html as htmlmod
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# Windows: aktifkan ANSI escape (terminal lama) dan paksa UTF-8 supaya simbol tampil benar
if os.name == "nt":
    os.system("")
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEBUG = bool(os.environ.get("DEBUG"))
IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "")
# Player: mpv (default), mpv-android / vlc (Termux). Bisa diubah lewat env OTAKU_PLAYER.
PLAYER = os.environ.get("OTAKU_PLAYER") or ("mpv-android" if IS_TERMUX else "mpv")
TMP = tempfile.gettempdir()


def tmp(name):
    return os.path.join(TMP, name)


def save_debug(path, content):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        print(f"  [debug] gagal menulis {path}: {e}")


BASE = "https://otakudesu.blog"  # ganti jika domain berubah
AJAX = f"{BASE}/wp-admin/admin-ajax.php"
# Nilai action ini bisa berubah. Cek di DevTools > Network > Fetch/XHR saat klik mirror.
ACTION_NONCE = "aa1208d27f29ca340c92c66d1926f13f"
ACTION_EMBED = "2a3505c93b0035d3f455df82bf976b84"

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/126.0"}
sess = requests.Session()
sess.headers.update(UA)

VIDEO_RE = re.compile(
    r'https?://[^"\'\s<>\\]+?\.(?:mp4|m3u8|webm|mkv)[^"\'\s<>\\]*', re.I
)


# ---------------------------------------------------------------- util
def get_soup(url):
    r = sess.get(url, timeout=15)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def pick(items, prompt):
    """items = [(label, value)]; pilih lewat fzf, return value (None jika batal)."""
    if not items:
        return None
    inp = "\n".join(f"{i}\t{label}" for i, (label, _) in enumerate(items))
    p = subprocess.run(
        ["fzf", "--delimiter=\t", "--with-nth=2", "--prompt", f"{prompt}> "],
        input=inp, encoding="utf-8", capture_output=True,
    )
    if p.returncode != 0:
        return None
    return items[int(p.stdout.split("\t")[0])][1]


# ---------------------------------------------------------------- scraping
def search(query):
    soup = get_soup(f"{BASE}/?s={quote(query)}&post_type=anime")
    return [(a.get_text(strip=True), a["href"])
            for a in soup.select("ul.chivsrc li h2 a")]


def episodes(anime_url):
    soup = get_soup(anime_url)
    eps = [(a.get_text(strip=True), a["href"])
           for a in soup.select("div.episodelist ul li span a")
           if "episode" in a.get_text().lower()]
    return eps[::-1]  # urut dari episode 1


def ajax(data, referer):
    r = sess.post(
        AJAX, data=data, timeout=15,
        headers={"Referer": referer, "X-Requested-With": "XMLHttpRequest"},
    )
    if DEBUG:
        print(f"  [ajax] {str(data.get('action'))[:8]}.. "
              f"status={r.status_code} len={len(r.text)}")
    r.raise_for_status()
    return r.json()


# Mirror yang tidak bisa diambil dengan scraping biasa (player SPA terenkripsi dengan
# pemeriksaan anti-bot, mis. Vidhide): masih bisa dicoba, tapi ditaruh paling bawah dan diberi label.
SOFT_UNSUPPORTED = ("vidhide", "vidhigh")


def list_mirrors(soup):
    items = []
    for ul in soup.select("div.mirrorstream ul"):
        q = next((c[1:] for c in ul.get("class", [])
                  if c.startswith("m") and c.endswith("p")), "?")
        for a in ul.select("li a[data-content]"):
            name = a.get_text(strip=True)
            label = f"{q} · {name}"
            low = name.lower()
            if "mega" in low:
                label += "  (tidak didukung)"
            elif any(h in low for h in SOFT_UNSUPPORTED):
                label += "  (belum didukung)"
            items.append((label, (q, a["data-content"], name)))

    def sort_key(item):
        digits = re.sub(r"\D", "", item[1][0])
        low = item[1][2].lower()
        bad = "mega" in low or any(h in low for h in SOFT_UNSUPPORTED)
        return (bad, -(int(digits) if digits else 0))

    items.sort(key=sort_key)
    return items


def resolve_mirror(payload_b64, ep_url):
    nonce = ajax({"action": ACTION_NONCE}, ep_url)["data"]
    payload = json.loads(base64.b64decode(payload_b64))
    payload.update({"nonce": nonce, "action": ACTION_EMBED})
    html = base64.b64decode(ajax(payload, ep_url)["data"]).decode()
    iframe = BeautifulSoup(html, "html.parser").find("iframe")
    return iframe["src"] if iframe else None


def _walk(o):
    """Telusuri JSON, kumpulkan semua string URL."""
    if isinstance(o, dict):
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)
    elif isinstance(o, str) and o.startswith("http"):
        yield o


PACKED_RE = re.compile(
    r"\}\('(.*?)',\s*(\d+),\s*(\d+),\s*'(.*?)'\.split\('\|'\)", re.S
)
_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _unbase(word, radix):
    n = 0
    for ch in word:
        n = n * radix + _ALPHABET.index(ch)  # ValueError jika bukan alfanumerik
    return n


def unpack_all(text):
    """Buka JS p.a.c.k.e.r (eval(function(p,a,c,k,e,d)...)) yang dipakai vidhide dkk."""
    out = []
    for m in PACKED_RE.finditer(text):
        payload = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
        radix = int(m.group(2))
        words = m.group(4).split("|")

        def lookup(mm, radix=radix, words=words):
            w = mm.group(0)
            try:
                i = _unbase(w, radix)
            except ValueError:
                return w
            return words[i] if i < len(words) and words[i] else w

        out.append(re.sub(r"\b\w+\b", lookup, payload))
    return out


STREAM_RE = re.compile(
    r"""["'](https?://[^"']+?\.(?:m3u8|mp4|txt)(?:\?[^"']*)?|/[^"']+?\.(?:m3u8|mp4|txt)(?:\?[^"']*)?)["']"""
)


def find_stream(text, base):
    t = text.replace("\\/", "/").replace("\\u0026", "&")
    cands = []
    for c in STREAM_RE.findall(t):
        path = c.split("?")[0]
        if path.endswith(".txt") and "master" not in path:
            continue  # .txt hanya diterima kalau master playlist HLS
        cands.append(urljoin(base, c))
    cands.sort(key=lambda u: (".m3u8" not in u, "master" not in u))  # utamakan HLS
    return cands[0] if cands else None


BLOGGER_RPC = "https://www.blogger.com/_/BloggerVideoPlayerUi/data/batchexecute"


def parse_blogger_rpc(text):
    """Ambil URL googlevideo dari respons batchexecute, urut itag terbesar dulu."""
    urls = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("[["):
            continue
        try:
            outer = json.loads(line)
        except ValueError:
            continue
        for item in outer:
            if (isinstance(item, list) and len(item) > 2
                    and item[0] == "wrb.fr" and isinstance(item[2], str)):
                try:
                    inner = json.loads(item[2])
                except ValueError:
                    continue
                urls.extend(u for u in _walk(inner) if "googlevideo.com" in u)

    if not urls:  # fallback: regex setelah escape dibuka
        t = text
        for a, b in (("\\\\u0026", "&"), ("\\\\u003d", "="), ("\\\\/", "/"),
                     ("\\u0026", "&"), ("\\u003d", "="), ("\\/", "/")):
            t = t.replace(a, b)
        urls = re.findall(
            r'https://[^"\\\s]+googlevideo\.com/videoplayback[^"\\\s]*', t)

    def itag(u):
        m = re.search(r"[?&]itag=(\d+)", u)
        return int(m.group(1)) if m else 0

    return sorted(set(urls), key=itag, reverse=True)


def blogger_rpc(embed_url, referer):
    """Blogger video.g memuat video lewat RPC batchexecute (rpcids=WcwnYd)."""
    token = parse_qs(urlparse(embed_url).query).get("token", [None])[0]
    if not token:
        print("  [!] token Blogger tidak ada di URL embed")
        return None

    page = sess.get(embed_url, headers={"Referer": referer}, timeout=15).text
    params = {"rpcids": "WcwnYd", "source-path": "/video.g",
              "hl": "en-US", "_reqid": "100001", "rt": "c"}
    sid = re.search(r'"FdrFJe"\s*:\s*"(-?\d+)"', page)
    bl = re.search(r'"cfb2h"\s*:\s*"([^"]+)"', page)
    if sid:
        params["f.sid"] = sid.group(1)
    if bl:
        params["bl"] = bl.group(1)

    body = {"f.req": json.dumps(
        [[["WcwnYd", json.dumps([token, "", 0]), None, "generic"]]])}
    r = sess.post(
        BLOGGER_RPC, params=params, data=body, timeout=15,
        headers={"Referer": embed_url, "Origin": "https://www.blogger.com"},
    )
    if DEBUG:
        print(f"  [blogger-rpc] status={r.status_code} len={len(r.text)} "
              f"sid={'ya' if sid else 'tidak'} bl={'ya' if bl else 'tidak'}")
        save_debug(tmp("blogger-rpc.txt"), r.text)
        save_debug(tmp("blogger-page.html"), page)

    urls = parse_blogger_rpc(r.text)
    if not urls:
        print("  [!] URL video tidak ada di respons RPC Blogger "
              f"(DEBUG=1 lalu cek {tmp('blogger-rpc.txt')})")
        return None
    if DEBUG:
        print("  [blogger-rpc] ditemukan:", len(urls), "url")
    return urls[0]


def spa_stream(page_url):
    """Player SPA (vidhigh-play.com dkk): kode video ada di URL akhir, link playlist
    diminta JS ke endpoint /api/stream?s=<kode>. Return (url_playlist, referer) atau None."""
    pu = urlparse(page_url)
    code = pu.path.strip("/").split("/")[-1]
    origin = f"{pu.scheme}://{pu.netloc}"
    if not code:
        return None
    headers = {"Referer": page_url, "Origin": origin, "Accept": "*/*"}
    for path in (f"/api/stream?s={code}", f"/stream?s={code}"):
        try:
            r = sess.get(origin + path, headers=headers, timeout=15)
        except requests.RequestException as e:
            if DEBUG:
                print(f"  [spa] {path.split('?')[0]} gagal: {e}")
            continue
        if DEBUG:
            print(f"  [spa] GET {path.split('?')[0]} status={r.status_code} len={len(r.text)}")
            save_debug(tmp("spa-stream.txt"), r.text)
        if r.status_code != 200:
            continue
        found = find_stream(r.text, page_url)
        if found:
            return found, page_url
        try:
            data = r.json()
        except ValueError:
            data = None
        keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
        print(f"  [spa] respons {path.split('?')[0]} tidak memuat URL playlist langsung; "
              f"kolom: {keys}")
        if len(r.text) < 1500:
            print("      isi respons (hapus token sebelum dibagikan):")
            print("      " + r.text.strip().replace("\n", "\n      "))
        return None
    return None


def extract_video(iframe_src, referer, depth=0):
    pu = urlparse(iframe_src)
    if pu.netloc.endswith("blogger.com") and pu.path.startswith("/video.g"):
        return blogger_rpc(iframe_src, referer)

    r = sess.get(iframe_src, headers={"Referer": referer}, timeout=15)
    text = r.text
    host = urlparse(iframe_src).netloc
    dump = tmp(f"embed-{host}.html")
    if DEBUG:
        print(f"  [embed] host={host} status={r.status_code} len={len(text)}")
        if r.url != iframe_src:
            print(f"  [embed] redirect -> {urlparse(r.url).netloc}{urlparse(r.url).path}")
        save_debug(dump, text)
    soup = BeautifulSoup(text, "html.parser")

    # 0. halaman pembungkus: ikuti iframe / redirect (maks 2 tingkat)
    nxt = [urljoin(iframe_src, fr["src"]) for fr in soup.select("iframe[src]")]
    meta = soup.find("meta", attrs={"http-equiv": re.compile("refresh", re.I)})
    if meta and "url=" in meta.get("content", "").lower():
        target = re.split(r"url=", meta["content"], flags=re.I)[1].strip(" '\"")
        nxt.append(urljoin(iframe_src, target))
    for m in re.finditer(
            r"""(?:window\.|top\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']""", text):
        nxt.append(urljoin(iframe_src, m.group(1)))

    for inner in nxt:
        if inner.startswith(("about:", "javascript:")):
            continue
        if "blogger.com/video.g" in inner:
            return blogger_rpc(inner, iframe_src)
        if depth < 2 and inner != iframe_src:
            if DEBUG:
                print(f"  [embed] ikuti -> {urlparse(inner).netloc}")
            found = extract_video(inner, iframe_src, depth + 1)
            if found:
                return found

    # 1. tag <video>/<source>
    tag = soup.select_one("video[src], video source[src]")
    if tag:
        return tag["src"]

    # 2. JSON di atribut data-page (Inertia)
    node = soup.select_one("[data-page]")
    if node:
        try:
            data = json.loads(htmlmod.unescape(node["data-page"]))
            urls = list(_walk(data))
            if DEBUG:
                print("  [data-page] urls:", urls[:5])
            for u in urls:
                if VIDEO_RE.match(u):
                    return u
            for u in urls:
                if any(k in u.lower() for k in ("download", "stream", "file", "video")):
                    return u
        except (ValueError, KeyError):
            pass

    # 3. JS ter-pack (vidhide, dll)
    blocks = unpack_all(text)
    for unpacked in blocks:
        if DEBUG:
            save_debug(tmp("unpacked.js"), unpacked)
        u = find_stream(unpacked, iframe_src)
        if u:
            return u

    # 4. cari URL mentah setelah escape dibuka
    norm = (htmlmod.unescape(text).replace("\\/", "/")
            .replace("\\u0026", "&").replace("\\u002F", "/"))
    m = VIDEO_RE.search(norm)
    if m:
        return m.group(0)
    u = find_stream(norm, iframe_src)
    if u:
        return u

    hint = re.search(r"just a moment|captcha|cloudflare|access denied", text, re.I)
    spa = (soup.body is not None and not soup.body.get_text(strip=True)
           and soup.find("script", attrs={"type": "module"}))
    if spa:
        res = spa_stream(r.url)
        if res:
            return res
        print("  [i] halaman ini hanya kerangka JS (video dimuat lewat API oleh JavaScript)")
    print(f"  [!] URL video tidak ditemukan di embed host={host} "
          f"status={r.status_code} len={len(text)} packed={len(blocks)}"
          f"{' (halaman anti-bot?)' if hint else ''}")
    print(f"      jalankan dengan DEBUG=1, lalu cek {dump}")
    if len(text) < 3000:
        print("      isi halaman (hapus token/id sebelum dibagikan):")
        print("      " + text.strip().replace("\n", "\n      "))
    return None


def blogger_streams(embed_url, referer):
    r = sess.get(embed_url, headers={"Referer": referer}, timeout=15)
    html = r.text
    if DEBUG:
        print(f"  [embed] status={r.status_code} len={len(html)}")
        save_debug(tmp("blogger.html"), html)

    streams = []
    i = html.find("VIDEO_CONFIG")
    if i != -1:
        j = html.find("{", i)
        try:
            cfg, _ = json.JSONDecoder().raw_decode(html[j:])
            for s in cfg.get("streams", []):
                streams.append((str(s.get("format_id", "?")), s["play_url"]))
        except ValueError:
            pass

    if not streams:
        for n, m in enumerate(re.finditer(r'"play_url"\s*:\s*"([^"]+)"', html)):
            url = m.group(1).encode().decode("unicode_escape")
            streams.append((str(n), url))

    return streams


def ytdlp_url(page_url, referer):
    """Cadangan: minta yt-dlp mengekstrak link langsung dari halaman embed."""
    if not shutil.which("yt-dlp"):
        return None
    print("  mencoba yt-dlp...")
    try:
        p = subprocess.run(
            ["yt-dlp", "-g", "--no-warnings", "--referer", referer, page_url],
            capture_output=True, encoding="utf-8", timeout=60,
        )
    except subprocess.TimeoutExpired:
        return None
    lines = [l for l in p.stdout.splitlines() if l.startswith("http")]
    if p.returncode != 0 or not lines:
        if DEBUG:
            print("  [yt-dlp]", (p.stderr or "").strip()[-300:])
        return None
    return lines[0]


def stream_url(ep_url):
    soup = get_soup(ep_url)
    mirrors = list_mirrors(soup)

    if mirrors:
        choice = pick(mirrors, "Kualitas/Mirror")
        if not choice:
            return None  # ESC di fzf: batal
        _, payload, name = choice
        if "mega" in name.lower():
            print("  [!] mirror Mega tidak didukung (dekripsi dilakukan di browser). "
                  "Pilih mirror lain.")
            return None
        iframe = resolve_mirror(payload, ep_url)
        if not iframe:
            print("  [!] iframe tidak ada di respons AJAX")
            return None
        if DEBUG:
            print("  [iframe]", iframe[:120])
        p = urlparse(iframe)
        origin = f"{p.scheme}://{p.netloc}/"
        video = extract_video(iframe, ep_url) or ytdlp_url(iframe, ep_url)
        if not video:
            return None
        if isinstance(video, tuple):  # (url, referer) khusus dari extractor tertentu
            return video
        return video, origin

    # fallback: iframe langsung di halaman episode
    iframe = soup.select_one("div.responsive-embed-stream iframe, #pembed iframe")
    if not iframe:
        print("  [!] daftar mirror dan iframe tidak ditemukan")
        if DEBUG:
            save_debug(tmp("episode.html"), str(soup))
        return None

    src = iframe["src"]
    if DEBUG:
        print("  [iframe]", src[:120])

    if "blogger.com/video" in src:
        streams = blogger_streams(src, referer=ep_url)
        if not streams:
            print("  [!] play_url tidak ditemukan di embed Blogger")
            return None
        streams.sort(key=lambda x: int(re.sub(r"\D", "", x[0]) or 0), reverse=True)
        print(f"  format: {streams[0][0]}")
        return streams[0][1], None  # googlevideo: jangan kirim referer

    return src, None


# ---------------------------------------------------------------- player
def probe(url, referer):
    """Mode DEBUG: cek dari Python apakah URL benar-benar mengembalikan video."""
    try:
        h = {"Range": "bytes=0-1023"}
        if referer and "googlevideo.com" not in url:
            h["Referer"] = referer
        r = sess.get(url, headers=h, stream=True, timeout=15)
        head = next(r.iter_content(1024), b"")
        r.close()
        if head[4:8] == b"ftyp":
            kind = "mp4 (valid)"
        elif head.lstrip().startswith(b"#EXTM3U"):
            kind = "playlist HLS (valid)"
        elif head.lstrip()[:1] == b"<":
            kind = "HTML (BUKAN video, kemungkinan halaman error)"
        else:
            kind = f"tidak dikenal ({head[:8]!r})"
        host = urlparse(url).netloc
        ipm = re.search(r"[?&]ip=([^&]+)", url)
        print(f"  [probe] status={r.status_code} type={r.headers.get('Content-Type')} "
              f"isi={kind} host={host}"
              + (f" ip_terikat={ipm.group(1)}" if ipm else ""))
    except requests.RequestException as e:
        print(f"  [probe] python gagal: {e}")


class _ProxyHandler(http.server.BaseHTTPRequestHandler):
    """Proxy lokal 127.0.0.1: meneruskan request (termasuk Range) ke URL asli memakai
    Python, jadi IP/User-Agent/Referer sama dengan saat link diambil."""
    protocol_version = "HTTP/1.1"
    target = ""
    referer = None

    def _forward(self, head_only=False):
        headers = dict(UA)
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        if self.referer:
            headers["Referer"] = self.referer
        try:
            r = requests.get(self.target, headers=headers, stream=True, timeout=20)
        except requests.RequestException:
            self.send_error(502)
            return
        try:
            self.send_response(r.status_code)
            for k in ("Content-Type", "Content-Length", "Content-Range"):
                if k in r.headers:
                    self.send_header(k, r.headers[k])
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only:
                for chunk in r.iter_content(65536):
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            r.close()

    def do_GET(self):
        self._forward()

    def do_HEAD(self):
        self._forward(head_only=True)

    def log_message(self, *args):
        pass


class _QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # pemutar sering memutus koneksi di tengah jalan; abaikan


def start_proxy(url, referer):
    handler = type("Handler", (_ProxyHandler,), {"target": url, "referer": referer})
    srv = _QuietServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/video.mp4"


_active_proxy = None


def stop_proxy():
    global _active_proxy
    if _active_proxy:
        try:
            _active_proxy.shutdown()
            _active_proxy.server_close()
        except OSError:
            pass
        _active_proxy = None


atexit.register(stop_proxy)


def play_android(url, referer=None):
    """Termux: buka link di aplikasi mpv-android atau VLC lewat intent.

    File langsung (googlevideo/mp4) dilewatkan proxy lokal supaya IP dan header-nya
    sama dengan Python. Matikan dengan OTAKU_PROXY=0."""
    global _active_proxy
    stop_proxy()  # matikan proxy dari pemutaran sebelumnya
    if "googlevideo.com" in url:
        referer = None
    is_hls = re.search(r"\.m3u8|master\.txt", url)
    if os.environ.get("OTAKU_PROXY", "1") != "0" and not is_hls:
        _active_proxy, url = start_proxy(url, referer)
        if DEBUG:
            print(f"  [proxy] {url}")

    cmd = ["am", "start", "--user", "0", "-a", "android.intent.action.VIEW", "-d", url]
    if PLAYER == "vlc":
        cmd += ["-t", "video/*", "-n",
                "org.videolan.vlc/org.videolan.vlc.gui.video.VideoPlayerActivity"]
    else:
        cmd += ["-n", "is.xyz.mpv/.MPVActivity"]
    subprocess.run(cmd, stdout=subprocess.DEVNULL)
    print(f"  dibuka di {PLAYER}")
    # proxy tetap hidup selama video diputar; mati otomatis saat putar berikutnya / keluar


def play(url, referer=None):
    if PLAYER in ("mpv-android", "vlc"):
        return play_android(url, referer)

    direct = (re.search(r"\.(mp4|m3u8|webm|mkv)(\?|$)|master\.txt", url)
              or "googlevideo.com/videoplayback" in url)
    cmd = ["mpv", f"--user-agent={UA['User-Agent']}"]
    if "googlevideo.com" in url:
        referer = None
    if referer:
        cmd.append(f"--referrer={referer}")
    if direct:
        cmd.append("--no-ytdl")
    subprocess.run(cmd + [url])


def check_deps():
    needed = ["fzf"] + ([] if PLAYER in ("mpv-android", "vlc") else ["mpv"])
    missing = [t for t in needed if not shutil.which(t)]
    if missing:
        print(f"  [!] belum terpasang: {', '.join(missing)}. Lihat README.md bagian Instalasi.")
        sys.exit(1)


# ---------------------------------------------------------------- banner
BANNER = r"""
  ___   _           _               ____  _  _
 / _ \ | |_   __ _ | | __ _   _    / ___|| |(_)
| | | || __| / _` || |/ /| | | |  | |    | || |
| |_| || |_ | (_| ||   < | |_| |  | |___ | || |
 \___/  \__| \__,_||_|\_\ \__,_|   \____||_||_|
"""


def clear_screen():
    """Bersihkan layar + scrollback dan taruh kursor di pojok kiri atas."""
    if sys.stdout.isatty():
        sys.stdout.write("\033[H\033[2J\033[3J")
        sys.stdout.flush()


def show_banner():
    if not sys.stdout.isatty():
        return
    clear_screen()
    print(f"\033[1;36m{BANNER}\033[0m")
    print("\033[3m  Anime Sub-Indonesia By-Achyar | Scraping - Otakudesu \033[0m\n")


# ---------------------------------------------------------------- main
def play_loop(eps, idx):
    """Putar episode. Return: 'episodes' | 'results' | 'search' | 'quit'."""
    while True:
        label, ep_url = eps[idx]
        print(f"▶ {label}")
        try:
            res = stream_url(ep_url)
        except (requests.RequestException, KeyError, ValueError) as e:
            print(f"  [!] error saat mengambil stream: {e}")
            res = None

        if res:
            url, ref = res
            if DEBUG:
                probe(url, ref)
            play(url, ref)
        else:
            print("  [!] gagal mengambil stream")

        while True:
            try:
                cmd = input(
                    "[n]ext / [p]rev / [r]eplay / [e]pisode list / "
                    "[b]ack to results / [s]earch / [q]uit: "
                ).strip().lower()
            except EOFError:
                return "quit"

            if cmd == "n":
                if idx < len(eps) - 1:
                    idx += 1
                    break
                print("  sudah episode terakhir")
            elif cmd == "p":
                if idx > 0:
                    idx -= 1
                    break
                print("  sudah episode pertama")
            elif cmd == "r":
                break
            elif cmd == "e":
                return "episodes"
            elif cmd == "b":
                return "results"
            elif cmd == "s":
                return "search"
            elif cmd == "q":
                return "quit"
            else:
                print("  perintah tidak dikenal")


def main():
    check_deps()
    query = " ".join(sys.argv[1:])

    while True:  # level 1: pencarian
        show_banner()  # layar bersih + banner di atas tiap kembali ke pencarian
        if not query:
            try:
                query = input("Cari anime (kosong = keluar): ").strip()
            except EOFError:
                break
            if not query:
                break

        try:
            results = search(query)
        except requests.RequestException as e:
            print(f"  [!] gagal mencari: {e}")
            query = ""
            continue
        query = ""

        if not results:
            print("  [!] anime tidak ditemukan")
            continue

        go_search = False
        while not go_search:  # level 2: daftar hasil pencarian
            anime = pick(results, "Anime  (ESC = cari ulang)")
            if not anime:
                break  # ESC -> prompt pencarian

            try:
                eps = episodes(anime)
            except requests.RequestException as e:
                print(f"  [!] gagal mengambil episode: {e}")
                continue
            if not eps:
                print("  [!] daftar episode kosong")
                continue

            back_to_results = False
            while not back_to_results and not go_search:  # level 3: episode
                first = pick(eps, "Episode  (ESC = kembali ke hasil)")
                if not first:
                    break  # ESC -> kembali ke daftar hasil
                idx = [v for _, v in eps].index(first)

                action = play_loop(eps, idx)  # level 4: putar
                if action == "quit":
                    return
                elif action == "search":
                    go_search = True
                elif action == "results":
                    back_to_results = True
                # "episodes": ulangi loop level 3


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()