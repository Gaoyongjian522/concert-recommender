# -*- coding: utf-8 -*-
"""实时同步编排器：每次启动 / 每次打开首页都拉取最新演出。

数据源（按可信度从高到低）：
    1) verified_seeds  已人工核实的地方演出（票务站未收录的那类），最高保护级；
    2) live_crawler    大河票务列表页轮转 + 站内搜索 + 详情页，主力增量；
    3) city_probe      火山引擎联网检索，按城市定向补长尾地方演出（可选，需 API Key）；
    4) ticketmaster    国际演出官方 API（可选，未配 Key 自动跳过）。

三条运行保证：
    - 全局锁：同一时刻只允许一轮同步，避免「启动触发」与「打开页面触发」并发抓站；
    - 冷却窗口：距上次同步不足 COOLDOWN 分钟时直接复用上次结果，不打第三方站点；
    - 失败隔离：任一数据源异常只影响自身，其余照常入库，且不阻塞 Web 服务启动。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

from ..config import TICKETMASTER_API_KEY, VOLCENGINE_ARK_API_KEY
from ..models import Concert
from ..series import norm_title, same_series
from .generator import featured_concert_dicts
from .ticketmaster import fetch_ticketmaster_concerts

# 同步状态文件：记录上次同步时间、报表与轮转游标，重启后仍可续上进度
_STATE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), ".sync_state.json")

_lock = threading.Lock()          # 全局同步锁
_state_lock = threading.Lock()    # 状态读写锁
_running = False                  # 是否已有同步在进行
_started_at: datetime | None = None


def _today():
    return datetime.now().date()


# --------------------------------------------------------------------------
# 状态持久化
# --------------------------------------------------------------------------
def _load_state() -> dict:
    """读取同步状态；文件缺失/损坏时返回默认结构（不影响功能）。"""
    try:
        with open(_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "last_sync_at": None,
            "last_report": {},
            "page_cursor": 1,
            "city_cursor": 0,
            "sync_count": 0,
        }


def _save_state(state: dict) -> None:
    try:
        with open(_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("[sync] 状态写入失败：", e)


def _cooldown_minutes() -> int:
    try:
        return max(0, int(os.getenv("SYNC_COOLDOWN_MINUTES", "20")))
    except Exception:
        return 20


def _page_span() -> int:
    try:
        return max(1, int(os.getenv("SYNC_PAGE_SPAN", "6")))
    except Exception:
        return 6


def _max_detail() -> int:
    try:
        return max(1, int(os.getenv("SYNC_MAX_DETAIL", "40")))
    except Exception:
        return 40


def _probe_enabled() -> bool:
    """城市定向检索开关。

    该能力依赖火山引擎方舟联网搜索，按调用量计费。未充值/无额度时接口返回 403，
    因此默认关闭（SYNC_PROBE_ENABLED=0），避免每次同步都白等两次超时。
    充值后把它设为 1 即可启用，其余抓取链路不受影响。
    """
    return os.getenv("SYNC_PROBE_ENABLED", "0") == "1"


def _probe_count() -> int:
    if not _probe_enabled():
        return 0
    try:
        return max(0, int(os.getenv("SYNC_PROBE_CITIES", "2")))
    except Exception:
        return 2


def _city_kw_count() -> int:
    """每次增量同步定向搜索多少个城市（轮转，几轮即可覆盖全部城市）。"""
    try:
        return max(1, int(os.getenv("SYNC_CITY_KEYWORDS", "6")))
    except Exception:
        return 6


def _probe_budget() -> dict:
    """今日调用预算与冷却城市数，供状态接口展示（火山按量计费，需要看得见）。"""
    try:
        from .city_probe import budget_snapshot
        return budget_snapshot()
    except Exception:
        return {}


def sync_state() -> dict:
    """对外暴露的同步状态快照（供 /api/sync/status 使用）。"""
    st = _load_state()
    last = st.get("last_sync_at")
    cooldown = _cooldown_minutes()
    next_allowed = None
    if last:
        try:
            next_allowed = (
                datetime.fromisoformat(last) + timedelta(minutes=cooldown)
            ).isoformat(timespec="seconds")
        except Exception:
            next_allowed = None
    return {
        "running": _running,
        "started_at": _started_at.isoformat(timespec="seconds") if _started_at else None,
        "last_sync_at": last,
        "next_allowed_at": next_allowed,
        "cooldown_minutes": cooldown,
        "sync_count": st.get("sync_count", 0),
        "page_cursor": st.get("page_cursor", 1),
        "last_report": st.get("last_report", {}),
        "sources": {
            "dahe_crawler": True,
            "verified_seeds": True,
            # 三态：off=未开启（默认，未充值额度）/ on=已开启 / no_key=未配置 Key
            "city_probe": (
                "on" if (_probe_enabled() and VOLCENGINE_ARK_API_KEY)
                else ("no_key" if not VOLCENGINE_ARK_API_KEY else "off")
            ),
            "ticketmaster": bool(TICKETMASTER_API_KEY),
        },
        "probe_budget": _probe_budget(),
    }


# --------------------------------------------------------------------------
# 入库
# --------------------------------------------------------------------------
def mark_expired(db) -> int:
    """把已开演（start_time 已过）的演出标记为 ended，实现「演出结束即下架」。

    用「精确到分钟」比较而不是只比日期：今晚 19:30 的演出，到点就该从列表消失。
    """
    now = datetime.now()
    n = 0
    for c in db.query(Concert).filter(Concert.status == "active").all():
        if c.start_time and c.start_time <= now:
            c.status = "ended"
            n += 1
    if n:
        db.commit()
    return n


def _venue_key(name: str, city: str = "") -> str:
    """场馆名归一：去掉括号说明、标点，以及开头的城市前缀。

    城市前缀必须去掉，否则「成都五粮液文化体育中心」与「五粮液文化体育中心」
    会被当成两个不同场馆——成都王嘉尔那两条重复入库就是这么漏掉的。
    """
    s = re.sub(r"[（(][^）)]*[）)]", "", name or "")
    s = re.sub(r"[\s\-—–·、,，.。:：]", "", s)
    c = (city or "").strip()
    if c:
        for p in (c, c + "市"):
            if p and s.startswith(p) and len(s) > len(p) + 2:
                s = s[len(p):]
                break
    return s


def _artist_core(name: str, city: str = "") -> str:
    """艺人名归一：只保留中文，去掉城市名、英文、数字与巡演修饰。

    「王嘉尔 JACKSON WANG MAGICMAN 2 WORLD TOUR」与「王嘉尔魔术师2」
    归一后都能落到「王嘉尔…」上，从而认出是同一人。
    """
    s = name or ""
    c = (city or "").strip()
    if c:
        s = s.replace(c, "")
    return re.sub(r"[^\u4e00-\u9fa5]", "", s)


def _same_artist(a: str, b: str, city: str = "") -> bool:
    """判断两个艺人字段是否指向同一人（仅在「同城 + 同日 + 同场馆」前提下调用）。

    允许中英文混写（王嘉尔 / JACKSON WANG）、带巡演名（王嘉尔魔术师2）、
    带城市后缀（黎明深圳）等写法差异，但要求至少有 2 个连续汉字重合，
    避免把同馆同日的两场不同艺人（周传雄 / 欧阳娜娜）误判为重复。
    """
    ca, cb = _artist_core(a, city), _artist_core(b, city)
    if len(ca) < 2 or len(cb) < 2:
        return False
    short, long = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    if short in long:
        return True
    # 取较短者的最长公共子串，长度 ≥2 即认为是同一人
    for n in range(len(short) - 1, 2, -1):
        for i in range(len(short) - n + 1):
            if short[i:i + n] in long:
                return True
    return False


def _find_existing(db, data: dict):
    """五层定位，逐层放宽，避免同一场演出被重复插入。

    1) source_id 精确命中（同一数据源重复抓取）；
    2) 来源详情页 URL + 同城 + 同日（标题被票务站改写时最可靠的一层）；
    3) 标题 + 城市 + 艺人（外部源与本地记录字段一致时）；
    4) 标题 + 城市 + 开演日期相差 ≤1 天（艺人名被不同站写成不同形式时兜底）；
    5) 城市 + 艺人 + 同一天（种子数据与抓取数据的标题写法不同，如
       「2026张韶涵「玩家」巡回演唱会-福州站」vs「张韶涵巡回演唱会福州站」）；
    6) 城市 + 同日 + 同场馆 + 标题属于同一系列（最后一道闸）。
    """
    sid = data.get("source_id")
    if sid:
        hit = db.query(Concert).filter(Concert.source_id == sid).first()
        if hit:
            return hit

    title, city = data.get("title"), data.get("city")
    if not title or not city:
        return None

    start = data.get("start_time")

    # 第 2 层：来源页面。同一篇新闻稿可能介绍多场演出，所以必须叠加城市与日期，
    # 否则会把同城不同场次错认成同一场，后续更新会把前一场的信息覆盖掉。
    url = (data.get("source_url") or "").strip()
    if url and start:
        day0 = datetime.combine(start.date(), datetime.min.time())
        hit = (
            db.query(Concert)
            .filter(Concert.source_url == url, Concert.city == city)
            .filter(Concert.start_time >= day0)
            .filter(Concert.start_time < day0 + timedelta(days=1))
            .first()
        )
        if hit:
            return hit

    artist = data.get("artist")
    if artist:
        hit = (
            db.query(Concert)
            .filter(Concert.title == title, Concert.city == city,
                    Concert.artist == artist)
            .first()
        )
        if hit:
            return hit

    if start:
        for c in (
            db.query(Concert)
            .filter(Concert.title == title, Concert.city == city)
            .all()
        ):
            if c.start_time and abs((c.start_time - start).total_seconds()) <= 86400:
                return c

        # 第 4 层：同城 + 同艺人 + 同一天，视为同一场演出（仅换写法）
        if artist:
            for c in (
                db.query(Concert)
                .filter(Concert.city == city, Concert.artist == artist)
                .filter(Concert.start_time >= start - timedelta(days=1))
                .filter(Concert.start_time <= start + timedelta(days=1))
                .all()
            ):
                if c.start_time and c.start_time.date() == start.date():
                    return c

        # 第 5 层：同城 + 同日 + 同场馆 + 标题属于同一系列。
        # 这是「同一场演出从两个入口被抓到」的最后一道闸：标题写法不同、
        # 解析出的艺人字段也不同，但城市/场馆/日期/节目名都对得上。
        venue_key = _venue_key(data.get("venue"), city)
        nt = norm_title(title)
        if venue_key and len(nt) >= 4:
            day0 = datetime.combine(start.date(), datetime.min.time())
            for c in (
                db.query(Concert)
                .filter(Concert.city == city)
                .filter(Concert.start_time >= day0)
                .filter(Concert.start_time < day0 + timedelta(days=1))
                .all()
            ):
                ck = _venue_key(c.venue, city)
                same_venue = ck == venue_key or (
                    len(ck) >= 3 and (ck in venue_key or venue_key in ck)
                )
                if not same_venue:
                    continue
                # 标题同系列，或艺人指向同一人（含中英文混写/带巡演名等写法差异）
                if same_series(nt, norm_title(c.title)):
                    return c
                if _same_artist(data.get("artist"), c.artist, city):
                    return c
    return None


def upsert_concert(db, data: dict) -> str:
    """存在则更新、不存在则插入；返回 'inserted' / 'updated' / 'skipped'。"""
    existing = _find_existing(db, data)

    # 状态统一由日期决定：未来/当天 -> active，过去 -> ended
    today = _today()
    status = "active" if (data.get("start_time") and data["start_time"].date() >= today) else "ended"

    if existing is None:
        row = dict(data)
        row["status"] = status
        obj = Concert(**row)
        db.add(obj)
        # 关键：会话配置为 autoflush=False，若不显式 flush，同一轮内后续的
        # _find_existing 查询看不到刚插入的对象，会导致同一场演出被重复写入
        # （表现为 source_id 完全相同却有两条记录）。
        db.flush()
        return "inserted"

    # 人工核实过的演出（real_cn）是权威数据，不允许被外部源覆盖，
    # 否则会出现「同一场演出两条记录、真实票价明细被冲掉」。
    if existing.source == "real_cn" and data.get("source") != "real_cn":
        return "skipped"

    for k in [
        "title", "artist", "province", "city", "venue", "category",
        "price_tier", "start_time", "description", "poster_url",
        "platform", "ticket_url", "duration", "language", "source",
        "sessions", "price_tiers",
        # 真实性与生命周期字段：缺了它们，「预售上架 / 已核实」就落不了库
        "sale_start_time", "source_url", "verified", "sale_platform",
    ]:
        if k in data and data[k] is not None:
            setattr(existing, k, data[k])
    existing.status = status
    return "updated"


# --------------------------------------------------------------------------
# 同步主流程
# --------------------------------------------------------------------------
def _known_keys(db) -> set[tuple[str, str]]:
    """库中已有演出的 (城市, 标题前12字) 集合，用于跳过重复详情请求。"""
    import re
    keys = set()
    for city, title in db.query(Concert.city, Concert.title).all():
        keys.add((city, re.sub(r"\W", "", title or "")[:12]))
    return keys


def _rotate_cities(state: dict, n: int) -> list[str]:
    """城市定向检索的选城：全国 68 城中最久未查的 n 个（等价轮转，无需游标）。

    早期版本用 state["city_cursor"] 在福建 9 城之间循环，池子扩到全国后
    游标方式会让「新加进去的城市」排在队尾等很久，因此改为由 city_probe
    的台账（.probe_state.json 的 city_last）直接决定优先级。
    state 参数保留仅为兼容既有调用点。
    """
    from .city_probe import next_cities

    return next_cities(n)


def _city_keyword_pool(db) -> list[str]:
    """抓取用城市池：全国 68 城 + 用户偏好城市 + 库中已有城市。

    按城市名搜索是最高效的补缺口手段——站内搜索「福州」能一次返回该市全部
    在售场次，而列表页翻 6 页可能一场都刷不到。抓取不花钱，只是耗时，
    因此池子直接按全国铺开，每轮轮转 6 个（SYNC_CITY_KEYWORDS）。
    """
    from .city_probe import NATION_CITIES

    pool = list(NATION_CITIES)
    try:
        for (c,) in db.query(Concert.city).distinct().all():
            if c and c not in pool:
                pool.append(c)
    except Exception:
        pass
    try:
        from ..models import User
        for (c,) in db.query(User.city).distinct().all():
            if c and c not in pool:
                pool.append(c)
    except Exception:
        pass
    return pool


def _rotate_keywords(state: dict, field: str, pool: list[str], n: int) -> list[str]:
    """从池中按游标取 n 个关键词，并把游标推进到下一批（下次同步换一批）。"""
    if not pool or n <= 0:
        return []
    start = int(state.get(field, 0)) % len(pool)
    picked = [pool[(start + i) % len(pool)] for i in range(min(n, len(pool)))]
    state[field] = (start + min(n, len(pool))) % len(pool)
    return picked


def _artist_keyword_pool(db) -> list[str]:
    """艺人池：库里演出场次较多的艺人，用于核验其巡演是否新增城市站点。"""
    from sqlalchemy import func

    rows = (
        db.query(Concert.artist, func.count(Concert.id).label("n"))
        .filter(Concert.artist != "")
        .group_by(Concert.artist)
        .order_by(func.count(Concert.id).desc())
        .limit(40)
        .all()
    )
    return [a for a, _ in rows if a and len(a) >= 2]


def _run_sync(db, full: bool = False) -> dict:
    """真正执行一轮同步（调用方需已持有全局锁）。"""
    from .live_crawler import collect as crawl_collect
    from .verified_seeds import seed_dicts

    t0 = time.time()
    state = _load_state()
    report: dict = {
        "expired": 0,
        "seed_inserted": 0, "seed_updated": 0,
        "crawl": {}, "crawl_inserted": 0, "crawl_updated": 0,
        "probe_cities": [], "probe_inserted": 0,
        "ticketmaster_inserted": 0, "ticketmaster_enabled": bool(TICKETMASTER_API_KEY),
        "legacy_inserted": 0,
    }

    # 1) 已核实种子（最高优先级，先把已知真实场次保证在库）
    for d in seed_dicts():
        r = upsert_concert(db, d)
        if r == "inserted":
            report["seed_inserted"] += 1
        elif r == "updated":
            report["seed_updated"] += 1
    db.commit()

    # 2) 大河票务增量抓取（城市/艺人定向优先 + 列表页轮转 + 详情页）
    page_span = _page_span()
    page_start = 1 if full else int(state.get("page_cursor", 1))

    # 城市池：福建 9 地市 + 用户偏好城市 + 库中城市；首轮全量，之后每次轮转一批
    city_pool = _city_keyword_pool(db)
    kw_cities = _rotate_keywords(
        state, "city_kw_cursor", city_pool,
        len(city_pool) if full else _city_kw_count(),
    )
    # 艺人池：库中高频艺人，核验其巡演是否新增城市站点
    artist_pool = _artist_keyword_pool(db)
    kw_artists = _rotate_keywords(state, "artist_kw_cursor", artist_pool, 8 if full else 3)
    report["city_keywords"] = kw_cities
    report["artist_keywords"] = kw_artists

    try:
        res = crawl_collect(
            known_keys=_known_keys(db),
            page_start=page_start,
            page_span=max(page_span, 8) if full else page_span,
            max_detail=max(_max_detail(), 80) if full else _max_detail(),
            city_keywords=kw_cities,
            keywords=kw_artists,
            # 时长预算：首轮全量给 5 分钟，日常增量给 2.5 分钟，
            # 到点即收工，保证后台同步不会长时间挂着（剩余留到下一轮）。
            budget_sec=300 if full else 150,
        )
        report["crawl"] = {k: v for k, v in res.items() if k != "rows"}
        for d in res["rows"]:
            r = upsert_concert(db, d)
            if r == "inserted":
                report["crawl_inserted"] += 1
            elif r == "updated":
                report["crawl_updated"] += 1
        db.commit()
        # 游标轮转：下次从后面的页开始，保证长期能扫完全站而不重复抓同一批
        nxt = page_start + page_span
        state["page_cursor"] = 1 if nxt > 24 else nxt
    except Exception as e:
        print("[sync] 大河抓取异常（已跳过）：", e)
        report["crawl"] = {"error": str(e)}

    # 3) 城市定向检索（补票务站未收录的地方演出）
    cities = _rotate_cities(state, _probe_count())
    report["probe_cities"] = cities
    if cities:
        try:
            from .city_probe import probe_cities
            for d in probe_cities(cities):
                if upsert_concert(db, d) == "inserted":
                    report["probe_inserted"] += 1
            db.commit()
        except Exception as e:
            print("[sync] 城市检索异常（已跳过）：", e)

    # 4) 策展清单（历史兼容，当前为空）
    for d in featured_concert_dicts():
        if upsert_concert(db, d) == "inserted":
            report["legacy_inserted"] += 1

    # 5) 国际源（可选）
    if TICKETMASTER_API_KEY:
        try:
            for d in fetch_ticketmaster_concerts():
                if upsert_concert(db, d) == "inserted":
                    report["ticketmaster_inserted"] += 1
        except Exception as e:
            print("[sync] Ticketmaster 异常（已跳过）：", e)

    # 6) 统一过期下架（含本轮新抓但已开演的漏网项）
    report["expired"] = mark_expired(db)
    db.commit()

    # 7) 新增演出要参与内容过滤与偏好匹配，必须补齐风格标签
    try:
        from ..music_style import ensure_style_tags
        ensure_style_tags(db)
    except Exception as e:
        print("[sync] 风格标签补齐跳过：", e)

    # 8) 先抓官方海报（真实宣传图优先），再给仍缺图的场次补合成图
    #    每轮只补 20 张，避免每次启动都对票务站发起几百个请求
    try:
        from .poster_source import fill_missing
        got = fill_missing(db, limit=20)
        if got:
            report["official_posters"] = got
    except Exception as e:
        print("[sync] 官方海报抓取跳过：", e)

    # 8.1) 为仍缺图的演出补专属合成海报（有官方图的场次不会被覆盖）
    try:
        from ..posters import generate_missing
        made = generate_missing(db)
        if made:
            report["posters_made"] = made
    except Exception as e:
        print("[sync] 海报生成跳过：", e)

    # 9) 重载推荐引擎与语义索引，让新演出立刻可被推荐与搜索
    try:
        from ..recommender.engine import reload
        reload(db)
    except Exception as e:
        print("[sync] 引擎重载跳过：", e)
    try:
        from ..routers.intelligence import refresh_index
        refresh_index()
    except Exception as e:
        print("[sync] 语义索引刷新跳过：", e)

    report["total_concerts"] = db.query(Concert).count()
    report["duration_sec"] = round(time.time() - t0, 1)
    report["new_total"] = (
        report["seed_inserted"] + report["crawl_inserted"]
        + report["probe_inserted"] + report["ticketmaster_inserted"]
        + report["legacy_inserted"]
    )

    # 9) 状态落盘（供前端判断是否还需要再触发）
    state["last_sync_at"] = datetime.now().isoformat(timespec="seconds")
    state["last_report"] = report
    state["sync_count"] = int(state.get("sync_count", 0)) + 1
    _save_state(state)
    return report


def sync_all(db, include_ticketmaster: bool = True, full: bool = False,
             force: bool = False) -> dict:
    """同步入口（阻塞式）：带冷却判断，供启动流程、管理端与手动接口调用。

    参数：
        full  —— 是否全量扫描（启动首轮用 True，之后按游标增量）；
        force —— 忽略冷却窗口强制跑一轮。
    """
    state = _load_state()
    if not force and not full and state.get("last_sync_at"):
        try:
            last = datetime.fromisoformat(state["last_sync_at"])
            if datetime.now() - last < timedelta(minutes=_cooldown_minutes()):
                rp = dict(state.get("last_report") or {})
                rp["cooldown_skipped"] = True
                rp["last_sync_at"] = state["last_sync_at"]
                return rp
        except Exception:
            pass

    if not _lock.acquire(blocking=False):
        return {"busy": True, "message": "已有一轮同步正在进行，请稍后查看结果"}
    try:
        return _run_sync(db, full=full)
    finally:
        _lock.release()


def trigger_async(full: bool = False, force: bool = False) -> dict:
    """异步触发一轮同步，立即返回，不阻塞 HTTP 请求。

    返回 {"started": True/False, "reason": ...}，前端据此决定是否轮询状态。
    """
    global _running, _started_at

    if _running:
        return {"started": False, "reason": "running"}

    state = _load_state()
    if not force and not full and state.get("last_sync_at"):
        try:
            last = datetime.fromisoformat(state["last_sync_at"])
            if datetime.now() - last < timedelta(minutes=_cooldown_minutes()):
                return {
                    "started": False,
                    "reason": "cooldown",
                    "last_sync_at": state["last_sync_at"],
                    "next_allowed_at": (
                        last + timedelta(minutes=_cooldown_minutes())
                    ).isoformat(timespec="seconds"),
                }
        except Exception:
            pass

    if _lock.locked():
        return {"started": False, "reason": "busy"}

    def worker():
        global _running, _started_at
        from ..database import SessionLocal
        with _state_lock:
            _running = True
            _started_at = datetime.now()
        # 必须在 worker 内真正持有全局锁：只在 trigger_async 里检查 locked()
        # 而不获取锁，会导致 reload 触发的两轮同步并发抓站，耗时翻倍且互相干扰。
        if not _lock.acquire(blocking=False):
            with _state_lock:
                _running = False
                _started_at = None
            return
        db = SessionLocal()
        try:
            rep = _run_sync(db, full=full)
            print(f"[sync] 完成：新增 {rep.get('new_total', 0)} 场 | {rep}")
        except Exception as e:
            print("[sync] 后台同步异常：", e)
        finally:
            db.close()
            _lock.release()
            with _state_lock:
                _running = False
                _started_at = None

    threading.Thread(target=worker, daemon=True, name="sync-worker").start()
    return {"started": True, "reason": "ok"}


def start_scheduler(interval_hours: int = 6):
    """后台守护线程：

    1) 生命周期巡检（每 60 秒）：已开演的演出立即下架；
    2) 兜底同步（每 interval_hours 小时）：即使没人打开页面，也定期拉一轮新数据。
    两者与「打开页面触发」共用同一把锁，不会并发抓站。
    """
    def lifecycle_loop():
        from ..database import SessionLocal
        while True:
            time.sleep(60)
            try:
                db = SessionLocal()
                try:
                    n = mark_expired(db)
                    if n:
                        print(f"[lifecycle] 已自动下架 {n} 场结束的演出")
                finally:
                    db.close()
            except Exception as e:
                print("[lifecycle] 巡检异常：", e)

    def loop():
        from ..database import SessionLocal
        while True:
            time.sleep(interval_hours * 3600)
            try:
                db = SessionLocal()
                try:
                    rep = sync_all(db, force=True)
                    print(f"[scheduler] 定时同步完成：{rep.get('new_total', 0)} 场新增")
                finally:
                    db.close()
            except Exception as e:
                print("[scheduler] 定时同步异常：", e)

    t = threading.Thread(target=lifecycle_loop, daemon=True, name="lifecycle-ticker")
    t.start()
    t2 = threading.Thread(target=loop, daemon=True, name="data-sync")
    t2.start()
    return t
