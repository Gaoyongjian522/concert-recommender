"""年度报告接口。

把用户在某一自然年内的真实行为（浏览 / 收藏 / 购票 / 评分 / 订单）
汇总成一份「年度听演报告」，供前端逐屏展示。

设计原则（与全站一致）：
1. **只统计真实发生的事**。所有数字来自 behaviors / ratings / orders 三张表，
   不做任何补全或估算；某月没有行为就是 0，不画假曲线。
2. **数据不足就明说**。互动少于 5 次时返回 insufficient=True，
   前端只显示引导，不硬凑「人格」「徽章」这类结论。
3. **口径可解释**。艺人热度、曲风占比等都由明确的权重与字段算出，
   答辩时能逐项对上数据库。
"""
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Behavior, Concert, Order, Rating, User
from ..music_style import infer_styles
from ..song_kb import SONG_KB

router = APIRouter(prefix="/api/report", tags=["report"])

# 行为权重：购票最能代表真实偏好，收藏次之，浏览最弱。
# 评分另外叠加（>=4 加 2，<=2 减 1），负反馈只用于拉低，不参与「看过」计数。
W_BUY, W_FAV, W_CLICK = 5, 3, 1
NEG_TYPES = {"dislike"}

# 音乐类演出才统计「艺人榜」。
# 抓来的话剧/音乐剧数据里 artist 字段常填的是剧组或剧目名（如「开心麻花惊怂爆笑大戏」），
# 直接混进艺人榜会把「Top 艺人」算成公司名，所以剧场类单独统计「剧目榜」。
MUSIC_CATS = {"演唱会", "Livehouse", "音乐节"}
THEATRE_CATS = {"话剧", "音乐剧", "芭蕾舞剧", "戏曲", "相声"}

# 票务源里的 artist 字段混着不少「活动名 / 项目名」（如「暴雪35周年官方游戏交响」
# 「女王孙露出道20周年」）。这些不是艺人，混进 Top 艺人会很怪，用一组特征词排除。
# 规则是保守的：宁可少收，也不要把活动名当成人名。
_NON_NAME_TOKENS = (
    "周年", "交响", "音乐会", "展演", "出品", "主演", "音乐节", "巡回", "巡演",
    "演唱会", "专场", "大戏", "舞剧", "话剧", "音乐剧", "亲子", "童话剧",
    "拼盘", "经典", "金曲", "之夜", "盛典", "系列", "音乐季", "艺术节", "乐队拼盘",
    "站", "限定场", "新年", "巡礼", "之夜",
)
_NAME_BRACKETS = "《》「」【】()（）"

# 海报原图目录（后端 main.py 把 /posters 映射到这里）。
# 报告要对外给用户看，图片必须是真能打开的，所以返回前先验证文件存在。
_POSTER_DIR = Path(__file__).resolve().parents[3] / "frontend" / "public" / "posters"
# 合成图版本号：改过生成逻辑就＋1，否则浏览器一直用缓存里的旧图
_POSTER_VER = "20261123"


def _safe_poster(url: str, cid: int) -> str:
    """返回一个「真能打开」的海报地址。

    优先级：原海报 → 程序化生成图（/posters/gen/{id}.jpg）→ 空串。
    库里有些演出的 poster_url 是探测时写进去的，后来海报没下下来或已被清理，
    地址还在但文件没了，前端 <img> 拿到 404 就是裂图，比没有图更难看。
    这类降级到生成图；生成图也没有就返回空串，交给前端画品类封面。
    """
    if url:
        rel = url.lstrip("/")
        if rel.startswith("posters/"):
            rel = rel[len("posters/"):]
        rel = rel.split("?")[0]      # 映射里的地址带 ?v=版本号，判文件存在前要剥掉
        if (_POSTER_DIR / rel).exists():
            return url
    if (_POSTER_DIR / "gen" / f"{cid}.jpg").exists():
        return f"/posters/gen/{cid}.jpg?v={_POSTER_VER}"
    return ""


def _is_person_like(name: str, city_set: set[str]) -> bool:
    """粗判 artist 字符串是否像「艺人名」。

    票务源的 artist 字段质量参差：有正经艺人（徐良、崔健），也有把标题截断
    （「王嘉尔魔术师2」「蓝心羽2026爱是love is…」）、活动名（「暴雪35周年官方游戏交响」）、
    城市名（「西安」）、歌名（「突然好想你」）塞进来的。这些混进 Top 艺人榜会很怪，
    所以宁可少收：只接受短、干净、不像城市也不像活动的名字。
    「像歌名」的那部分由 SONG_KB 反查真实艺人来纠正。
    """
    n = (name or "").strip()
    if not (2 <= len(n) <= 8):
        return False
    if any(ch.isdigit() for ch in n):
        return False
    if any(ch in n for ch in _NAME_BRACKETS):
        return False
    if any(sep in n for sep in ("•", "·", ":", "：", "/", "、", "—", "|", "…", "✦")):
        return False
    if n in city_set:
        return False
    return not any(tok in n for tok in _NON_NAME_TOKENS)


def _clean_artist(name: str, city_set: set[str], song_map: dict) -> str | None:
    """返回可信的艺人名；确认不了就返回 None（宁缺毋滥）。

    1. 若该字符串本身是曲库里的歌名，直接用曲库标注的真实艺人（如「突然好想你」→五月天）；
    2. 否则做形态判断，通过才采信。
    """
    n = (name or "").strip()
    if not n:
        return None
    if n in song_map:
        return song_map[n]
    return n if _is_person_like(n, city_set) else None


def _year_range(year: int):
    return datetime(year, 1, 1), datetime(year + 1, 1, 1)


def _min_price(c: Concert) -> float | None:
    """从 price_tiers JSON 里取最低票价；没有明细则返回 None（不猜价格）。"""
    if not c.price_tiers:
        return None
    try:
        tiers = json.loads(c.price_tiers)
    except Exception:
        return None
    prices = [float(t.get("price")) for t in tiers if isinstance(t, dict) and t.get("price")]
    return min(prices) if prices else None


def _persona(style_pct, cat_pct, cities, artist_share, diversity, top_style):
    """按真实占比推导「音乐人格」。

    规则是白盒的：先命中更具体的人格（剧场合摇滚），再退到更宽泛的标签。
    返回 (name, desc, reason)，reason 里带上支撑该结论的真实数字。
    """
    def pct(name, table):
        return round(table.get(name, 0) * 100)

    theatre = sum(pct(c, cat_pct) for c in ("话剧", "音乐剧", "芭蕾舞剧", "戏曲", "相声"))
    if theatre >= 30:
        return ("剧场常客",
                "比起体育馆的合唱，你更吃舞台上的那口气。",
                f"今年 {theatre}% 的足迹落在话剧 / 音乐剧上。")
    if pct("摇滚", style_pct) >= 30:
        return ("摇滚内核",
                "音箱越吵，你越清醒。",
                f"今年 {pct('摇滚', style_pct)}% 的演出带着摇滚底色。")
    if pct("港乐经典", style_pct) >= 30:
        return ("港乐守夜人",
                "老歌不是怀旧，是你一直在听。",
                f"今年 {pct('港乐经典', style_pct)}% 的曲风属于港乐经典。")
    if pct("说唱", style_pct) >= 25:
        return ("说唱新血",
                "beat 一响，你就知道要往前站。",
                f"今年 {pct('说唱', style_pct)}% 的演出是说唱现场。")
    if pct("华语流行", style_pct) >= 40:
        return ("华语流行原住民",
                "大合唱里永远有你的声音。",
                f"今年 {pct('华语流行', style_pct)}% 的曲风是华语流行。")
    if cities >= 4:
        return ("城市漫游者",
                "哪座城市有现场，你就把哪座城市当目的地。",
                f"今年你跑了 {cities} 座城市看演出。")
    if artist_share >= 0.3:
        return ("深情复读机",
                "喜欢一个歌手，就把他/她的每场都看一遍。",
                f"最常看的那位艺人占了你 {round(artist_share * 100)}% 的足迹。")
    if diversity >= 0.5:
        return ("曲风探索者",
                "不设边界，什么好听就听什么。",
                f"今年你涉猎了 {round(diversity * 100)}% 不重复的艺人与曲风。")
    return ("全能观众",
            "演出不看类型，只看合不合胃口。",
            f"今年你的主曲风是「{top_style}」，但没有被任何单一标签困住。")


@router.get("/annual")
def annual_report(
    user_id: int = Query(..., description="用户 ID"),
    year: int = Query(0, description="年份，0 表示今年"),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        return {"ok": False, "message": "用户不存在"}

    year = year or datetime.now().year
    start, end = _year_range(year)

    # ---- 取该用户当年的行为与评分（按时间过滤，不是全部历史）----
    behaviors = (
        db.query(Behavior)
        .filter(Behavior.user_id == user_id,
                Behavior.created_at >= start, Behavior.created_at < end)
        .all()
    )
    ratings = (
        db.query(Rating)
        .filter(Rating.user_id == user_id,
                Rating.created_at >= start, Rating.created_at < end)
        .all()
    )
    orders = (
        db.query(Order)
        .filter(Order.user_id == user_id,
                Order.created_at >= start, Order.created_at < end)
        .all()
    )

    real = [b for b in behaviors if b.behavior_type not in NEG_TYPES]
    interactions = len(real) + len(ratings)

    if interactions < 5:
        return {
            "ok": True,
            "year": year,
            "username": user.username,
            "insufficient": True,
            "have": interactions,
            "message": "今年还看得少，先去逛逛，年底再来领你的报告。",
        }

    # ---- 关联演出信息（一次查完，避免 N+1）----
    cids = {b.concert_id for b in real} | {r.concert_id for r in ratings}
    concerts = {c.id: c for c in db.query(Concert).filter(Concert.id.in_(cids)).all()} if cids else {}

    artist_score = defaultdict(float)
    artist_concerts = defaultdict(set)
    artist_last = {}
    city_count = Counter()
    venue_count = Counter()
    cat_count = Counter()
    style_count = Counter()
    months = [0] * 12
    price_pool = []
    concert_weight = Counter()      # 每场演出的累计权重，用于「今年最关注的一场」
    show_score = defaultdict(float)  # 剧场类按剧目聚合（剧目名比剧组名更有意义）
    show_meta = {}

    # 艺人可信度判断所需：库内城市集合 + 曲库「歌名 → 艺人」
    city_set = {row[0] for row in db.query(Concert.city).distinct() if row[0]}
    song_map = {song: artist for song, artist, _ in SONG_KB}

    def touch(c: Concert, weight: float, ts: datetime):
        """把一次互动记账到各维度上。"""
        nonlocal price_pool
        if not c:
            return
        months[(ts.month - 1) if 1 <= ts.month <= 12 else 0] += 1
        if c.city:
            city_count[c.city] += 1
        if c.venue:
            venue_count[c.venue] += 1
        if c.category:
            cat_count[c.category] += 1
        # 艺人榜只收「能确认」的音乐类艺人；剧场类按剧目名聚合成「剧目榜」
        if c.category in MUSIC_CATS:
            name = _clean_artist(c.artist, city_set, song_map)
            if name:
                artist_score[name] += weight
                artist_concerts[name].add(c.id)
                artist_last[name] = (ts, c.title)
        elif c.category in THEATRE_CATS and c.title:
            show_score[c.title] += weight
            show_meta[c.title] = {"category": c.category, "city": c.city}
        for s in infer_styles(c.title, c.artist, c.category, c.description or ""):
            style_count[s] += 1
        p = _min_price(c)
        if p is not None:
            price_pool.append(p)
        concert_weight[c.id] += weight

    for b in real:
        w = {"buy": W_BUY, "favorite": W_FAV, "click": W_CLICK}.get(b.behavior_type, 1)
        touch(concerts.get(b.concert_id), w, b.created_at)

    for r in ratings:
        w = 2 if r.score >= 4 else (-1 if r.score <= 2 else 0)
        touch(concerts.get(r.concert_id), w, r.created_at)

    total_weight = sum(artist_score.values()) or 1

    # ---- Top 艺人 / 城市 / 曲风 / 品类 ----
    top_artists = [
        {
            "name": name,
            "score": round(score, 1),
            "concerts": len(artist_concerts[name]),
            "last_title": artist_last.get(name, (None, ""))[1],
        }
        for name, score in sorted(artist_score.items(), key=lambda kv: -kv[1])[:5]
        if score > 0
    ]

    top_cities = [
        {"name": name, "count": n, "venue": venue_count.most_common(1)[0][0] if venue_count else ""}
        for name, n in city_count.most_common(3)
    ]
    # 每座城市的代表场馆：取该城市互动最多的场馆
    city_venue = defaultdict(Counter)
    for b in real:
        c = concerts.get(b.concert_id)
        if c and c.city and c.venue:
            city_venue[c.city][c.venue] += 1
    for row in top_cities:
        vs = city_venue.get(row["name"])
        row["venue"] = vs.most_common(1)[0][0] if vs else ""

    # 剧场类「剧目榜」：以剧名聚合，比剧组名更像人话
    top_shows = [
        {
            "title": title,
            "score": round(score, 1),
            "category": show_meta.get(title, {}).get("category", ""),
            "city": show_meta.get(title, {}).get("city", ""),
        }
        for title, score in sorted(show_score.items(), key=lambda kv: -kv[1])[:3]
        if score > 0
    ]

    style_total = sum(style_count.values()) or 1
    styles = [
        {"name": name, "count": n, "pct": round(n / style_total * 100)}
        for name, n in style_count.most_common(6)
    ]
    cat_total = sum(cat_count.values()) or 1
    categories = [
        {"name": name, "count": n, "pct": round(n / cat_total * 100)}
        for name, n in cat_count.most_common(5)
    ]

    # ---- 月度活跃 / 高光时刻 ----
    peak_idx = max(range(12), key=lambda i: months[i])
    first_ts, first_c = min(
        ((ts, concerts.get(cid)) for cid, ts in _seen(real, ratings)),
        key=lambda x: x[0], default=(None, None),
    ) if real or ratings else (None, None)

    # ---- 订单金额（真实订单，不含虚构）----
    paid = sum(o.amount or 0 for o in orders if o.status in ("confirmed", "refund_requested", "refunded"))
    ordered = sum(o.amount or 0 for o in orders)

    # ---- 全站对照：平均票价 ----
    all_prices = [_min_price(c) for c in db.query(Concert).filter(Concert.status == "active").all()]
    all_prices = [p for p in all_prices if p is not None]
    site_avg = round(sum(all_prices) / len(all_prices)) if all_prices else 0
    you_avg = round(sum(price_pool) / len(price_pool)) if price_pool else 0

    # ---- 人格与徽章 ----
    style_pct = {s["name"]: s["count"] / style_total for s in styles}
    cat_pct = {c["name"]: c["count"] / cat_total for c in categories}
    cities = len(city_count)
    distinct_artists = len(artist_score)
    diversity = distinct_artists / max(1, len(cids))
    top_artist_share = (top_artists[0]["score"] / total_weight) if top_artists else 0
    p_name, p_desc, p_reason = _persona(
        style_pct, cat_pct, cities, top_artist_share, diversity,
        top_artists and top_artists[0]["name"] or "多元",
    )

    active_months = sum(1 for m in months if m > 0)
    fav_n = sum(1 for b in real if b.behavior_type == "favorite")
    buy_n = sum(1 for b in real if b.behavior_type == "buy")
    badge_defs = [
        ("first_fav", "初次心动", "第一次收藏一场演出", fav_n >= 1),
        ("collector", "收藏家", "累计收藏 10 场以上", fav_n >= 10),
        ("loyal", "铁杆粉丝", "同一位艺人看了 5 场以上", bool(top_artists) and top_artists[0]["concerts"] >= 5),
        ("cross_city", "跨城追演", "跑了 3 座以上城市", cities >= 3),
        ("monthly", "月度常客", "3 个月以上都有足迹", active_months >= 3),
        ("critic", "评审官", "给 10 场演出打过分", len(ratings) >= 10),
        ("all_round", "全品类", "涉猎 3 类以上演出", len(cat_count) >= 3),
        ("real_buyer", "真金白银", "订单金额满 1000 元", paid >= 1000),
    ]
    badges = [
        {"key": k, "name": n, "desc": d, "unlocked": bool(ok)}
        for k, n, d, ok in badge_defs
    ]

    top_concerts = []
    for cid, w in concert_weight.most_common(6):
        c = concerts.get(cid)
        if not c:
            continue
        top_concerts.append({
            "id": c.id, "title": c.title, "artist": c.artist, "city": c.city,
            "category": c.category or "",
            "start_time": c.start_time.isoformat() if c.start_time else "",
            # 原图缺失时自动降级到程序化生成图，再没有才交给前端画封面
            "poster_url": _safe_poster(c.poster_url, c.id),
        })

    return {
        "ok": True,
        "year": year,
        "username": user.username,
        "insufficient": False,
        "summary": {
            "interactions": interactions,
            "concerts": len(cids),
            "cities": cities,
            "artists": distinct_artists,
            "favorites": fav_n,
            "buys": buy_n,
            "ratings": len(ratings),
            "avg_rating": round(sum(r.score for r in ratings) / len(ratings), 1) if ratings else 0,
        },
        "top_artists": top_artists,
        "top_shows": top_shows,
        "top_cities": top_cities,
        "styles": styles,
        "categories": categories,
        "months": [{"month": i + 1, "count": n} for i, n in enumerate(months)],
        "peak_month": {"month": peak_idx + 1, "count": months[peak_idx]},
        "top_venue": ({"name": venue_count.most_common(1)[0][0], "count": venue_count.most_common(1)[0][1]}
                      if venue_count else {"name": "", "count": 0}),
        "first": {
            "date": first_ts.isoformat() if first_ts else "",
            "title": first_c.title if first_c else "",
            "artist": first_c.artist if first_c else "",
        },
        "spend": {"ordered": ordered, "paid": paid, "count": len(orders)},
        "persona": {"name": p_name, "desc": p_desc, "reason": p_reason},
        "badges": badges,
        "compare": {
            "avg_price_you": you_avg,
            "avg_price_site": site_avg,
            "top_style_you": styles[0]["name"] if styles else "",
            "top_style_pct_you": styles[0]["pct"] if styles else 0,
        },
        "top_concerts": top_concerts,
    }


def _seen(real, ratings):
    """把行为与评分统一成 (concert_id, 时间) 序列，用于找「第一条足迹」。"""
    for b in real:
        yield b.concert_id, b.created_at
    for r in ratings:
        yield r.concert_id, r.created_at
