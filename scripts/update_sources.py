#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动抓取公开活跃 IPTV 源库中的港澳频道，直接通过线上 Cloudflare Pages /proxy 接口
进行端到端真流验活（验证最终 MPEG-TS 视频分片），自动淘汰裸 IP(403) 与无信号假源，
并自动更新仓库根目录下的 channels.json。
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"

# 你的线上站点地址（直接通过你的线上 Cloudflare /proxy 端到端实测，确保留下的 100% 可播）
SITE_ORIGIN = os.environ.get("SITE_ORIGIN", "https://tv.fsnhyan10099.dpdns.org").rstrip("/")

PLAYLIST_SOURCES = [
    "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/channels/hmtv.m3u8",
    "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/live.m3u8",
    "https://raw.githubusercontent.com/jamsluuuuu/iptv/main/china-hk-mo-tw-live.m3u",
    "https://raw.githubusercontent.com/wangjiayun110-art/iptv-web/master/all.m3u",
    "https://raw.githubusercontent.com/alexyanghx/TV/master/output/ipv4/result.m3u",
    "https://iptv-org.github.io/iptv/countries/hk.m3u",
]

FAKE_STREAM_PATTERNS = [
    "sailei",
    "nosignal",
    "no_signal",
    "404.ts",
    "error.ts",
    "youtube.com",
    "youtu.be",
]

# 纯数字裸 IP 正则（Cloudflare Workers fetch 禁止直接请求裸 IP，必定返回 403）
RAW_IP_RE = re.compile(r"^https?://\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/|$)")

CHANNEL_DEFS = [
    {
        "name": "翡翠台 Jade (81台)",
        "sub": "TVB 粤语主频道 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["翡翠台", "tvb jade", "jade"],
        "exclude": ["明珠", "新闻", "新聞", "华剧", "華劇"],
        "seeds": [
            "https://cdn6.cc.cd/163189/jade",
            "https://cdn6.cc.cd/163189/fct",
            "http://php.jdshipin.com/TVOD/iptv.php?id=fct",
        ],
    },
    {
        "name": "TVB Plus (82台)",
        "sub": "TVB 综合娱乐财经体育 (原J2)",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["tvb plus", "tvbplus", "tvbp", "j2"],
        "exclude": [],
        "seeds": [
            "https://cdn6.cc.cd/163189/tvbp",
        ],
    },
    {
        "name": "无线新闻台 TVB News (83台)",
        "sub": "TVB 24小时粤语新闻 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["无线新闻", "無綫新聞", "tvb news", "tvbnews", "tvb无线新闻"],
        "exclude": ["娱乐", "娛樂"],
        "seeds": [
            "https://cdn6.cc.cd/163189/wxxw",
            "https://h5cdn3.kylintv.tv/live/tvbnews_iphone.m3u8",
        ],
    },
    {
        "name": "明珠台 Pearl (84台)",
        "sub": "TVB 英语频道 · 自动搜源更新",
        "icon": "https://i.imgur.com/lPYxsUr.png",
        "kw": ["明珠台", "tvb pearl", "golden jade", "无线明珠"],
        "exclude": ["翡翠明珠"],
        "seeds": [
            "https://cdn6.cc.cd/163189/mzt",
        ],
    },
    {
        "name": "HOY TV (77台)",
        "sub": "香港开电视 · 自动搜源更新",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["hoy tv", "hoytv", "香港开电视"],
        "exclude": ["78", "76", "资讯", "資訊", "infotainment", "财经", "財經", "business"],
        "seeds": [
            "https://cdn5.163189.xyz/live/hoy/stream.m3u8",
        ],
    },
    {
        "name": "HOY 资讯台 (78台)",
        "sub": "新闻财经资讯 · 自动搜源更新",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["hoy 资讯", "hoy资讯", "hoy 資訊", "hoy infotainment", "hoy78", "ch78"],
        "exclude": [],
        "seeds": [
            "https://cdn5.163189.xyz/live/hoy78/stream.m3u8",
        ],
    },
    {
        "name": "ViuTV (99台)",
        "sub": "香港免费粤语娱乐台 · 自动搜源更新",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["viutv", "viu tv"],
        "exclude": ["six", "6"],
        "seeds": [
            "http://php.jdshipin.com/TVOD/iptv.php?id=viutv",
        ],
    },
    {
        "name": "Now 新闻台",
        "sub": "香港 Now TV 24小时粤语新闻",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["now新闻", "now 新闻", "now新聞", "nowtv", "now tv"],
        "exclude": ["rightnow"],
        "seeds": [
            "https://cdn5.163189.xyz/live/now/stream.m3u8",
        ],
    },
    {
        "name": "港台电视 31",
        "sub": "RTHK TV 31 · 综合粤语频道",
        "icon": "https://i.imgur.com/kf818kM.png",
        "kw": ["港台电视 31", "港台电视31", "港台电祝31", "港台电祝 31", "港台31", "rthk 31", "rthk tv 31", "rthktv31"],
        "exclude": [],
        "seeds": [
            "https://cdn5.163189.xyz/live/rthk31/stream.m3u8",
            "https://rthktv31-live.akamaized.net/hls/live/2036818/RTHKTV31/master.m3u8",
        ],
    },
    {
        "name": "港台电视 32",
        "sub": "RTHK TV 32 · 现场直播及体育",
        "icon": "https://i.imgur.com/MXLuUoU.png",
        "kw": ["港台电视 32", "港台电视32", "港台电祝32", "港台32", "rthk 32", "rthk tv 32", "rthktv32"],
        "exclude": [],
        "seeds": [
            "https://cdn5.163189.xyz/live/rthk32/stream.m3u8",
        ],
    },
    {
        "name": "凤凰卫视香港台",
        "sub": "粤语综合资讯 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰香港", "鳳凰香港", "凤凰卫视香港", "phoenix hk", "phoenix hong kong"],
        "exclude": [],
        "seeds": [
            "https://cdn6.cc.cd/163189/fhhk",
        ],
    },
    {
        "name": "凤凰卫视中文台",
        "sub": "华语综合频道 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰中文", "鳳凰中文", "凤凰卫视中文", "phoenix chinese"],
        "exclude": [],
        "seeds": [
            "https://cdn6.cc.cd/163189/fhzw",
            "http://playtv-live.ifeng.com/live/06OLEGEGM4G_audio.m3u8",
        ],
    },
    {
        "name": "凤凰卫视资讯台",
        "sub": "24小时全球新闻资讯",
        "icon": "https://i.imgur.com/mt4h3VO.png",
        "kw": ["凤凰资讯", "鳳凰資訊", "凤凰卫视资讯", "phoenix infonews"],
        "exclude": [],
        "seeds": [
            "https://cdn6.cc.cd/163189/fhzx",
            "http://playtv-live.ifeng.com/live/06OLEEWQKN4_audio.m3u8",
        ],
    },
    {
        "name": "美亚电影台",
        "sub": "华语及港产电影 · 自动搜源更新",
        "icon": "https://i.imgur.com/laGiFM1.png",
        "kw": ["美亚", "美亞", "mei ah", "meiah"],
        "exclude": [],
        "seeds": [
            "http://ottproxy2.ist.ooo/livehls/MOB-U1-NO/03.m3u8",
        ],
    },
    {
        "name": "天映电影台",
        "sub": "经典邵氏及港产片",
        "icon": "https://i.imgur.com/Mb5ssnu.png",
        "kw": ["天映", "celestial"],
        "exclude": [],
        "seeds": [],
    },
    {
        "name": "香港卫视",
        "sub": "香港卫视综合台",
        "icon": "icon-goldrama.png",
        "kw": ["香港卫视", "香港衛視", "hkstv"],
        "exclude": [],
        "seeds": [
            "https://piccpndali.v.myalicdn.com/audio/xianggangweishi_2.m3u8",
        ],
    },
    {
        "name": "澳视澳门",
        "sub": "TDM 澳门粤语综合",
        "icon": "icon-creation.png",
        "kw": ["澳视澳门", "澳視澳門"],
        "exclude": [],
        "seeds": [
            "https://live5.tdm.com.mo/ch1/ch1.live/chunklist_w526431840.m3u8",
        ],
    },
    {
        "name": "澳门资讯",
        "sub": "TDM 澳门新闻财经",
        "icon": "icon-chinamovie.png",
        "kw": ["澳门资讯", "澳門資訊"],
        "exclude": [],
        "seeds": [
            "https://live5.tdm.com.mo/ch5/info_ch5.live/chunklist_w1574417638.m3u8",
        ],
    },
]


def wrap_proxy(raw_url: str) -> str:
    if raw_url.startswith("/proxy?url="):
        return raw_url
    return "/proxy?url=" + urllib.parse.quote(raw_url, safe="")


def unwrap_proxy(url: str) -> str:
    if url.startswith("/proxy?url="):
        return urllib.parse.unquote(url[len("/proxy?url="):])
    return url


def fetch_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_m3u_entries(content: str):
    entries = []
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    current_label = ""
    for line in lines:
        if line.startswith("#EXTINF:"):
            parts = line.split(",", 1)
            current_label = parts[1].strip() if len(parts) > 1 else line
        elif not line.startswith("#"):
            if line.startswith(("http://", "https://")):
                if current_label:
                    entries.append((current_label, line))
                    current_label = ""
            elif "," in line and ("http://" in line or "https://" in line):
                name_part, url_part = line.split(",", 1)
                url_part = url_part.strip().split("$")[0]
                if url_part.startswith(("http://", "https://")):
                    entries.append((name_part.strip(), url_part))
    return entries


def verify_via_cloudflare_proxy(raw_url: str, timeout: float = 7.5):
    """直接经由线上 Cloudflare /proxy 跟踪到真实视频分片（首字节 0x47 / fMP4），确保网页 100% 可播"""
    raw_url = unwrap_proxy(raw_url)
    low = raw_url.lower()
    if RAW_IP_RE.match(raw_url):
        return (False, 99999)
    if any(low.split("?")[0].endswith(ext) for ext in (".flv", ".mp4", ".mp3")):
        return (False, 99999)
    if any(bad in low for bad in FAKE_STREAM_PATTERNS):
        return (False, 99999)

    t0 = time.monotonic()
    cur_url = SITE_ORIGIN + wrap_proxy(raw_url)

    for depth in range(4):
        try:
            req = urllib.request.Request(cur_url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status not in (200, 206):
                    return (False, 99999)
                chunk = resp.read(16384)
        except Exception:
            return (False, 99999)

        if not chunk:
            return (False, 99999)

        if depth > 0 and (chunk[0] == 0x47 or b"ftyp" in chunk[:256] or b"moof" in chunk[:256]):
            latency = int((time.monotonic() - t0) * 1000)
            return (True, latency)

        text = chunk.decode("utf-8", errors="ignore").lstrip()
        if not text.startswith("#EXTM3U"):
            return (False, 99999)
        if any(bad in text.lower() for bad in FAKE_STREAM_PATTERNS):
            return (False, 99999)

        next_entry = None
        for line in text.splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                next_entry = s
                break
        if not next_entry:
            return (False, 99999)
        if any(bad in next_entry.lower() for bad in FAKE_STREAM_PATTERNS):
            return (False, 99999)

        if next_entry.startswith("/"):
            cur_url = SITE_ORIGIN + next_entry
        elif next_entry.startswith(("http://", "https://")):
            cur_url = SITE_ORIGIN + wrap_proxy(next_entry)
        else:
            cur_url = urllib.parse.urljoin(cur_url, next_entry)

    return (False, 99999)


def match_channel(label: str, url: str, ch_def: dict) -> bool:
    hay = (label + " " + url).lower()
    if any(ex.lower() in hay for ex in ch_def.get("exclude", [])):
        return False
    return any(k.lower() in hay for k in ch_def["kw"])


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    channels_path = os.path.join(repo_root, "channels.json")
    if not os.path.exists(channels_path):
        channels_path = os.path.abspath("channels.json")

    existing_items = {}
    if os.path.exists(channels_path):
        try:
            with open(channels_path, "r", encoding="utf-8") as f:
                for item in json.load(f):
                    existing_items[item["name"]] = item
        except Exception as e:
            print(f"[WARN] 读取现有 channels.json 失败: {e}")

    all_entries = []
    print(f"[INFO] 正在抓取 {len(PLAYLIST_SOURCES)} 个公开直播源仓库...")
    with ThreadPoolExecutor(max_workers=6) as ex:
        fut_map = {ex.submit(fetch_text, u): u for u in PLAYLIST_SOURCES}
        for fut in as_completed(fut_map):
            src_u = fut_map[fut]
            try:
                parsed = parse_m3u_entries(fut.result())
                print(f"  + {src_u} -> {len(parsed)} 条")
                all_entries.extend(parsed)
            except Exception as e:
                print(f"  - {src_u} 跳过: {e}")

    candidates_by_ch = {}
    unique_urls = set()
    for ch in CHANNEL_DEFS:
        cands = []
        seen = set()
        old_item = existing_items.get(ch["name"], {})
        old_urls = [unwrap_proxy(u) for u in old_item.get("pool", []) if u]
        if old_item.get("url"):
            old_urls.insert(0, unwrap_proxy(old_item["url"]))

        for u in list(ch.get("seeds", [])) + old_urls:
            if u.startswith(("http://", "https://")) and not RAW_IP_RE.match(u) and u not in seen:
                seen.add(u)
                cands.append(u)

        for label, u in all_entries:
            if u not in seen and not RAW_IP_RE.match(u) and match_channel(label, u, ch):
                seen.add(u)
                cands.append(u)

        cands = cands[:12]
        candidates_by_ch[ch["name"]] = cands
        unique_urls.update(cands)

    print(f"[INFO] 共归集 {len(unique_urls)} 条域名候选流，正在通过 {SITE_ORIGIN}/proxy 端到端真流验活...")
    probe_results = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        fut_map = {ex.submit(verify_via_cloudflare_proxy, u): u for u in unique_urls}
        for fut in as_completed(fut_map):
            probe_results[fut_map[fut]] = fut.result()

    output_channels = []
    for ch in CHANNEL_DEFS:
        valid = []
        for u in candidates_by_ch[ch["name"]]:
            ok, latency = probe_results.get(u, (False, 99999))
            if ok:
                valid.append((latency, u))
        valid.sort(key=lambda x: x[0])

        if not valid:
            continue

        pool = [wrap_proxy(raw_u) for _, raw_u in valid[:5]]
        print(f"  [OK] {ch['name']}: {len(valid)} 条真流通过 (最快 {valid[0][0]}ms)")
        output_channels.append({
            "name": ch["name"],
            "sub": f"{ch['sub']} ({len(valid)}条可用)",
            "icon": ch["icon"],
            "kw": ch["kw"][:3],
            "url": pool[0],
            "pool": pool,
        })

    if not output_channels:
        print("[WARN] 本轮未获取到通过验证的频道，保留原文件不覆盖。")
        return

    with open(channels_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(output_channels, ensure_ascii=False, indent=2) + "\n")
    print(f"[DONE] 已生成 100% 线上真流通过的 channels.json，共 {len(output_channels)} 个频道！")


if __name__ == "__main__":
    main()
