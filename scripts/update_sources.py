#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动抓取公开活跃 IPTV 源库中的港澳频道，进行 M3U8 + TS 分片真流双重验活与测速，
并自动更新仓库根目录下的 channels.json（自动包装 Cloudflare Pages /proxy 同源代理）。
"""

import json
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"

# 持续活跃更新的公开 M3U / M3U8 直播源仓库列表（以后也可随时往里加新源库链接）
PLAYLIST_SOURCES = [
    "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/channels/hmtv.m3u8",
    "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/live.m3u8",
    "https://raw.githubusercontent.com/jamsluuuuu/iptv/main/china-hk-mo-tw-live.m3u",
    "https://raw.githubusercontent.com/wangjiayun110-art/iptv-web/master/all.m3u",
    "https://raw.githubusercontent.com/alexyanghx/TV/master/output/ipv4/result.m3u",
    "https://iptv-org.github.io/iptv/countries/hk.m3u",
]

# 防盗链提示片或无效流特征黑名单
FAKE_STREAM_PATTERNS = [
    "sailei",
    "404.ts",
    "error.ts",
    "youtube.com",
    "youtu.be",
]

# 目标频道定义与保底种子源
CHANNEL_DEFS = [
    {
        "name": "翡翠台 Jade",
        "sub": "TVB 主频道 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["翡翠台", "tvb jade", "jade"],
        "exclude": ["明珠", "新闻", "新聞", "华剧", "華劇"],
        "seeds": ["http://120.198.95.220:9901/tsfile/live/1004_1.m3u8?key=txiptv"],
    },
    {
        "name": "明珠台 Pearl",
        "sub": "TVB 英语频道 · 自动搜源更新",
        "icon": "https://i.imgur.com/lPYxsUr.png",
        "kw": ["明珠台", "tvb pearl", "golden jade", "无线明珠"],
        "exclude": ["翡翠明珠"],
        "seeds": [],
    },
    {
        "name": "无线新闻台 TVB News",
        "sub": "TVB 24小时粤语新闻 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["无线新闻", "無綫新聞", "tvb news", "tvbnews", "tvb无线新闻"],
        "exclude": ["娱乐", "娛樂"],
        "seeds": ["https://h5cdn3.kylintv.tv/live/tvbnews_iphone.m3u8"],
    },
    {
        "name": "HOY TV (77台)",
        "sub": "香港开电视 · 自动搜源更新",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["hoy tv", "hoytv", "香港开电视"],
        "exclude": ["78", "76", "资讯", "資訊", "infotainment", "财经", "財經", "business"],
        "seeds": ["https://cdn5.163189.xyz/live/hoy/stream.m3u8"],
    },
    {
        "name": "HOY 资讯台 (78台)",
        "sub": "新闻财经资讯 · 自动搜源更新",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["hoy 资讯", "hoy资讯", "hoy 資訊", "hoy infotainment", "hoy78", "ch78"],
        "exclude": [],
        "seeds": ["https://cdn5.163189.xyz/live/hoy78/stream.m3u8"],
    },
    {
        "name": "香港国际财经台 (76台)",
        "sub": "HOY 国际财经 · 自动搜源更新",
        "icon": "https://i.imgur.com/jaIdkbz.png",
        "kw": ["国际财经", "國際財經", "international business", "hoy76", "ch76"],
        "exclude": [],
        "seeds": [],
    },
    {
        "name": "ViuTV (99台)",
        "sub": "香港免费娱乐台 · 自动搜源更新",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["viutv", "viu tv"],
        "exclude": ["six", "6"],
        "seeds": [],
    },
    {
        "name": "Now 新闻台",
        "sub": "香港 Now TV 24小时新闻",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["now新闻", "now 新闻", "now新聞", "nowtv", "now tv"],
        "exclude": ["rightnow"],
        "seeds": ["https://cdn5.163189.xyz/live/now/stream.m3u8"],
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
        "seeds": ["https://cdn5.163189.xyz/live/rthk32/stream.m3u8"],
    },
    {
        "name": "凤凰卫视香港台",
        "sub": "粤语综合资讯 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰香港", "鳳凰香港", "凤凰卫视香港", "phoenix hk", "phoenix hong kong"],
        "exclude": [],
        "seeds": [
            "http://183.239.108.37:1698/hls/97/index.m3u8",
            "http://120.198.95.220:9901/tsfile/live/1037_1.m3u8?key=txiptv",
        ],
    },
    {
        "name": "凤凰卫视中文台",
        "sub": "华语综合频道 · 自动搜源更新",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰中文", "鳳凰中文", "凤凰卫视中文", "phoenix chinese"],
        "exclude": [],
        "seeds": ["http://120.198.95.220:9901/tsfile/live/1036_1.m3u8?key=txiptv"],
    },
    {
        "name": "凤凰卫视资讯台",
        "sub": "24小时全球新闻资讯",
        "icon": "https://i.imgur.com/mt4h3VO.png",
        "kw": ["凤凰资讯", "鳳凰資訊", "凤凰卫视资讯", "phoenix infonews"],
        "exclude": [],
        "seeds": ["http://183.236.161.115:8960/live1171.m3u8"],
    },
    {
        "name": "凤凰卫视电影台",
        "sub": "精选电影频道",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰电影", "鳳凰電影"],
        "exclude": [],
        "seeds": ["http://221.7.175.154:8445/tsfile/live/1022_1.m3u8?key=txiptv&playlive=1&authid=0"],
    },
    {
        "name": "美亚电影台",
        "sub": "华语及港产电影 · 自动搜源更新",
        "icon": "https://i.imgur.com/laGiFM1.png",
        "kw": ["美亚", "美亞", "mei ah", "meiah"],
        "exclude": [],
        "seeds": ["http://ottproxy2.ist.ooo/livehls/MOB-U1-NO/03.m3u8"],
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
        "seeds": ["https://piccpndali.v.myalicdn.com/audio/xianggangweishi_2.m3u8"],
    },
    {
        "name": "澳视澳门",
        "sub": "TDM 澳门粤语综合",
        "icon": "icon-creation.png",
        "kw": ["澳视澳门", "澳視澳門"],
        "exclude": [],
        "seeds": ["https://live5.tdm.com.mo/ch1/ch1.live/chunklist_w526431840.m3u8"],
    },
    {
        "name": "澳门资讯",
        "sub": "TDM 澳门新闻财经",
        "icon": "icon-chinamovie.png",
        "kw": ["澳门资讯", "澳門資訊"],
        "exclude": [],
        "seeds": ["https://live5.tdm.com.mo/ch5/info_ch5.live/chunklist_w1574417638.m3u8"],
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


def verify_hls_stream(url: str, timeout: float = 4.5):
    """双重验证：入口返回合法 #EXTM3U + 首个子流或 .ts 分片真实可连通"""
    raw_url = unwrap_proxy(url)
    low = raw_url.lower()
    if any(low.split("?")[0].endswith(ext) for ext in (".flv", ".mp4", ".mp3")):
        return (False, 99999, False)
    if any(bad in low for bad in FAKE_STREAM_PATTERNS):
        return (False, 99999, False)

    t0 = time.monotonic()
    try:
        req = urllib.request.Request(raw_url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return (False, 99999, False)
            final_url = resp.geturl() or raw_url
            cors = resp.headers.get("Access-Control-Allow-Origin", "")
            raw_bytes = resp.read(16384)
    except Exception:
        return (False, 99999, False)

    text = raw_bytes.decode("utf-8", errors="ignore").lstrip()
    if not text.startswith("#EXTM3U"):
        return (False, 99999, False)
    if any(bad in text.lower() for bad in FAKE_STREAM_PATTERNS):
        return (False, 99999, False)

    first_item = None
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            first_item = urllib.parse.urljoin(final_url, s)
            break
    if not first_item:
        return (False, 99999, False)

    try:
        req2 = urllib.request.Request(first_item, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req2, timeout=timeout) as resp2:
            if resp2.status not in (200, 206):
                return (False, 99999, False)
            head = resp2.read(256)
            if not head:
                return (False, 99999, False)
            head_str = head.decode("utf-8", errors="ignore").lstrip()
            if first_item.lower().split("?")[0].endswith(".m3u8"):
                if not head_str.startswith("#EXTM3U"):
                    return (False, 99999, False)
            elif head_str.lower().startswith(("<!doctype", "<html")):
                return (False, 99999, False)
    except Exception:
        return (False, 99999, False)

    latency = int((time.monotonic() - t0) * 1000)
    is_https_cors = raw_url.startswith("https://") and cors.strip() == "*"
    return (True, latency, is_https_cors)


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
            if u.startswith(("http://", "https://")) and u not in seen:
                seen.add(u)
                cands.append(u)

        for label, u in all_entries:
            if u not in seen and match_channel(label, u, ch):
                seen.add(u)
                cands.append(u)

        cands = cands[:16]
        candidates_by_ch[ch["name"]] = cands
        unique_urls.update(cands)

    print(f"[INFO] 共归集 {len(unique_urls)} 条候选流，开始并发真流验活...")
    probe_results = {}
    with ThreadPoolExecutor(max_workers=20) as ex:
        fut_map = {ex.submit(verify_hls_stream, u): u for u in unique_urls}
        for fut in as_completed(fut_map):
            probe_results[fut_map[fut]] = fut.result()

    output_channels = []
    fallback_channels = []
    alive_count = 0

    for ch in CHANNEL_DEFS:
        valid = []
        for u in candidates_by_ch[ch["name"]]:
            ok, latency, is_https_cors = probe_results.get(u, (False, 99999, False))
            if ok:
                valid.append((latency, is_https_cors, u))
        valid.sort(key=lambda x: x[0])

        if valid:
            alive_count += 1
            pool = []
            for _, is_https_cors, raw_u in valid[:4]:
                proxied = wrap_proxy(raw_u)
                first, second = (raw_u, proxied) if is_https_cors else (proxied, raw_u)
                if first not in pool:
                    pool.append(first)
                if second not in pool:
                    pool.append(second)

            print(f"  [OK] {ch['name']}: {len(valid)} 条可用 (最快 {valid[0][0]}ms)")
            output_channels.append({
                "name": ch["name"],
                "sub": f"{ch['sub']} ({len(valid)}条可用)",
                "icon": ch["icon"],
                "kw": ch["kw"][:3],
                "url": pool[0],
                "pool": pool[:6],
            })
        elif ch["name"] in existing_items:
            fallback_channels.append(existing_items[ch["name"]])

    final_list = output_channels + fallback_channels
    if not final_list:
        print("[WARN] 未获取到任何频道，保留原文件不覆盖。")
        return

    with open(channels_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(final_list, ensure_ascii=False, indent=2) + "\n")
    print(f"[DONE] 更新完成：{alive_count} 个实测在线频道 + {len(fallback_channels)} 个保留兜底频道。")


if __name__ == "__main__":
    main()
