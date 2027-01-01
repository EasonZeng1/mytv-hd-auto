#!/usr/bin/env python3
"""Rebuild the curated mytv playlist.

What changes every day:
  * all non-curated channels are refreshed from vbskycn/iptv;
  * the curated CCTV / Hunan lines are health-checked;
  * if every pinned line of a channel is dead, tested backups are pulled from
    best-fan/iptv-sources and appended.

The pinned lines stay in the file even when a probe fails, because GitHub's
cloud runners are outside China and some China-only CDNs may be unreachable
from the runner while still working on the TV box.
"""

from __future__ import annotations

import concurrent.futures as cf
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path
from urllib.parse import urljoin

import requests
from requests.packages.urllib3.exceptions import InsecureRequestWarning

warnings.simplefilter("ignore", InsecureRequestWarning)

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "playlist.m3u"
UA_EXO = "ExoPlayerLib/1.11.1 (Linux; Android 6.0.1; MiBOX4C)"
UA_FETCH = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
SEGMENT_READ_CAP = 1536 * 1024

VBSKY_URLS = [
    "https://fastly.jsdelivr.net/gh/vbskycn/iptv@master/tv/iptv4.m3u",
    "https://cdn.jsdelivr.net/gh/vbskycn/iptv@master/tv/iptv4.m3u",
    "https://gh-proxy.com/https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u",
]
BESTFAN_CCTV_STATUS = "https://cdn.jsdelivr.net/gh/best-fan/iptv-sources@main/cn_cctv_status.m3u8"
BESTFAN_PROVINCE_STATUS = "https://cdn.jsdelivr.net/gh/best-fan/iptv-sources@main/cn_province_status.m3u8"


def gitv(name: str) -> str:
    return f"http://shangyan-livod-cdn.cmsrict.com/gitv_live/{name}/{name}.m3u8"


# display name, group, pinned URLs (first = primary, rest = backups).
# Keep the exact display names: mytv uses them to match its EPG aliases.
PINNED = [
    ("CCTV-1 综合", "央视频道", [
        gitv("G_CCTV-1-HQ"),
        "http://112.99.193.34:9901/tsfile/live/1017_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-2 财经", "央视频道", [
        gitv("G_CCTV-2-HQ"),
        "http://124.90.45.52:9901/tsfile/live/0002_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-3 综艺", "央视频道", [
        gitv("G_CCTV-3-HQ"),
        "http://119.39.9.8:9901/tsfile/live/0003_1.m3u8?key=txiptv&playlive=0&authid=0",
    ]),
    ("CCTV-4 中文国际", "央视频道", [
        gitv("G_CCTV-4-HQ"),
        "http://124.90.45.52:9901/tsfile/live/0004_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-5 体育", "央视频道", [
        gitv("G_CCTV-5-HQ"),
        "http://101.66.198.104:9901/tsfile/live/0005_1.m3u8?key=txiptv&playlive=0&authid=0",
        "http://222.223.41.27:8888/hls/5/index.m3u8",
    ]),
    ("CCTV-5+ 体育赛事", "央视频道", [
        gitv("G_CCTV-5PLUS"),
        "http://58.54.146.106:85/tsfile/live/1003_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-6 电影", "央视频道", [
        gitv("G_CCTV-6-HQ"),
        "http://122.136.195.178:8085/hls/6/index.m3u8",
    ]),
    ("CCTV-7 国防军事", "央视频道", [
        gitv("G_CCTV-7-HQ"),
        "http://101.66.199.59:9901/tsfile/live/0007_1.m3u8?key=txiptv&playlive=0&authid=0",
        "http://122.136.195.178:8085/hls/7/index.m3u8",
    ]),
    ("CCTV-8 电视剧", "央视频道", [
        gitv("G_CCTV-8-HQ"),
        "http://124.90.45.52:9901/tsfile/live/1018_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-9 纪录", "央视频道", [
        gitv("G_CCTV-9-HQ"),
        "http://119.39.9.8:9901/tsfile/live/0009_1.m3u8?key=txiptv&playlive=0&authid=0",
    ]),
    ("CCTV-10 科教", "央视频道", [
        gitv("G_CCTV-10-HQ"),
        "http://219.147.245.238:25480/newlive/live/hls/11/live.m3u8",
        "http://124.90.45.52:9901/tsfile/live/0010_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-11 戏曲", "央视频道", [
        gitv("G_CCTV-11-HQ"),
        "http://122.136.195.178:8085/hls/11/index.m3u8",
    ]),
    ("CCTV-12 社会与法", "央视频道", [
        gitv("G_CCTV-12-HQ"),
        "http://60.187.244.18:9901/tsfile/live/0012_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    # Gitv's CCTV-13 feed became unstable (IO/source error) and was removed.
    ("CCTV-13 新闻", "央视频道", [
        "http://122.141.60.94:8888/tsfile/live/0013_1.m3u8?key=txiptv&playlive=1&authid=0",
        "http://27.129.145.110:4433/hls/13/index.m3u8",
        "http://118.122.144.115:8888/newlive/live/hls/14/live.m3u8",
    ]),
    ("CCTV-14 少儿", "央视频道", [
        gitv("G_CCTV-14-HQ"),
        "http://58.54.146.106:85/tsfile/live/0014_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    ("CCTV-15 音乐", "央视频道", [
        gitv("G_CCTV-15-HQ"),
        "http://58.54.146.106:85/tsfile/live/0015_1.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    # No Gitv feed for CCTV-16: stable 720p primary + backups.
    ("CCTV-16 奥林匹克", "央视频道", [
        "http://116.77.33.98:44330/tsfile/live/0017_1.m3u8?key=txiptv&playlive=0&authid=0",
        "http://173.208.234.146/live/cctv16.m3u8",
        "http://219.147.245.238:25480/newlive/live/hls/107/live.m3u8",
    ]),
    ("CCTV-17 农业农村", "央视频道", [
        gitv("G_CCTV-17-HQ"),
        "http://218.104.239.114:9901/tsfile/live/0019_2.m3u8?key=txiptv&playlive=1&authid=0",
    ]),
    # MP2-only primary avoids mytv defaulting to AC3 on the old Mi Box.
    ("湖南卫视", "卫视频道", [
        "http://218.13.138.139:59901/tsfile/live/0128_1.m3u8?key=txiptv&playlive=1&authid=0",
        "http://192.151.150.154/live/hnwshd.m3u8",
    ]),
]
CURATED_NAMES = {x[0] for x in PINNED}
CURATED_GROUP = "央视频道"


def parse_m3u(text: str):
    lines = text.splitlines()
    entries = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            hdr = lines[i]
            j = i + 1
            extras = []
            while j < len(lines) and (not lines[j].strip() or lines[j].startswith("#")):
                if lines[j].strip():
                    extras.append(lines[j])
                j += 1
            if j < len(lines):
                url = lines[j].strip()
                name = hdr.rsplit(",", 1)[-1].strip()
                g = re.search(r'group-title="([^"]*)"', hdr)
                group = g.group(1) if g else ""
                attrs = {}
                for key in ("http-user-agent", "http-referrer", "http-origin", "http-cookie"):
                    m = re.search(key + r'="([^"]*)"', hdr)
                    if m:
                        attrs[key] = m.group(1)
                entries.append({"hdr": hdr, "url": url, "name": name, "group": group, "attrs": attrs, "extras": extras})
            i = j + 1
        else:
            i += 1
    return entries


def fetch_vbsky():
    last_err = None
    for url in VBSKY_URLS:
        try:
            r = requests.get(url, headers={"User-Agent": UA_FETCH}, timeout=(6, 25))
            if r.status_code == 200 and r.text.count("#EXTINF") > 100:
                print(f"vbskycn: fetched {r.text.count('#EXTINF')} entries from {url}")
                return r.text
            last_err = f"HTTP {r.status_code}, {len(r.text)} bytes"
        except Exception as e:  # noqa: BLE001
            last_err = f"{type(e).__name__}: {str(e)[:100]}"
        print(f"vbskycn fetch failed for {url}: {last_err}")
    return None


def probe(url: str, attrs: dict | None = None) -> dict:
    """Fetch a real segment and inspect it with ffmpeg. Never raises."""
    rec = {"url": url, "ok": False, "reason": ""}
    headers = {"User-Agent": UA_EXO}
    if attrs:
        if "http-user-agent" in attrs:
            headers["User-Agent"] = attrs["http-user-agent"]
        if "http-referrer" in attrs:
            headers["Referer"] = attrs["http-referrer"]
        if "http-origin" in attrs:
            headers["Origin"] = attrs["http-origin"]
        if "http-cookie" in attrs:
            headers["Cookie"] = attrs["http-cookie"]
    tmp = None
    try:
        r = requests.get(url, headers=headers, timeout=(4, 8), allow_redirects=True)
        txt = r.text
        if r.status_code != 200 or not txt.lstrip().startswith("#EXTM3U"):
            rec["reason"] = f"manifest HTTP {r.status_code}"; return rec
        base = r.url
        if "#EXT-X-STREAM-INF" in txt:
            best = None
            lines = txt.splitlines()
            for j, line in enumerate(lines):
                if line.startswith("#EXT-X-STREAM-INF"):
                    m = re.search(r"BANDWIDTH=(\d+)", line)
                    bw = int(m.group(1)) if m else 0
                    k = j + 1
                    while k < len(lines) and (not lines[k].strip() or lines[k].startswith("#")):
                        k += 1
                    if k < len(lines) and (best is None or bw > best[0]):
                        best = (bw, lines[k].strip())
            if not best:
                rec["reason"] = "empty master playlist"; return rec
            base = urljoin(base, best[1])
            r = requests.get(base, headers=headers, timeout=(4, 8), allow_redirects=True)
            txt = r.text
        lines = txt.splitlines()
        segs = []
        for j, line in enumerate(lines):
            if line.startswith("#EXTINF:"):
                m = re.search(r":([\d.]+)", line)
                if not m:
                    continue
                dur = float(m.group(1))
                k = j + 1
                while k < len(lines) and (not lines[k].strip() or lines[k].startswith("#")):
                    k += 1
                if k < len(lines):
                    segs.append((dur, lines[k].strip()))
        if not segs:
            rec["reason"] = "no segments"; return rec
        dur, seg = segs[-1]
        seg_url = urljoin(base, seg)
        t0 = time.time()
        rr = requests.get(seg_url, headers=headers, timeout=(4, 10), stream=True, allow_redirects=True)
        rec["seg_status"] = rr.status_code
        clen = rr.headers.get("content-length")
        clen = int(clen) if clen and clen.isdigit() else None
        data = b""
        for chunk in rr.iter_content(65536):
            if not chunk:
                continue
            data += chunk
            if len(data) >= SEGMENT_READ_CAP:
                break
        rr.close()
        elapsed = max(time.time() - t0, 0.001)
        if rr.status_code not in (200, 206) or len(data) < 5000:
            rec["reason"] = f"segment HTTP {rr.status_code}, {len(data)} bytes"; return rec
        rec["bytes"] = len(data)
        rec["total_bytes"] = clen
        size = clen or len(data)
        bitrate = size * 8 / dur / 1000 if dur > 0 else 0
        speed = len(data) * 8 / elapsed / 1000
        rec.update({"dur": dur, "kbps": round(bitrate), "speed_kbps": round(speed), "ratio": round(speed / bitrate, 2) if bitrate else 0})
        fd, tmp = tempfile.mkstemp(prefix="mytv_probe_", suffix=".ts")
        os.close(fd)
        with open(tmp, "wb") as f:
            f.write(data)
        p = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", tmp], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=18)
        info = p.stderr.decode("utf-8", "replace")
        v = re.search(r"Video:\s*([A-Za-z0-9_]+).*?(\d{3,4})x(\d{3,4})", info)
        audios = re.findall(r"Stream #0:\d+[^\n]*Audio:\s*([A-Za-z0-9_]+)", info)
        if not v:
            rec["reason"] = "ffmpeg found no video"; return rec
        vcodec, width, height = v.group(1).lower(), int(v.group(2)), int(v.group(3))
        al = [a.lower() for a in audios]
        rec.update({"vcodec": vcodec, "width": width, "height": height, "audio": al})
        video_ok = vcodec == "h264" and width >= 1200 and height >= 720
        audio_safe = bool(al) and ("ac3" not in al and "eac3" not in al) and (("aac" in al) or al == ["mp2"] or al == ["mp3"])
        bitrate_ok = bitrate >= 900
        speed_ok = rec["ratio"] >= 1.15
        rec["ok"] = video_ok and audio_safe and bitrate_ok and speed_ok
        reasons = []
        if not video_ok: reasons.append(f"video {vcodec} {width}x{height}")
        if not audio_safe: reasons.append(f"audio {al}")
        if not bitrate_ok: reasons.append(f"low bitrate {round(bitrate)}kbps")
        if not speed_ok: reasons.append(f"slow x{rec['ratio']}")
        rec["reason"] = ", ".join(reasons) if reasons else "OK"
    except Exception as e:  # noqa: BLE001
        rec["reason"] = f"{type(e).__name__}: {str(e)[:100]}"
    finally:
        if tmp:
            try: os.unlink(tmp)
            except OSError: pass
    return rec


_FFMPEG = None
def ffmpeg_exe() -> str:
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    try:
        import imageio_ffmpeg
        _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        _FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
    return _FFMPEG


def canonical(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z+]", "", name).upper()


def fetch_dynamic_pool():
    """Daily-tested candidates from best-fan, grouped by canonical CCTV name / Hunan."""
    pool = {}
    for url in (BESTFAN_CCTV_STATUS, BESTFAN_PROVINCE_STATUS):
        try:
            r = requests.get(url, headers={"User-Agent": UA_FETCH}, timeout=(6, 25))
            if r.status_code != 200 or "#EXTM3U" not in r.text:
                print(f"bestfan pool unavailable: {url} HTTP {r.status_code}")
                continue
            n = 0
            for e in parse_m3u(r.text):
                if e["name"] == "湖南卫视":
                    key = "湖南卫视"
                elif re.match(r"^CCTV", e["name"], re.I) and "(" not in e["name"]:
                    key = canonical(e["name"])
                else:
                    continue
                pool.setdefault(key, [])
                if e["url"] not in pool[key]:
                    pool[key].append(e["url"]); n += 1
            print(f"bestfan pool: {n} candidate lines from {url}")
        except Exception as e:  # noqa: BLE001
            print(f"bestfan pool error {url}: {type(e).__name__}: {str(e)[:100]}")
    return pool


def main() -> int:
    existing_text = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
    existing_entries = parse_m3u(existing_text)

    def is_curated(e):
        return e["group"] == CURATED_GROUP or e["name"] in CURATED_NAMES

    old_remainder = [e for e in existing_entries if not is_curated(e)]
    vbsky_text = fetch_vbsky()
    if vbsky_text is not None:
        remainder = [e for e in parse_m3u(vbsky_text) if not is_curated(e)]
    else:
        remainder = old_remainder
        print(f"vbskycn unavailable, keeping {len(old_remainder)} channels from the existing playlist")
    if len(remainder) < 50:
        print("ERROR: no usable base channel list; refusing to overwrite playlist.m3u", file=sys.stderr)
        return 1

    # Health-check pinned lines in parallel. This is a report and a trigger for
    # disaster-recovery candidates; pinned lines themselves are never removed.
    probes = {}
    tasks = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for name, group, urls in PINNED:
            for u in urls:
                if u not in tasks:
                    tasks[u] = ex.submit(probe, u)
        for u, fut in tasks.items():
            probes[u] = fut.result()
    passed = sum(1 for r in probes.values() if r["ok"])
    print(f"pinned health check: {passed}/{len(tasks)} passed full probe")
    for name, group, urls in PINNED:
        primary = probes[urls[0]]
        print(f"  {name}: primary={'OK' if primary['ok'] else 'FAIL'} {primary.get('width', '?')}x{primary.get('height', '?')} {primary.get('vcodec', '?')} {primary.get('audio', '?')} {primary.get('kbps', '?')}kbps ratio={primary.get('ratio', '?')} ({primary['reason']})")

    pool = None
    curated = []
    for name, group, urls in PINNED:
        working_pinned = [u for u in urls if probes.get(u, {}).get("ok")]
        final_urls = list(urls)  # pinned order is always preserved
        if not working_pinned:
            # Total outage of the pinned lines for this channel: try daily-tested backups.
            if pool is None:
                pool = fetch_dynamic_pool()
            key = "湖南卫视" if name == "湖南卫视" else canonical(name)
            added = 0
            for cand in pool.get(key, []):
                if cand in final_urls:
                    continue
                res = probe(cand)
                if res["ok"] and res.get("ratio", 0) >= 1.4:
                    final_urls.append(cand); added += 1
                    print(f"  {name}: added dynamic backup {cand} ({res['width']}x{res['height']} {res['kbps']}kbps x{res['ratio']})")
                    if added >= 2:
                        break
            if added == 0:
                print(f"  WARNING: {name} has no verified working line in this run; pinned lines kept for the TV box to try")
        for u in final_urls:
            curated.append((name, group, u))

    out_lines = ['#EXTM3U x-tvg-url="http://epg.51zmt.top:8000/e.xml"']
    for name, group, u in curated:
        out_lines.append(f'#EXTINF:-1 tvg-name="{name}" group-title="{group}",{name}')
        out_lines.append(u)
    for e in remainder:
        out_lines.append(e["hdr"])
        out_lines.extend(e["extras"])
        out_lines.append(e["url"])
    new_text = "\n".join(out_lines) + "\n"
    old_text = existing_text.replace("\r\n", "\n") if existing_text else ""
    if new_text != old_text:
        tmp = OUTPUT.with_suffix(".m3u.tmp")
        tmp.write_text(new_text, encoding="utf-8", newline="\n")
        tmp.replace(OUTPUT)
        print(f"playlist.m3u updated: {len(curated)} curated lines, {len(remainder)} other channels, {len(new_text.encode('utf-8'))} bytes")
    else:
        print(f"playlist.m3u unchanged: {len(curated)} curated lines, {len(remainder)} other channels")
    return 0


if __name__ == "__main__":
    sys.exit(main())
