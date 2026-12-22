#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全量自动搜源 + 真视频轨道检验 + 真实分片下载测速优选脚本：
1. 聚合 18 个活跃维护的国内外开源 IPTV 源库；
2. 智能归类为【港澳台（香港/澳门/台湾）】与【中国大陆（央视频道/卫视频道/全国31个省市）】；
3. 真流测速优选：
   - 原生支持 HTTPS + CORS(*) 的源【免代理浏览器直连】排第 1（完全绕开 Cloudflare 中转瓶颈，直连国内/官方高速 CDN）；
   - 必须走 /proxy 代理的源实测视频分片下载速度（KB/s），自动淘汰跨网限速卡顿源与短期失效防盗链源；
   - 严格校验 MPEG-TS / fMP4 真实视频轨道，剔除纯音频流、循环假源与证书错误源。
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
SITE_ORIGIN = os.environ.get("SITE_ORIGIN", "https://tv.fsnhyan10099.dpdns.org").rstrip("/")

# 18 大活跃公开 M3U / M3U8 源库
PLAYLIST_SOURCES = [
    ("HK", "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/channels/hmtv.m3u8"),
    ("CN", "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/live.m3u8"),
    ("TW", "https://raw.githubusercontent.com/deshicunxinzhi/iptv-live/main/channels/tw.m3u8"),
    ("CN", "https://raw.githubusercontent.com/suxuang/myIPTV/main/ipv4.m3u"),
    ("CN", "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u"),
    ("CN", "https://raw.githubusercontent.com/jamsluuuuu/iptv/main/china-hk-mo-tw-live.m3u"),
    ("CN", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV1_ALL.m3u8"),
    ("CN", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV_AutoUpdate.m3u8"),
    ("TW", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/TaiWan.m3u8"),
    ("CN", "https://raw.githubusercontent.com/wangjiayun110-art/iptv-web/master/all.m3u"),
    ("CN", "https://raw.githubusercontent.com/alexyanghx/TV/master/output/ipv4/result.m3u"),
    ("CN", "https://raw.githubusercontent.com/vbskycn/iptv/master/tv/iptv4.m3u"),
    ("CN", "https://raw.githubusercontent.com/Hawaiine/Oasisic-IPTV/main/output/live.m3u"),
    ("CN", "https://raw.githubusercontent.com/zzgpy1/ITV/main/output/tv_ipv4.m3u"),
    ("CN", "https://iptv-org.github.io/iptv/countries/cn.m3u"),
    ("TW", "https://iptv-org.github.io/iptv/countries/tw.m3u"),
    ("HK", "https://iptv-org.github.io/iptv/countries/hk.m3u"),
    ("MO", "https://iptv-org.github.io/iptv/countries/mo.m3u"),
]

FAKE_STREAM_PATTERNS = [
    "#ext-x-endlist",
    "1970-01-01t00:",
    "/audio/",
    "_audio.",
    "_audio-",
    "playad",
    "testvideo",
    "feiyang666999",
    "ottiptv.cc",
    "jdshipin.com",
    "indevs.in",
    "bkpcp.top",
    "/rtp/",
    "/udp/",
    "sailei",
    "nosignal",
    "no_signal",
    "404.ts",
    "error.ts",
    "youtube.com",
    "youtu.be",
]

EXPIRING_TOKEN_KWS = ("txtime=", "wstime=", "auth_key=", "expires=", "token=", "livekey=")
RAW_IP_RE = re.compile(r"^https?://\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/|$)")
NON_STD_PORT_RE = re.compile(r"^https?://[^/]+:(?!80(?:/|$)|443(?:/|$))\d+(?:/|$)")
EXTINF_DUR_RE = re.compile(r"#EXTINF:\s*([0-9]+(?:\.[0-9]+)?)", re.I)

# 港澳核心精品频道置顶定义
PINNED_HK_MO_DEFS = [
    {
        "name": "翡翠台 Jade (81台)",
        "region": "港澳台", "group": "香港",
        "sub": "TVB 香港本土无删减原版",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["翡翠台", "tvb jade"],
        "exclude": ["明珠", "新闻", "新聞", "华剧", "華劇"],
        "seeds": [
            "https://cdn6.cc.cd/163189/fct",
            "https://cdn5.163189.xyz/163189/fct",
        ],
        "keep_seed_first": True,
    },
    {
        "name": "TVB Plus (82台)",
        "region": "港澳台", "group": "香港",
        "sub": "TVB 综合娱乐财经体育 (原J2)",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["tvb plus", "tvbplus", "tvbp"],
        "exclude": [],
        "seeds": ["https://cdn6.cc.cd/163189/tvbp"],
    },
    {
        "name": "无线新闻台 TVB News (83台)",
        "region": "港澳台", "group": "香港",
        "sub": "TVB 24小时粤语新闻",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/TVB1.png",
        "kw": ["无线新闻", "無綫新聞", "tvb news", "tvbnews", "tvb无线新闻"],
        "exclude": ["娱乐", "娛樂"],
        "seeds": [
            "https://h5cdn3.kylintv.tv/live/tvbnews_iphone.m3u8",
            "https://cdn6.cc.cd/163189/wxxw",
        ],
    },
    {
        "name": "明珠台 Pearl (84台)",
        "region": "港澳台", "group": "香港",
        "sub": "TVB 英语频道",
        "icon": "https://i.imgur.com/lPYxsUr.png",
        "kw": ["明珠台", "tvb pearl", "golden jade", "无线明珠"],
        "exclude": ["翡翠明珠"],
        "seeds": ["https://cdn6.cc.cd/163189/mzt"],
    },
    {
        "name": "HOY TV (77台)",
        "region": "港澳台", "group": "香港",
        "sub": "香港开电视 · 本土原版",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["hoy tv", "hoytv", "香港开电视"],
        "exclude": ["78", "76", "资讯", "資訊", "infotainment", "财经", "財經", "business"],
        "seeds": ["https://cdn5.163189.xyz/live/hoy/stream.m3u8"],
    },
    {
        "name": "HOY 资讯台 (78台)",
        "region": "港澳台", "group": "香港",
        "sub": "香港新闻财经资讯 · 本土原版",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["hoy 资讯", "hoy资讯", "hoy 資訊", "hoy infotainment", "hoy78"],
        "exclude": [],
        "seeds": ["https://cdn5.163189.xyz/live/hoy78/stream.m3u8"],
    },
    {
        "name": "ViuTV (99台)",
        "region": "港澳台", "group": "香港",
        "sub": "香港免费粤语娱乐台",
        "icon": "https://i.imgur.com/NfVZPTT.png",
        "kw": ["viutv", "viu tv"],
        "exclude": ["six", "6"],
        "seeds": [],
    },
    {
        "name": "Now 新闻台",
        "region": "港澳台", "group": "香港",
        "sub": "香港 Now TV 24小时新闻",
        "icon": "https://i.imgur.com/LNokYLQ.png",
        "kw": ["now新闻", "now 新闻", "now新聞"],
        "exclude": ["rightnow"],
        "seeds": ["https://cdn5.163189.xyz/live/now/stream.m3u8"],
    },
    {
        "name": "港台电视 31",
        "region": "港澳台", "group": "香港",
        "sub": "RTHK TV 31 · 综合粤语频道",
        "icon": "https://i.imgur.com/kf818kM.png",
        "kw": ["港台电视 31", "港台电视31", "港台电祝31", "港台31", "rthk 31", "rthk tv 31", "rthktv31"],
        "exclude": [],
        "seeds": [
            "https://rthktv31-live.akamaized.net/hls/live/2036818/RTHKTV31/master.m3u8",
            "https://cdn5.163189.xyz/live/rthk31/stream.m3u8",
        ],
    },
    {
        "name": "港台电视 32",
        "region": "港澳台", "group": "香港",
        "sub": "RTHK TV 32 · 现场直播及体育",
        "icon": "https://i.imgur.com/MXLuUoU.png",
        "kw": ["港台电视 32", "港台电视32", "港台电祝32", "港台32", "rthk 32", "rthk tv 32", "rthktv32"],
        "exclude": [],
        "seeds": ["https://cdn5.163189.xyz/live/rthk32/stream.m3u8"],
    },
    {
        "name": "凤凰卫视香港台",
        "region": "港澳台", "group": "香港",
        "sub": "粤语综合资讯",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰香港", "鳳凰香港", "凤凰卫视香港"],
        "exclude": [],
        "seeds": ["https://cdn6.cc.cd/163189/fhhk"],
    },
    {
        "name": "凤凰卫视中文台",
        "region": "港澳台", "group": "香港",
        "sub": "华语综合频道",
        "icon": "https://raw.githubusercontent.com/wanglindl/TVlogo/main/img/Phoenix1.png",
        "kw": ["凤凰中文", "鳳凰中文", "凤凰卫视中文", "phoenix chinese"],
        "exclude": [],
        "seeds": ["https://cdn6.cc.cd/163189/fhzw"],
    },
    {
        "name": "凤凰卫视资讯台",
        "region": "港澳台", "group": "香港",
        "sub": "24小时全球新闻资讯",
        "icon": "https://i.imgur.com/mt4h3VO.png",
        "kw": ["凤凰资讯", "鳳凰資訊", "凤凰卫视资讯", "phoenix infonews"],
        "exclude": [],
        "seeds": ["https://cdn6.cc.cd/163189/fhzx"],
    },
    {
        "name": "美亚电影台",
        "region": "港澳台", "group": "香港",
        "sub": "华语及港产电影",
        "icon": "https://i.imgur.com/laGiFM1.png",
        "kw": ["美亚", "美亞", "mei ah", "meiah"],
        "exclude": [],
        "seeds": ["http://ottproxy2.ist.ooo/livehls/MOB-U1-NO/03.m3u8"],
    },
    {
        "name": "天映电影台",
        "region": "港澳台", "group": "香港",
        "sub": "经典邵氏及港产片",
        "icon": "https://i.imgur.com/Mb5ssnu.png",
        "kw": ["天映", "celestial"],
        "exclude": [],
        "seeds": [],
    },
    {
        "name": "香港卫视",
        "region": "港澳台", "group": "香港",
        "sub": "香港卫视综合台",
        "icon": "icon-goldrama.png",
        "kw": ["香港卫视", "香港衛視", "hkstv"],
        "exclude": [],
        "seeds": [],
    },
    {
        "name": "澳视澳门",
        "region": "港澳台", "group": "澳门",
        "sub": "TDM 澳门粤语综合",
        "icon": "icon-creation.png",
        "kw": ["澳视澳门", "澳視澳門"],
        "exclude": [],
        "seeds": ["https://live5.tdm.com.mo/ch1/ch1.live/chunklist_w526431840.m3u8"],
    },
    {
        "name": "澳门资讯",
        "region": "港澳台", "group": "澳门",
        "sub": "TDM 澳门新闻财经",
        "icon": "icon-chinamovie.png",
        "kw": ["澳门资讯", "澳門資訊"],
        "exclude": [],
        "seeds": ["https://live5.tdm.com.mo/ch5/info_ch5.live/chunklist_w1574417638.m3u8"],
    },
]

# 全国 31 个省/直辖市/自治区 关键词字典
PROVINCE_KEYWORDS = OrderedDict([
    ("广东", ["广东", "广州", "深圳", "珠江", "南方", "佛山", "东莞", "珠海", "汕头", "潮州", "中山", "惠州", "江门", "湛江", "茂名", "肇庆", "梅州", "汕尾", "河源", "阳江", "清远", "揭阳", "云浮", "大湾区", "岭南", "嘉佳卡通", "南国都市", "guangdong", "guangzhou", "shenzhen", "foshan"]),
    ("北京", ["北京", "brtv", "btv", "卡酷", "beijing"]),
    ("上海", ["上海", "东方财经", "第一财经", "哈哈炫动", "纪实人文", "五星体育", "都市频道", "崇明", "金山", "嘉定", "浦东", "奉贤", "松江", "青浦", "shanghai", "dragon tv"]),
    ("江苏", ["江苏", "南京", "无锡", "徐州", "常州", "苏州", "南通", "连云港", "淮安", "盐城", "扬州", "镇江", "泰州", "宿迁", "优漫卡通", "靓妆", "jiangsu", "nanjing", "suzhou", "wuxi"]),
    ("浙江", ["浙江", "钱江", "杭州", "宁波", "温州", "嘉兴", "湖州", "绍兴", "金华", "衢州", "舟山", "台州", "丽水", "之江", "萧山", "余杭", "义乌", "余姚", "慈溪", "上虞", "嵊州", "新昌", "兰溪", "东阳", "永康", "诸暨", "海宁", "桐乡", "平湖", "嘉善", "长兴", "德清", "安吉", "zhejiang", "hangzhou", "ningbo", "wenzhou"]),
    ("湖南", ["湖南", "金鹰", "芒果", "长沙", "株洲", "湘潭", "衡阳", "邵阳", "岳阳", "常德", "张家界", "益阳", "郴州", "永州", "怀化", "娄底", "湘西", "茶频道", "垂钓", "先锋乒羽", "hunan", "changsha"]),
    ("四川", ["四川", "康巴", "成都", "自贡", "攀枝花", "泸州", "德阳", "绵阳", "广元", "遂宁", "内江", "乐山", "南充", "眉山", "宜宾", "广安", "达州", "雅安", "巴中", "资阳", "阿坝", "甘孜", "凉山", "峨眉", "双流", "sichuan", "chengdu", "kangba"]),
    ("山东", ["山东", "齐鲁", "济南", "青岛", "qtv", "淄博", "枣庄", "东营", "烟台", "潍坊", "济宁", "泰安", "威海", "日照", "临沂", "德州", "聊城", "滨州", "菏泽", "收藏天下", "中华特产", "shandong", "jinan", "qingdao"]),
    ("河南", ["河南", "郑州", "开封", "洛阳", "平顶山", "安阳", "鹤壁", "新乡", "焦作", "濮阳", "许昌", "漯河", "三门峡", "南阳", "商丘", "信阳", "周口", "驻马店", "济源", "梨园", "武术世界", "文物宝库", "henan", "zhengzhou"]),
    ("湖北", ["湖北", "武汉", "黄石", "十堰", "宜昌", "襄阳", "鄂州", "荆门", "孝感", "荆州", "黄冈", "咸宁", "随州", "恩施", "仙桃", "潜江", "天门", "hubei", "wuhan", "jingmen"]),
    ("福建", ["福建", "东南卫视", "海峡", "福州", "厦门", "莆田", "三明", "泉州", "漳州", "南平", "龙岩", "宁德", "fujian", "xiamen", "fuzhou"]),
    ("安徽", ["安徽", "合肥", "芜湖", "蚌埠", "淮南", "马鞍山", "淮北", "铜陵", "安庆", "黄山", "滁州", "阜阳", "宿州", "六安", "亳州", "池州", "宣城", "海豚", "anhui", "hefei"]),
    ("河北", ["河北", "石家庄", "唐山", "秦皇岛", "邯郸", "邢台", "保定", "张家口", "承德", "沧州", "廊坊", "衡水", "hebei", "hbltv"]),
    ("广西", ["广西", "南宁", "柳州", "桂林", "梧州", "北海", "防城港", "钦州", "贵港", "玉林", "百色", "贺州", "河池", "来宾", "崇左", "guangxi", "nanning"]),
    ("江西", ["江西", "南昌", "景德镇", "萍乡", "九江", "新余", "鹰潭", "赣州", "吉安", "宜春", "抚州", "上饶", "陶瓷", "jiangxi", "nanchang"]),
    ("重庆", ["重庆", "万州", "涪陵", "汽摩", "chongqing"]),
    ("云南", ["云南", "yntv", "昆明", "曲靖", "玉溪", "保山", "昭通", "丽江", "普洱", "临沧", "楚雄", "红河", "文山", "西双版纳", "大理", "德宏", "怒江", "迪庆", "yunnan", "kunming", "chuxiong"]),
    ("辽宁", ["辽宁", "沈阳", "大连", "鞍山", "抚顺", "本溪", "丹东", "锦州", "营口", "阜新", "辽阳", "盘锦", "铁岭", "朝阳", "葫芦岛", "liaoning", "shenyang", "dalian"]),
    ("黑龙江", ["黑龙江", "哈尔滨", "齐齐哈尔", "鸡西", "鹤岗", "双鸭山", "大庆", "伊春", "佳木斯", "七台河", "牡丹江", "黑河", "绥化", "heilongjiang", "harbin"]),
    ("吉林", ["吉林", "长春", "四平", "辽源", "通化", "白山", "松原", "白城", "延边", "长白山", "农安", "前郭", "双辽", "磐石", "桦甸", "蛟河", "舒兰", "榆树", "德惠", "jilin", "changchun", "siping", "baicheng", "yanbian"]),
    ("山西", ["山西", "太原", "大同", "阳泉", "长治", "晋城", "朔州", "晋中", "运城", "忻州", "临汾", "吕梁", "黄河", "shanxi", "taiyuan"]),
    ("陕西", ["陕西", "西安", "铜川", "宝鸡", "咸阳", "渭南", "延安", "汉中", "榆林", "安康", "商洛", "农林卫视", "shaanxi", "xi'an", "xian"]),
    ("天津", ["天津", "滨海", "tianjin"]),
    ("贵州", ["贵州", "贵阳", "六盘水", "遵义", "安顺", "毕节", "铜仁", "黔东", "黔南", "黔西", "guizhou", "guiyang"]),
    ("海南", ["海南", "三沙", "海口", "三亚", "儋州", "旅游卫视", "hainan", "haikou", "sansha"]),
    ("甘肃", ["甘肃", "兰州", "嘉峪关", "金昌", "白银", "天水", "武威", "张掖", "平凉", "酒泉", "庆阳", "定西", "陇南", "临夏", "甘南", "gansu", "lanzhou"]),
    ("内蒙古", ["内蒙古", "呼和浩特", "包头", "乌海", "赤峰", "通辽", "鄂尔多斯", "呼伦贝尔", "巴彦淖尔", "乌兰察布", "兴安", "锡林郭勒", "阿拉善", "nei monggol", "inner mongolia", "chifeng"]),
    ("新疆", ["新疆", "xjtv", "乌鲁木齐", "克拉玛依", "吐鲁番", "哈密", "昌吉", "博尔塔拉", "巴音郭楞", "阿克苏", "克孜勒苏", "喀什", "和田", "伊犁", "塔城", "阿勒泰", "兵团", "xinjiang", "urumqi"]),
    ("青海", ["青海", "西宁", "海东", "安多", "qinghai", "ando"]),
    ("宁夏", ["宁夏", "银川", "石嘴山", "吴忠", "固原", "中卫", "ningxia", "yinchuan"]),
    ("西藏", ["西藏", "拉萨", "日喀则", "昌都", "林芝", "山南", "那曲", "xizang", "tibet", "lhasa"]),
])

TW_KEYWORDS = ["台湾", "臺灣", "台视", "臺視", "中视", "中視", "华视", "華視", "民视", "民視", "公视", "公視", "东森", "東森", "中天", "三立", "tvbs", "年代", "壹电视", "壹電視", "非凡", "寰宇", "纬来", "緯來", "八大", "靖天", "爱尔达", "愛爾達", "镜新闻", "鏡新聞", "大爱", "大愛", "好消息", "goodtv", "人间卫视", "唯心", "生命电视"]
HK_KEYWORDS = ["香港", "翡翠", "明珠", "tvb", "无线", "無綫", "港台", "rthk", "hoy", "viutv", "now", "凤凰", "鳳凰", "美亚", "美亞", "天映", "创世", "創世", "耀才", "有线", "有線"]
MO_KEYWORDS = ["澳门", "澳門", "澳视", "澳視", "澳亚", "澳亞", "莲花", "蓮花", "tdm"]


def wrap_proxy(raw_url: str) -> str:
    if raw_url.startswith("/proxy?url="):
        return raw_url
    return "/proxy?url=" + urllib.parse.quote(raw_url, safe="")


def unwrap_proxy(url: str) -> str:
    if url.startswith("/proxy?url="):
        return urllib.parse.unquote(url[len("/proxy?url="):])
    return url


def has_expiring_token(url: str) -> bool:
    low = url.lower()
    return any(k in low for k in EXPIRING_TOKEN_KWS)


def fetch_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_m3u_full(content: str, hint_tag: str):
    out = []
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    cur_name, cur_group, cur_logo = "", "", ""
    grp_re = re.compile(r'group-title="([^"]*)"', re.I)
    logo_re = re.compile(r'tvg-logo="([^"]*)"', re.I)

    for line in lines:
        if line.startswith("#EXTINF:"):
            gm = grp_re.search(line)
            lm = logo_re.search(line)
            cur_group = gm.group(1).strip() if gm else ""
            cur_logo = lm.group(1).strip() if lm else ""
            parts = line.rsplit(",", 1)
            cur_name = parts[1].strip() if len(parts) > 1 else "未知频道"
        elif not line.startswith("#"):
            if line.startswith(("http://", "https://")):
                u = line.split("$")[0].strip()
                if cur_name:
                    out.append((cur_name, cur_group, cur_logo, u, hint_tag))
                    cur_name, cur_group, cur_logo = "", "", ""
            elif "," in line and ("http://" in line or "https://" in line):
                n_part, u_part = line.split(",", 1)
                u = u_part.strip().split("$")[0].strip()
                if u.startswith(("http://", "https://")):
                    out.append((n_part.strip(), "", "", u, hint_tag))
    return out


def normalize_channel_name(name: str) -> str:
    s = re.sub(r"\[.*?\]|\(.*?\)|（.*?）", "", name).strip()
    s = re.sub(r"[-_\s]*(1080[pi]|720p|576[pi]|4k|8k|hd|fhd|uhd|sd|蓝光|超清|高清|标清|备用\d*|线路\d*)$", "", s, flags=re.I).strip()
    m = re.match(r"^cctv[-_\s]*(\d+\+?)(.*)$", s, flags=re.I)
    if m:
        num = m.group(1)
        cctv_titles = {
            "1": "CCTV-1 综合", "2": "CCTV-2 财经", "3": "CCTV-3 综艺", "4": "CCTV-4 中文国际",
            "5": "CCTV-5 体育", "5+": "CCTV-5+ 体育赛事", "6": "CCTV-6 电影", "7": "CCTV-7 国防军事",
            "8": "CCTV-8 电视剧", "9": "CCTV-9 纪录", "10": "CCTV-10 科教", "11": "CCTV-11 戏曲",
            "12": "CCTV-12 社会与法", "13": "CCTV-13 新闻", "14": "CCTV-14 少儿", "15": "CCTV-15 音乐",
            "16": "CCTV-16 奥林匹克", "17": "CCTV-17 农业农村",
        }
        return cctv_titles.get(num, f"CCTV-{num}")
    return s or name.strip()


def classify_channel(name: str, group_title: str, hint_tag: str):
    hay = f"{name} {group_title}".lower()
    if any(w in hay for w in ["成人", "午夜", "情色", "18+", "xxx", "porn", "测试", "更新时间"]):
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", name.strip()):
        return None

    if hint_tag == "MO" or any(k.lower() in hay for k in MO_KEYWORDS):
        return ("港澳台", "澳门")
    if hint_tag == "HK" or any(k.lower() in hay for k in HK_KEYWORDS):
        return ("港澳台", "香港")
    if hint_tag == "TW" or any(k.lower() in hay for k in TW_KEYWORDS):
        return ("港澳台", "台湾")

    if any(w in group_title for w in ["海外", "国际", "欧美", "韩国", "日本", "新加坡", "马来西亚"]):
        if not any(w in hay for w in ["cctv", "cgtn", "央视", "卫视"]):
            return None
    if any(name.startswith(pfx) for pfx in ["日本-", "韩国-", "新加坡-", "美国-", "英国-", "马来西亚-", "泰国-", "越南-"]):
        return None
    if any(w in hay for w in ["arirang", "fox sports", "wion", "voa tv", "mediacorp", "balkan", "pet club"]):
        return None

    if any(k in hay for k in ["cctv", "cgtn", "央视", "中央", "cetv", "中国教育", "风云", "第一剧场", "世界地理", "怀旧剧场", "兵器科技", "女性时尚", "央视文化"]):
        return ("中国大陆", "央视频道")
    if "卫视" in name or "卫视" in group_title:
        return ("中国大陆", "卫视频道")

    for prov, kws in PROVINCE_KEYWORDS.items():
        if prov in group_title:
            return ("中国大陆", prov)
    for prov, kws in PROVINCE_KEYWORDS.items():
        if any(k.lower() in hay for k in kws):
            return ("中国大陆", prov)

    if hint_tag == "CN":
        return ("中国大陆", "其他综合")
    return None


def has_video_pes(ts_bytes: bytes) -> bool:
    if b"ftyp" in ts_bytes[:256] or b"moof" in ts_bytes[:256]:
        return True
    idx = 0
    limit = len(ts_bytes) - 4
    while idx <= limit:
        pos = ts_bytes.find(b"\x00\x00\x01", idx)
        if pos == -1 or pos > limit:
            break
        stream_id = ts_bytes[pos + 3]
        if 0xE0 <= stream_id <= 0xEF:
            return True
        idx = pos + 3
    return False


def verify_direct_hls(raw_url: str, timeout: float = 5.0):
    """真视频流验证 + 分片下载网速实测：返回 (ok, latency_ms, is_https_cors, speed_kbps)"""
    raw_url = unwrap_proxy(raw_url)
    low = raw_url.lower()
    if RAW_IP_RE.match(raw_url):
        return (False, 99999, False, 0)
    if any(low.split("?")[0].endswith(ext) for ext in (".flv", ".mp4", ".mp3")):
        return (False, 99999, False, 0)
    if any(bad in low for bad in FAKE_STREAM_PATTERNS):
        return (False, 99999, False, 0)

    t0 = time.monotonic()
    try:
        origin = urllib.parse.urlsplit(raw_url)
        ref = f"{origin.scheme}://{origin.netloc}/"
        req = urllib.request.Request(raw_url, headers={"User-Agent": UA, "Accept": "*/*", "Referer": ref})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return (False, 99999, False, 0)
            final_url = resp.geturl() or raw_url
            m3u8_cors = resp.headers.get("Access-Control-Allow-Origin", "").strip() == "*"
            raw_bytes = resp.read(16384)
    except Exception:
        return (False, 99999, False, 0)

    m3u8_https_cors = raw_url.startswith("https://") and final_url.startswith("https://") and m3u8_cors
    if not m3u8_https_cors and (NON_STD_PORT_RE.match(raw_url) or NON_STD_PORT_RE.match(final_url)):
        return (False, 99999, False, 0)

    text = raw_bytes.decode("utf-8", errors="ignore").lstrip()
    if not text.startswith("#EXTM3U") or any(bad in text.lower() for bad in FAKE_STREAM_PATTERNS):
        return (False, 99999, False, 0)

    cur_base = final_url
    cur_text = text
    all_https_cors = m3u8_https_cors

    for _ in range(2):
        first_item = None
        seg_dur = 6.0
        for line in cur_text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                dm = EXTINF_DUR_RE.search(s)
                if dm:
                    try:
                        seg_dur = max(1.5, float(dm.group(1)))
                    except Exception:
                        pass
            else:
                first_item = urllib.parse.urljoin(cur_base, s)
                break

        if not first_item or RAW_IP_RE.match(first_item):
            return (False, 99999, False, 0)
        if not all_https_cors and NON_STD_PORT_RE.match(first_item):
            return (False, 99999, False, 0)
        if any(bad in first_item.lower() for bad in FAKE_STREAM_PATTERNS):
            return (False, 99999, False, 0)

        try:
            sp = urllib.parse.urlsplit(first_item)
            req2 = urllib.request.Request(first_item, headers={"User-Agent": UA, "Accept": "*/*", "Referer": f"{sp.scheme}://{sp.netloc}/"})
            with urllib.request.urlopen(req2, timeout=timeout) as resp2:
                if resp2.status not in (200, 206):
                    return (False, 99999, False, 0)
                cur_base = resp2.geturl() or first_item
                seg_cors = resp2.headers.get("Access-Control-Allow-Origin", "").strip() == "*"
                all_https_cors = all_https_cors and first_item.startswith("https://") and cur_base.startswith("https://") and seg_cors
                cl_hdr = resp2.headers.get("Content-Length", "")
                head_16k = resp2.read(16384)
                dl_t0 = time.monotonic()
                body_more = resp2.read(245760)  # 连接建立后实测纯传输吞吐率（排除 DNS/TLS 握手耗时干扰）
                dl_dt = max(0.02, time.monotonic() - dl_t0)
                seg_bytes = head_16k + body_more
        except Exception:
            return (False, 99999, False, 0)

        if not seg_bytes:
            return (False, 99999, False, 0)

        seg_txt = seg_bytes[:4096].decode("utf-8", errors="ignore").lstrip()
        if seg_txt.startswith("#EXTM3U"):
            if any(bad in seg_txt.lower() for bad in FAKE_STREAM_PATTERNS):
                return (False, 99999, False, 0)
            cur_text = seg_bytes.decode("utf-8", errors="ignore")
            continue
        if seg_txt.lower().startswith(("<!doctype", "<html")):
            return (False, 99999, False, 0)
        if not has_video_pes(seg_bytes):
            return (False, 99999, False, 0)

        speed_kbps = int((len(body_more) / 1024.0) / dl_dt) if len(body_more) >= 32768 else 500
        # 若该源不支持浏览器直连（必须经海外 Cloudflare /proxy 中转），淘汰跨网严重限速的卡顿源
        if not all_https_cors and len(body_more) >= 65536:
            if speed_kbps < 160:
                return (False, 99999, False, 0)
            if cl_hdr.isdigit() and int(cl_hdr) > 500000:
                req_kbps = (int(cl_hdr) / 1024.0) / seg_dur
                if req_kbps > 220 and speed_kbps < req_kbps * 0.42:
                    return (False, 99999, False, 0)

        latency = int((time.monotonic() - t0) * 1000)
        return (True, latency, all_https_cors, speed_kbps)

    return (False, 99999, False, 0)


def verify_via_cf_proxy(raw_url: str, timeout: float = 8.5):
    """经由线上 Cloudflare /proxy 端到端校验并测速"""
    raw_url = unwrap_proxy(raw_url)
    if RAW_IP_RE.match(raw_url) or any(b in raw_url.lower() for b in FAKE_STREAM_PATTERNS):
        return (False, 99999, False, 0)
    t0 = time.monotonic()
    cur_url = SITE_ORIGIN + wrap_proxy(raw_url)
    for depth in range(4):
        try:
            req = urllib.request.Request(cur_url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status not in (200, 206):
                    return (False, 99999, False, 0)
                head_16k = resp.read(16384)
                dl_t0 = time.monotonic()
                body_more = resp.read(196608) if depth > 0 else b""
                dl_dt = max(0.02, time.monotonic() - dl_t0)
                chunk = head_16k + body_more
        except Exception:
            return (False, 99999, False, 0)
        if not chunk:
            return (False, 99999, False, 0)
        if depth > 0 and (chunk[0] == 0x47 or b"ftyp" in chunk[:256] or b"moof" in chunk[:256]):
            if not has_video_pes(chunk):
                return (False, 99999, False, 0)
            speed_kbps = int((len(body_more) / 1024.0) / dl_dt) if len(body_more) >= 32768 else 400
            if len(body_more) >= 65536 and speed_kbps < 140:
                return (False, 99999, False, 0)
            return (True, int((time.monotonic() - t0) * 1000), False, speed_kbps)
        text = chunk.decode("utf-8", errors="ignore").lstrip()
        if not text.startswith("#EXTM3U") or any(b in text.lower() for b in FAKE_STREAM_PATTERNS):
            return (False, 99999, False, 0)
        nxt = next((l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")), None)
        if not nxt or any(b in nxt.lower() for b in FAKE_STREAM_PATTERNS):
            return (False, 99999, False, 0)
        cur_url = (SITE_ORIGIN + nxt) if nxt.startswith("/") else (SITE_ORIGIN + wrap_proxy(nxt) if nxt.startswith(("http://", "https://")) else urllib.parse.urljoin(cur_url, nxt))
    return (False, 99999, False, 0)


def rank_key(item):
    """排序优先级：1.免代理HTTPS直连优先 -> 2.永久无过期Token优先 -> 3.实测下载网速高优先 -> 4.首包延迟低优先"""
    lat, is_https_cors, speed_kbps, raw_u = item
    return (
        0 if is_https_cors else 1,
        1 if has_expiring_token(raw_u) else 0,
        -(min(speed_kbps, 4000) // 80),
        lat,
    )


def main():
    t_start = time.monotonic()
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    channels_path = os.path.join(repo_root, "channels.json")
    if not os.path.exists(channels_path):
        channels_path = os.path.abspath("channels.json")

    raw_records = []
    print(f"[INFO] 正在并行抓取 {len(PLAYLIST_SOURCES)} 个国内外开源直播源库...")
    with ThreadPoolExecutor(max_workers=10) as ex:
        fut_map = {ex.submit(fetch_text, u): (tag, u) for tag, u in PLAYLIST_SOURCES}
        for fut in as_completed(fut_map):
            tag, u = fut_map[fut]
            try:
                parsed = parse_m3u_full(fut.result(), tag)
                print(f"  + [{tag}] {u.split('/')[-1]} -> {len(parsed)} 条")
                raw_records.extend(parsed)
            except Exception as e:
                print(f"  - [{tag}] {u.split('/')[-1]} 跳过: {e}")

    pinned_urls = set()
    pinned_cands = {}
    for pdef in PINNED_HK_MO_DEFS:
        cands = list(dict.fromkeys(u for u in pdef["seeds"] if not RAW_IP_RE.match(u)))
        for name, grp, logo, u, tag in raw_records:
            if RAW_IP_RE.match(u) or u in cands or any(b in u.lower() for b in FAKE_STREAM_PATTERNS):
                continue
            hay = f"{name} {u}".lower()
            if any(ex.lower() in hay for ex in pdef["exclude"]):
                continue
            if any(k.lower() in hay for k in pdef["kw"]):
                cands.append(u)
            if len(cands) >= 10:
                break
        pinned_cands[pdef["name"]] = cands
        pinned_urls.update(cands)

    pinned_norm_names = {normalize_channel_name(p["name"]).lower() for p in PINNED_HK_MO_DEFS}
    grouped_channels = OrderedDict()

    for name, grp, logo, u, tag in raw_records:
        if RAW_IP_RE.match(u):
            continue
        low_u = u.lower()
        if any(low_u.split("?")[0].endswith(ext) for ext in (".flv", ".mp4", ".mp3", ".xml", ".gz", ".png", ".jpg")):
            continue
        if any(bad in low_u for bad in FAKE_STREAM_PATTERNS):
            continue

        cat = classify_channel(name, grp, tag)
        if not cat:
            continue
        region, sub_group = cat
        norm_name = normalize_channel_name(name)
        if region == "港澳台" and sub_group in ("香港", "澳门"):
            if any(k.lower() in norm_name.lower() for p in PINNED_HK_MO_DEFS for k in p["kw"]):
                continue
        if norm_name.lower() in pinned_norm_names:
            continue

        key = (region, sub_group, norm_name)
        if key not in grouped_channels:
            grouped_channels[key] = {"icon": logo if logo.startswith("https://") else "", "urls": []}
        if not grouped_channels[key]["icon"] and logo.startswith("https://"):
            grouped_channels[key]["icon"] = logo
        if u not in grouped_channels[key]["urls"] and len(grouped_channels[key]["urls"]) < 8:
            grouped_channels[key]["urls"].append(u)

    all_probe_urls = set(pinned_urls)
    for info in grouped_channels.values():
        all_probe_urls.update(info["urls"])

    print(f"[INFO] 归类完成：置顶核心台 {len(PINNED_HK_MO_DEFS)} 个，全国省市及台港澳扩展台 {len(grouped_channels)} 个（共 {len(all_probe_urls)} 条候选流）。开始并发真流测速...")

    # 第一轮：全部候选流走直连+CORS+测速校验（可识别出免代理 HTTPS+CORS 极速直连源）
    probe_map = {}
    with ThreadPoolExecutor(max_workers=48) as ex:
        futs = {ex.submit(verify_direct_hls, u): u for u in all_probe_urls}
        for f in as_completed(futs):
            probe_map[futs[f]] = f.result()

    # 第二轮：置顶核心台中直连未过的候选，补充走线上 /proxy 端到端校验
    retry_pinned = [u for u in pinned_urls if not probe_map.get(u, (False,))[0]]
    if retry_pinned:
        with ThreadPoolExecutor(max_workers=12) as ex:
            futs = {ex.submit(verify_via_cf_proxy, u): u for u in retry_pinned}
            for f in as_completed(futs):
                res = f.result()
                if res[0]:
                    probe_map[futs[f]] = res

    final_channels = []

    # 组装置顶港澳核心台
    for pdef in PINNED_HK_MO_DEFS:
        valid = []
        for u in pinned_cands[pdef["name"]]:
            ok, lat, is_https_cors, spd = probe_map.get(u, (False, 99999, False, 0))
            if ok:
                valid.append((lat, is_https_cors, spd, u))
        if not valid:
            continue
        if pdef.get("keep_seed_first"):
            seeds_set = set(pdef["seeds"])
            seed_items = [x for x in valid if x[3] in seeds_set]
            other_items = sorted([x for x in valid if x[3] not in seeds_set], key=rank_key)
            valid = seed_items + other_items
        else:
            valid.sort(key=rank_key)

        pool = []
        for _, is_https_cors, _, raw_u in valid[:5]:
            chosen = raw_u if is_https_cors else wrap_proxy(raw_u)
            if chosen not in pool:
                pool.append(chosen)

        final_channels.append({
            "name": pdef["name"],
            "region": pdef["region"],
            "group": pdef["group"],
            "sub": f"{pdef['group']} · {pdef['sub']} ({len(pool)}源)",
            "icon": pdef["icon"],
            "kw": pdef["kw"][:2],
            "url": pool[0],
            "pool": pool,
        })

    # 组装全国各省市 + 台湾/港澳扩展台
    group_order = ["香港", "澳门", "台湾", "央视频道", "卫视频道"] + list(PROVINCE_KEYWORDS.keys()) + ["其他综合"]
    order_idx = {g: idx for idx, g in enumerate(group_order)}

    temp_items = []
    for (region, sub_group, norm_name), info in grouped_channels.items():
        valid = []
        for u in info["urls"]:
            ok, lat, is_https_cors, spd = probe_map.get(u, (False, 99999, False, 0))
            if ok:
                valid.append((lat, is_https_cors, spd, u))
        if not valid:
            continue
        valid.sort(key=rank_key)

        pool = []
        direct_cnt = 0
        for _, is_https_cors, _, raw_u in valid[:5]:
            chosen = raw_u if is_https_cors else wrap_proxy(raw_u)
            if chosen not in pool:
                pool.append(chosen)
                if is_https_cors:
                    direct_cnt += 1

        mode_hint = "含免代理直连" if direct_cnt > 0 else "测速优选"
        temp_items.append((
            order_idx.get(sub_group, 999),
            norm_name,
            {
                "name": norm_name,
                "region": region,
                "group": sub_group,
                "sub": f"{sub_group} · {mode_hint} ({len(pool)}源)",
                "icon": info["icon"] or "icon-192.png",
                "kw": [norm_name],
                "url": pool[0],
                "pool": pool,
            }
        ))

    temp_items.sort(key=lambda x: (x[0], x[1]))
    final_channels.extend(item[2] for item in temp_items)

    if not final_channels:
        print("[WARN] 未获取到可用频道，跳过覆盖。")
        return

    with open(channels_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(final_channels, ensure_ascii=False, indent=2) + "\n")

    stats = OrderedDict()
    for c in final_channels:
        g = f"{c['region']}-{c['group']}"
        stats[g] = stats.get(g, 0) + 1
    elapsed = int(time.monotonic() - t_start)
    print(f"[DONE] 耗时 {elapsed}s，共生成 {len(final_channels)} 个测速优选频道！分类统计：")
    for k, v in stats.items():
        print(f"  {k}: {v} 台")


if __name__ == "__main__":
    main()
