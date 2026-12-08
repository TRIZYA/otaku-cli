import html as htmlmod

VIDEO_RE = re.compile(r'https?://[^"\'\s<>\\]+?\.(?:mp4|m3u8|webm|mkv)[^"\'\s<>\\]*', re.I)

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


def extract_video(iframe_src, referer):
    r = sess.get(iframe_src, headers={"Referer": referer}, timeout=15)
    text = r.text
    if DEBUG:
        print(f"  [embed] status={r.status_code} len={len(text)}")
        open("/tmp/embed.html", "w").write(text)
    soup = BeautifulSoup(text, "html.parser")

    # 1. tag <video>/<source>
    tag = soup.select_one("video[src], video source[src]")
    if tag:
        return tag["src"]

    # 2. JSON di atribut data-page (Inertia) -> cari URL di dalamnya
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
            # tidak ada ekstensi: ambil yang kuncinya mengarah ke file
            for u in urls:
                if any(k in u.lower() for k in ("download", "stream", "file", "video")):
                    return u
        except ValueError:
            pass

    # 3. cari URL mentah setelah escape dibuka
    norm = (htmlmod.unescape(text).replace("\\/", "/")
            .replace("\\u0026", "&").replace("\\u002F", "/"))
    m = VIDEO_RE.search(norm)
    if m:
        return m.group(0)

    print("  [!] URL video tidak ditemukan di embed (cek /tmp/embed.html)")
    return None


    grep -o -i 'data-page\|__NUXT__\|__NEXT_DATA__\|<video\|<source\|\.mp4\|\.m3u8' /tmp/embed.html | sort | uniq -c
head -c 800 /tmp/embed.html

cmd = ["mpv", "--referrer=https://filedon.co/"]