"""
Ticketmaster Discovery API 适配器（国际演出真实数据源）。

- 免费、官方、合规：https://developer.ticketmaster.com/ （注册即得 Consumer Key）。
- 覆盖美/加/墨/澳/新/英/爱及欧洲，约 23 万场在售演出；**不含中国大陆演出**。
- 返回结构化 JSON：演出名、艺人、场馆、城市、开售/预售时间、状态(在售/取消/延期)、购票链接。
- 本模块把 Ticketmaster 事件归一化为与 Concert 模型一致的字典，供 sync.py 落地。
- 若未配置 API Key（config.TICKETMASTER_API_KEY 为空），fetch_ticketmaster_concerts 直接返回 []，
  系统自动降级为「仅策展式中国演出清单」，不影响其他功能。
"""
import urllib.request
import urllib.parse
import json
from datetime import datetime

from ..config import (
    TICKETMASTER_API_KEY,
    TICKETMASTER_COUNTRY,
    TICKETMASTER_KEYWORDS,
    TICKETMASTER_PAGE_SIZE,
)

BASE_URL = "https://app.ticketmaster.com/discovery/v2/events.json"
MAX_PER_SYNC = 200  # 单次同步最多落库的 Ticketmaster 演出数，避免无限增长


def _fetch_page(keyword: str, page: int, timeout: int = 15) -> dict:
    params = {
        "apikey": TICKETMASTER_API_KEY,
        "countryCode": TICKETMASTER_COUNTRY,
        "keyword": keyword,
        "size": TICKETMASTER_PAGE_SIZE,
        "page": page,
        "sort": "date,asc",  # 越早的演出越靠前，优先拿到即将开售/开唱的
    }
    url = BASE_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "ConcertRecommender/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def _parse_event(ev: dict) -> dict | None:
    """把单个 Ticketmaster 事件归一化为 Concert 字典；无效/已取消则返回 None。"""
    try:
        # 跳过已取消/已延期
        status = (ev.get("dates", {}) or {}).get("status", {}) or {}
        if status.get("code") in ("cancelled", "postponed"):
            return None

        # 时间
        d = ev.get("dates", {}).get("start", {})
        local_date = d.get("localDate")
        local_time = d.get("localTime", "19:30:00")
        if not local_date:
            return None
        try:
            start_time = datetime.strptime(f"{local_date} {local_time}", "%Y-%m-%d %H:%M:%S")
        except Exception:
            start_time = datetime.strptime(local_date, "%Y-%m-%d")

        # 艺人 / 演出名
        name = ev.get("name", "")
        attractions = (ev.get("_embedded", {}) or {}).get("attractions", []) or []
        artist = attractions[0].get("name", "") if attractions else name

        # 场馆 / 城市 / 州省
        venue_obj = (ev.get("_embedded", {}) or {}).get("venues", [{}])[0] if (ev.get("_embedded", {}) or {}).get("venues") else {}
        venue = venue_obj.get("name", "")
        city = (venue_obj.get("city") or {}).get("name", "")
        state = (venue_obj.get("state") or {}).get("stateCode", "") or (venue_obj.get("state") or {}).get("name", "")
        country = (venue_obj.get("country") or {}).get("countryCode", TICKETMASTER_COUNTRY)

        # 分类映射：音乐类统一归为「演唱会」
        category = "演唱会"

        # 开售/预售信息，用于简介
        sales = ev.get("sales", {}) or {}
        onsale = (sales.get("public") or {}).get("startDateTime")
        presale = None
        if sales.get("presales"):
            presale = sales["presales"][0].get("startDateTime")
        parts = [f"{artist or name} 海外巡演登陆 {city}。"]
        if presale:
            parts.append("预售已开启，购票链接跳转 Ticketmaster 官方页面。")
        elif onsale:
            parts.append("公开售票中，购票链接跳转 Ticketmaster 官方页面。")
        description = "".join(parts)

        return {
            "title": name,
            "artist": artist,
            "province": state or country,  # 国际演出没有「省」，用州/国家代码占位
            "city": city,
            "venue": venue,
            "category": category,
            "price_tier": "",  # Ticketmaster 价格字段近年多缺失，留空由前端显示「以官方为准」
            "start_time": start_time,
            "description": description,
            "poster_url": "",
            "platform": "Ticketmaster",
            "ticket_url": ev.get("url", ""),  # 官方购票页
            "duration": "",
            "language": "多语种 / English",
            "status": "active",
            "source": "ticketmaster",
            "source_id": "tm_" + str(ev.get("id", "")),
        }
    except Exception:
        return None


def fetch_ticketmaster_concerts() -> list[dict]:
    """
    拉取 Ticketmaster 国际演出，返回归一化后的 Concert 字典列表。
    任意异常（无 key / 网络失败 / 限流）都安全降级为 []。
    """
    if not TICKETMASTER_API_KEY:
        return []
    results = []
    seen_ids = set()
    try:
        for kw in TICKETMASTER_KEYWORDS:
            if len(results) >= MAX_PER_SYNC:
                break
            for page in range(0, 3):  # 最多翻 3 页
                try:
                    data = _fetch_page(kw, page)
                except Exception:
                    break
                events = (data.get("_embedded", {}) or {}).get("events", []) or []
                if not events:
                    break
                for ev in events:
                    item = _parse_event(ev)
                    if not item:
                        continue
                    if item["source_id"] in seen_ids:
                        continue
                    seen_ids.add(item["source_id"])
                    results.append(item)
                    if len(results) >= MAX_PER_SYNC:
                        break
                # 该关键词已无更多页
                if page + 1 >= data.get("page", {}).get("totalPages", 1):
                    break
    except Exception:
        # 任何意外（限流 429、网络、JSON 异常）都返回已拿到的结果或空列表
        pass
    return results
