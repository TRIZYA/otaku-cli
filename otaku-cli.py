#!/usr/bin/env python3
"""otaku-cli: mirip ani-cli, tapi scraping dari otakudesu.

Dependensi: requests, beautifulsoup4, fzf, mpv
Debug     : DEBUG=1 python3 otaku-cli.py
"""
import base64
import html as htmlmod
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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


def list_mirrors(soup):
    items = []
    for ul in soup.select("div.mirrorstream ul"):
        q = next((c[1:] for c in ul.get("class", [])
                  if c.startswith("m") and c.endswith("p")), "?")
        for a in ul.select("li a[data-content]"):
            name = a.get_text(strip=True)
            label = f"{q} · {name}"
            if "mega" in name.lower():
                label += "  (tidak didukung)"
            items.append((label, (q, a["data-content"], name)))

    def sort_key(item):
        digits = re.sub(r"\D", "", item[1][0])
        is_mega = "mega" in item[1][2].lower()
        return (is_mega, -(int(digits) if digits else 0))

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
        video = extract_video(iframe, ep_url)
        if not video:
            return None
        p = urlparse(iframe)
        return video, f"{p.scheme}://{p.netloc}/"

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
    """Mode DEBUG: cek dari Python apakah URL bisa diakses (status 200/206 = oke)."""
    try:
        h = {"Range": "bytes=0-1"}
        if referer:
            h["Referer"] = referer
        r = sess.get(url, headers=h, stream=True, timeout=15)
        print(f"  [probe] python status={r.status_code}")
        r.close()
    except requests.RequestException as e:
        print(f"  [probe] python gagal: {e}")


def play_android(url):
    """Termux: buka link di aplikasi mpv-android atau VLC lewat intent."""
    cmd = ["am", "start", "--user", "0", "-a", "android.intent.action.VIEW", "-d", url]
    if PLAYER == "vlc":
        cmd += ["-t", "video/*", "-n",
                "org.videolan.vlc/org.videolan.vlc.gui.video.VideoPlayerActivity"]
    else:
        cmd += ["-n", "is.xyz.mpv/.MPVActivity"]
    subprocess.run(cmd, stdout=subprocess.DEVNULL)
    print(f"  dibuka di {PLAYER}. Tekan Enter di sini setelah selesai menonton.")
    try:
        input()
    except EOFError:
        pass


def play(url, referer=None):
    if PLAYER in ("mpv-android", "vlc"):
        return play_android(url)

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
  ___   _           _             ____  _  _
 / _ \ | |_   __ _ | | __ _   _  / ___|| |(_)
| | | || __| / _` || |/ /| | | || |    | || |
| |_| || |_ | (_| ||   < | |_| || |___ | || |
 \___/  \__| \__,_||_|\_\ \__,_| \____||_||_|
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
    print("\033[2m  nonton anime dari terminal · powered by otakudesu\033[0m\n")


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
