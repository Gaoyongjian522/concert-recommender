# -*- coding: utf-8 -*-
"""大河票务在线增量采集器（每次启动 / 每次打开首页时后台运行）。

为什么需要它：
    库里原有的 200 场演出是「一次性导入的静态切片」，导入口径为「17 个重点城市 +
    品类均衡」，福州、三明等城市被结构性排除。只要不重新抓取，无论怎么刷新页面
    都不会出现新演出。本模块负责真正去票务站拉最新在售/预售场次。

三个入口：
    1) 品类列表页   /yanchupiaowu1/{cat}/?page=N
       —— 每页 15 条，标题前缀直接带【城市】，用于发现新演出。
    2) 站内搜索     /search_new?keyword=X&fenlei=1
       —— 结构化返回「【城市】标题」+ 详情链接，用于定向核验某位艺人。
    3) 演出详情页   /yanchupiaowu1/{cat}/{id}.html
       —— 补齐演出时间、场馆、各档票价（列表页没有这些）。

工程约束：
    - 单线程串行 + 固定间隔，避免给票务站造成压力；
    - 只对「库中不存在」的演出抓详情，控制单次耗时（默认上限 40 场）；
    - 任意一条失败只跳过该条，不中断整轮采集；
    - 幂等：source_id = "dh_" + md5(城市|标题|日期)，重复抓取不会产生重复记录。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Iterable

from .regions import norm_city, province_of

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
BASE = "https://www.dahepiao.com"
LIST_TMPL = BASE + "/yanchupiaowu1/{cat}/"
SEARCH_URL = BASE + "/search_new"

# 品类路径 -> 兜底品类（标题里识别不出时使用）
CATS = {
    "ych": None,       # 演唱会（按标题再细分）
    "yyh": "演唱会",    # 演唱会（另一入口）
    "yyj": "音乐节",
    "hj": "话剧",
    "wudao": "芭蕾舞剧",
    "xiqu": "戏曲",
    "xs": "相声",
}

# 非演出频道/标题黑名单：大河票务除演出外还有「展览休闲」等栏目，
# 列表页正则 [a-z]+ 会把 /zhanlanxiuxian/ 的车展、宠物博览会也抓进来，
# 这些不是演出，混进推荐会破坏数据可信度。在两个入口统一拦掉。
_NON_SHOW_CHANNELS = ("zhanlanxiuxian", "zhanlan", "xiuxian", "expo", "huizhan")
_NON_SHOW_TITLE = re.compile(
    r"(展览会|汽车展|车展|博览会|展销会|交易会|宠物展|动漫展|漫展|"
    r"运动|马拉松|电影节|旅游节|美食节|啤酒节|灯会|庙会|"
    r"汽车展销|房产|家居展|婚博会)"
)

# 品类关键词，按优先级排列（「音乐剧」必须早于泛化的「剧」）
_CATEGORY_HINTS = [
    ("话剧", ["话剧", "舞台剧"]),
    ("音乐剧", ["音乐剧"]),
    ("芭蕾舞剧", ["芭蕾", "舞剧"]),
    ("戏曲", ["戏曲", "京剧", "昆曲", "越剧", "黄梅戏", "豫剧", "评剧", "川剧"]),
    ("相声", ["相声", "德云社"]),
    ("脱口秀", ["脱口秀", "开放麦", "单口喜剧"]),
    ("音乐节", ["音乐节", "草莓", "迷笛", "音乐节", "嘉年华", "音乐季"]),
    ("Livehouse", ["livehouse", "live house"]),
    ("演唱会", ["演唱会", "巡回", "巡演", "音乐剧", "音乐会", "专场", "live"]),
]

# 标题里出现这些词就算「巡演/品类词」，用于从标题中切出艺人名
_CUT_WORDS = (
    "演唱会", "巡回", "巡演", "音乐会", "音乐剧", "话剧", "相声", "脱口秀",
    "戏曲", "音乐节", "巡礼", "专场", "LIVE", "Live", "live", "世界巡回",
    "致敬", "纪念", "群星", "拼盘", "嘉年华",
)


def _get(url: str, timeout: int = 10) -> str:
    """带浏览器 UA 的 GET，自动解 gzip；失败返回空串（由调用方降级）。

    超时取 10 秒而非 20 秒：票务站偶尔有个别页面长时间不响应，
    若按 20 秒计，40 个详情页最坏会拖到十几分钟，把同步卡死。
    """
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body.decode("utf-8", "ignore")
    except Exception:
        return ""


def _text_of(html: str) -> str:
    """把 HTML 压成以 | 分隔的纯文本，便于用正则定位「字段：值」。"""
    h = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    h = re.sub(r"<style[\s\S]*?</style>", " ", h, flags=re.I)
    h = re.sub(r"<br\s*/?>", "\n", h, flags=re.I)
    h = re.sub(r"</(p|div|li|h\d|tr|td)>", "\n", h, flags=re.I)
    t = re.sub(r"<[^>]+>", "|", h)
    t = t.replace("\u3000", " ").replace("&nbsp;", " ")
    return re.sub(r"[ \t]+", " ", t)


def _norm_title(title: str) -> str:
    """去掉标题里的【城市】前缀与多余符号，保留可用于展示的演出名。"""
    t = re.sub(r"^【[^】]{1,10}】", "", (title or "").strip())
    t = re.sub(r"[✅⭐️🎫📆⏰📍]", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -—·|")
    return t[:110]


def _city_of(list_title: str) -> str:
    """从「【福州】xxx」前缀取城市；取不到返回空串。"""
    m = re.match(r"【([^】]{2,6})】", (list_title or "").strip())
    return norm_city(m.group(1)) if m else ""


def _parse_artist(title: str, city: str) -> str:
    """从演出标题里剥出艺人/演出主体名，供协同过滤与内容过滤使用。

    规则：去城市前缀 -> 去年份 -> 截到第一个「品类/巡演词」-> 去书名号后的修饰。
    例如「2026张韶涵「玩家」巡回演唱会-福州站」-> 「张韶涵」。
    """
    t = _norm_title(title)
    t = re.sub(rf"^{re.escape(city)}[·\-—]?", "", t) if city else t
    t = re.sub(r"^\d{4}年?", "", t)
    cut = len(t)
    for w in _CUT_WORDS:
        i = t.find(w)
        if 0 < i < cut:
            cut = i
    a = re.split(r"[《【「“（(]", t[:cut])[0]
    a = a.strip(" -—·:：•·")
    # 去掉尾部的年份（「关心妍2027」-> 「关心妍」），否则艺人标签会带噪声
    a = re.sub(r"(19|20)\d{2}$", "", a).strip(" -—·:：")
    return (a if len(a) >= 2 else t[:16])[:40]


def _category_of(title: str, default: str | None = None) -> str:
    """按标题关键词判定品类；判定不出时用分类页兜底值，最后回落演唱会。"""
    text = (title or "").lower()
    for cat, kws in _CATEGORY_HINTS:
        for k in kws:
            if k.lower() in text:
                return cat
    return default or "演唱会"


def _parse_datetime(raw: str) -> datetime | None:
    """解析票务站多种时间写法：2026.12.12 周六 19:00 / 2026-12-12 19:00 / 2026年12月12日。"""
    if not raw:
        return None
    s = raw.strip()
    m = re.search(
        r"(\d{4})[.\-/年](\d{1,2})[.\-/月](\d{1,2})日?(?:\s*(?:周[一二三四五六日天])?\s*(\d{1,2})[:：](\d{2}))?",
        s,
    )
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 19
        mm = int(m.group(5)) if m.group(5) else 30
        return datetime(y, mo, d, hh, mm)
    except Exception:
        return None


def _price_tier(prices: list[int]) -> str:
    """票价档位：以最低价为基准，与既有数据口径保持一致。"""
    if not prices:
        return "中"
    p = min(prices)
    return "低" if p < 300 else ("中" if p < 800 else "高")


def _sessions(start: datetime) -> str:
    """场次明细：一场演出可能连开多天，这里至少写当天一场。"""
    wd = "周" + "一二三四五六日"[start.weekday()]
    return json.dumps(
        [{"date": start.strftime("%Y-%m-%d"), "weekday": wd,
          "time": start.strftime("%H:%M"), "note": ""}],
        ensure_ascii=False,
    )


def _price_tiers(prices: list[int]) -> str:
    """票价档位明细：低于中位价记看台，其余记内场，供详情页展示。"""
    if not prices:
        return "[]"
    mid = prices[len(prices) // 2]
    return json.dumps(
        [{"zone": f"票档{i + 1}（{p}元）", "area": "看台" if p <= mid else "内场",
          "price": p, "note": ""} for i, p in enumerate(prices)],
        ensure_ascii=False,
    )


def _list_page_items(cat: str, page: int) -> list[tuple[str, str]]:
    """抓取某个品类列表页，返回 [(详情页 URL, 列表标题)]。"""
    url = LIST_TMPL.format(cat=cat) if page == 1 else LIST_TMPL.format(cat=cat) + f"?page={page}"
    html = _get(url)
    if not html:
        return []
    raw = re.findall(
        r'<a[^>]+href="(https://www\.dahepiao\.com/yanchupiaowu1/[a-z]+/\d+\.html)"[^>]*>([^<]{6,90})</a>',
        html,
    )
    out, seen = [], set()
    for u, t in raw:
        t = re.sub(r"\s+", " ", t).strip()
        if not t or t in ("立即预订", "立即预定") or u in seen:
            continue
        seen.add(u)
        out.append((u, t))
    return out


def search_items(keyword: str) -> list[tuple[str, str]]:
    """站内搜索某关键词（艺人名/演出名），返回 [(详情页 URL, 标题)]。

    用于「用户刚搜过的艺人」与「库里高频艺人」的定向核验：
    列表页按站点排序可能永远刷不到某位艺人，但搜索一定命中。
    """
    if not keyword:
        return []
    url = f"{SEARCH_URL}?keyword={urllib.parse.quote(keyword)}&fenlei=1"
    html = _get(url)
    if not html:
        return []
    raw = re.findall(
        r'href="(https?://www\.dahepiao\.com/yanchupiaowu1/[a-z]+/\d+\.html)"[^>]*>([^<]{6,90})</a>',
        html,
    )
    out, seen = [], set()
    for u, t in raw:
        t = re.sub(r"\s+", " ", t).strip()
        if not t or u in seen:
            continue
        seen.add(u)
        out.append((u, t))
    return out


def parse_detail(url: str, list_title: str, default_cat: str | None = None) -> dict | None:
    """抓详情页并归一化为 Concert 字典；字段不全或已过期的返回 None。"""
    # 非演出拦截：频道路径（如 /zhanlanxiuxian/）或标题含展会/车展等词，直接跳过
    path = urllib.parse.urlparse(url).path.lower()
    if any(ch in path for ch in _NON_SHOW_CHANNELS):
        return None
    if _NON_SHOW_TITLE.search(list_title or ""):
        return None
    html = _get(url)
    if not html:
        return None
    text = _text_of(html)
    # 正文前 200 字里出现车展/展会等词也算非演出（列表标题可能写得像演出）
    if _NON_SHOW_TITLE.search(text[:200]):
        return None

    m = re.search(r"演出时间[：:|]*\s*([^|]{6,40})", text)
    start = _parse_datetime(m.group(1)) if m else None
    if not start or start <= datetime.now():
        return None  # 已开演的入不了库（生命周期由 start_time 决定）

    city = _city_of(list_title)
    if not city:
        cm = re.search(r"【([^】]{2,6})】", text)
        city = norm_city(cm.group(1)) if cm else ""
    if not city:
        return None
    province = province_of(city)

    # 场馆：详情页常写成「福州 福州海峡奥体中心体育场」（城市名重复前缀），需去重
    venue = ""
    vm = re.search(r"演出场馆[：:|]*([\s\S]{0,80}?)(?:演出时长|演出票价|选择票价|温馨提示)", text)
    if vm:
        raw = re.sub(r"[|\s\xa0]+", "", vm.group(1))
        if raw.startswith(city):
            raw = raw[len(city):]
        if raw.startswith(city):
            raw = raw[len(city):]
        venue = raw[:80]

    prices: list[int] = []
    pm = re.search(r"演出票价[：:|]*\s*([^|\n]{2,80})", text)
    if pm:
        prices = sorted({
            int(x) for x in re.findall(r"(\d{2,5})", pm.group(1))
            if 50 <= int(x) <= 20000
        })

    if not venue or not prices:
        return None  # 缺场馆或缺票价的不入库，避免污染「真实数据」口径

    title = _norm_title(list_title)
    artist = _parse_artist(title, city)
    category = _category_of(title, default_cat)
    # 详情页 URL 才是这场演出的稳定唯一标识。
    # 同一场演出在不同抓取轮次里，标题常被写成「爱·永恒—理查德·克莱德曼…」或
    # 「理查德·克莱德曼钢琴音乐会成都站」，用「城市|标题|时间」做哈希会产生两个
    # source_id，同一场就被写成两条记录（首页会重复展示）。
    sid = "dh_" + hashlib.md5(url.encode("utf-8")).hexdigest()[:16]

    return {
        "title": title,
        "artist": artist,
        "province": province,
        "city": city,
        "venue": venue,
        "category": category,
        "price_tier": _price_tier(prices),
        "start_time": start,
        "description": f"{title}，{start:%Y年%m月%d日 %H:%M} 于{city}{venue}演出。",
        "poster_url": "",
        "platform": "大河票务",
        "ticket_url": url,
        "duration": "",
        "language": "中文",
        "status": "active",
        "source": "real_dahe",
        "source_id": sid,
        "sessions": _sessions(start),
        "price_tiers": _price_tiers(prices),
        "source_url": url,
        "verified": 1,
        "sale_platform": "大河票务",
        "sale_start_time": None,
    }


def collect(
    known_keys: Iterable[tuple[str, str]],
    page_start: int = 1,
    page_span: int = 6,
    max_detail: int = 40,
    keywords: Iterable[str] = (),
    city_keywords: Iterable[str] = (),
    interval: float = 0.45,
    budget_sec: float = 180,
) -> dict:
    """执行一轮增量采集。

    参数：
        known_keys:   库中已有演出的 (城市, 标题前12字) 集合，用于跳过重复详情请求
        page_start:   本轮起始页（由调用方轮转，避免每次都抓同一批）
        page_span:    本轮抓多少页（每页约 15 条）
        max_detail:   单轮最多抓多少个详情页（控制耗时）
        keywords:     需要定向核验的艺人名/演出名
        city_keywords: 需要重点补齐的城市名（如「福州」「三明」）

    为什么城市定向排在最前：
        列表页按「最新上架」排序，一座城市的演出可能排在几十页之后，
        单轮翻 6 页永远刷不到。而站内搜索「福州」能一次拿到该市全部在售场次，
        所以先把有限详情配额留给「城市/艺人定向」命中的结果。

    返回：
        {"rows": [...], "scanned": 列表页扫描条数, "searched": 搜索命中条数,
         "detail_ok": 成功解析数, "detail_fail": 失败数, "pages": 抓取的页码}
    """
    known = set(known_keys or ())
    seen_url: set[str] = set()
    pages: list[int] = []
    # 单轮总时长预算：无论候选有多少，到点即收工，保证「打开页面触发」的同步
    # 不会因为个别页面慢响应而无限期挂住（剩余候选留到下一轮继续）。
    deadline = time.time() + max(30.0, budget_sec)

    # 1) 城市定向 + 艺人定向（优先级最高）
    targeted: list[tuple[str, str, str | None]] = []
    searched = 0
    for kw in list(city_keywords) + list(keywords):
        if time.time() > deadline:
            break
        for u, t in search_items(kw):
            searched += 1
            if u in seen_url:
                continue
            if not _city_of(t):
                continue  # 搜索会混入无关推荐，无【城市】前缀的直接丢弃
            seen_url.add(u)
            targeted.append((u, t, None))
        time.sleep(interval)

    # 2) 列表页轮转（用于发现新上架演出，补充定向搜索覆盖不到的品类）
    scanned_pages: list[tuple[str, str, str | None]] = []
    for offset in range(page_span):
        if time.time() > deadline:
            break
        page = page_start + offset
        for cat, dcat in CATS.items():
            for u, t in _list_page_items(cat, page):
                if u in seen_url:
                    continue
                seen_url.add(u)
                scanned_pages.append((u, t, dcat))
            time.sleep(interval * 0.4)
        pages.append(page)
        time.sleep(interval)

    scanned = len(scanned_pages)
    candidates = targeted + scanned_pages

    # 3) 详情页：只抓「库中还没有」的，且不超过上限与时长预算
    rows, detail_fail, used = [], 0, 0
    for u, t, dcat in candidates:
        if used >= max_detail or time.time() > deadline:
            break
        city = _city_of(t)
        if not city:
            continue
        key = (city, re.sub(r"\W", "", _norm_title(t))[:12])
        if key in known:
            continue  # 已入库，跳过详情请求以节省时间
        used += 1
        row = parse_detail(u, t, dcat)
        if row:
            rows.append(row)
            known.add(key)  # 同轮内去重（同一演出可能出现在多个分类页）
        else:
            detail_fail += 1
        time.sleep(interval)

    return {
        "rows": rows,
        "scanned": scanned,
        "searched": searched,
        "targeted": len(targeted),
        "detail_ok": len(rows),
        "detail_fail": detail_fail,
        "pages": pages,
        "candidates": scanned + searched,
        # 是否因时长预算被截断：截断时剩余候选会在下一轮继续，不影响正确性
        "budget_hit": time.time() > deadline,
    }
