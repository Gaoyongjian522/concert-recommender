"""演出接口：列表（支持城市/类型/艺人筛选）、详情、热门抽取。

两个展示口径在本文件统一：

1. **一场演出一条记录**：同一轮巡演在不同城市落地就是不同的演出记录，
   各自有独立的场馆、时间、票价与购票链接，详情页才能按城市选场次。
2. **列表按系列折叠**：首页/全部演出里，同一轮巡演只出现一次（代表场次），
   卡片上标注「N 城 M 场」。否则「理查德·克莱德曼钢琴音乐会」会在首页
   出现武汉、成都、济南……七八次，把别的演出挤下去。
"""
import random
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import BEHAVIOR_WEIGHT
from ..database import get_db
from ..data.city_geo import distance_km, nearby_cities
from ..data.regions import CITY_SUFFIXES, PROVINCE_SUFFIXES, norm_city, norm_province
from ..series import build_groups, same_series, series_key

router = APIRouter(prefix="/api/concerts", tags=["演出"])

# 品类词不能当艺人名用：库里有些记录的 artist 直接写了「话剧」「演唱会」，
# 若参与同艺人判定，会把全库所有话剧并成一轮「巡演」。
_GENERIC_ARTISTS = {
    "演唱会", "音乐会", "话剧", "音乐剧", "相声", "脱口秀", "戏曲",
    "音乐节", "livehouse", "演出", "专场",
}


def _same_artist(a: str, b: str) -> bool:
    """判断两条记录是不是同一位艺人。

    票务站对同一轮巡演会写不同标题（「陈粒上海演唱会」vs
    「2026陈粒「一粒」十周年巡回演唱会-上海站」），标题归一后分不到一组，
    但艺人名是一致的。用「相等或互为前缀/后缀」判定，避免「陈粒」把所有
    姓陈的演出都并进来；同时挡掉品类词与过短的艺人名。
    """
    a, b = (a or "").strip(), (b or "").strip()
    if len(a) < 2 or len(b) < 2:
        return False
    if a.lower() in _GENERIC_ARTISTS or b.lower() in _GENERIC_ARTISTS:
        return False
    if a == b:
        return True
    return a.startswith(b) or a.endswith(b) or b.startswith(a) or b.endswith(a)


def _dup_src(c):
    """铁证重复键：来源网址。同一个详情页被两个批次各入库一次时，
    标题写法/艺人字段可能不同，但来源网址一定相同，可直接判定为同一场。"""
    return getattr(c, "source_url", "") or ""


def _fill_series(item: schemas.ConcertOut, members: list) -> schemas.ConcertOut:
    """把「同系列共几场、覆盖哪些城市」写进返回项，供卡片角标使用。"""
    item.series_count = len(members)
    item.series_cities = sorted({m.city for m in members if m.city})
    return item


def _session_brief(c: models.Concert) -> dict:
    """详情页「选择场次」用的精简结构：只带用户决策需要的字段。"""
    return {
        "id": c.id,
        "city": c.city,
        "venue": c.venue or "",
        "start_time": c.start_time.isoformat() if c.start_time else "",
        "price_tier": c.price_tier or "",
        "sale_status": c.sale_status,
        "province": c.province or "",
    }


# ---------------- 城市选择器 / 附近城市 ----------------
# 首页的城市筛选与「附近城市」补位都需要同一套城市口径，集中在这里。

# 境外城市：系统只做国内演出，这些数据是外部源带进来的，不进城市选择器
_OVERSEAS = {"墨尔本", "悉尼", "奥克兰", "东京", "首尔", "曼谷", "新加坡"}


def _display_city(city: str) -> str:
    """城市名展示口径：去掉「中国」前缀与行政区划后缀。

    库里同时存在「澳门」和「中国澳门」两种写法（不同数据源），
    统一成短名后，选择器里才不会出现两个澳门。
    """
    c = (city or "").strip()
    if c.startswith("中国") and len(c) > 2:
        c = c[2:]
    return norm_city(c)


def _city_variants(city: str) -> list[str]:
    """一个城市在库里可能出现的全部写法，用于 SQL 筛选。

    例：澳门 -> ["澳门", "中国澳门", "澳门市"]。少了这道兼容，
    用户选了「澳门」就筛不出存成「中国澳门」的那几条。
    """
    c = _display_city(city)
    if not c:
        return []
    return list({c, "中国" + c, *[c + s for s in CITY_SUFFIXES]})


def _fold(rows: list, city: str = "") -> list:
    """把同一轮巡演的多个场次折叠成一张卡（代表场次优先落在当前城市）。

    与列表接口的口径保持一致：首页一个演出只出现一次，卡片上标「N 场」，
    点进详情再换场次。否则某艺人在本城连开三场会把整屏占满。
    """
    groups, _ = build_groups(rows, lambda c: c.id, lambda c: c.title, lambda c: c.artist,
                             hard_dup_of=_dup_src)
    want = _display_city(city)
    picks = []
    for _key, members in groups:
        members.sort(key=lambda c: c.start_time)
        rep = members[0]
        if want:
            for m in members:
                if _display_city(m.city) == want:
                    rep = m
                    break
        picks.append((rep, members))
    picks.sort(key=lambda x: x[0].start_time)
    return [
        _fill_series(schemas.ConcertOut.model_validate(rep), members)
        for rep, members in picks
    ]


@router.get("/cities")
def city_stats(db: Session = Depends(get_db)):
    """首页城市选择器的数据源：只返回「还有未来演出」的城市。

    返回按场次从多到少排序，前端取前若干个直接当「热门城市」，
    这样不会出现「选了城市却一场演出都没有」的空页面。
    """
    now = datetime.now()
    rows = (
        db.query(models.Concert.province, models.Concert.city,
                 func.count(models.Concert.id))
        .filter(models.Concert.start_time > now)
        .group_by(models.Concert.province, models.Concert.city)
        .all()
    )

    merged: dict[str, dict] = {}
    for prov, city, cnt in rows:
        name = _display_city(city)
        if not name or name in _OVERSEAS:
            continue
        item = merged.get(name)
        if item:
            item["count"] += cnt
            # 省份以第一个有值的为准（「中国澳门」那条 province 是空的）
            if not item["province"] and prov:
                item["province"] = norm_province(prov)
        else:
            merged[name] = {
                "city": name,
                "province": norm_province(prov) if prov else "",
                "count": cnt,
            }

    return sorted(merged.values(), key=lambda x: (-x["count"], x["city"]))


@router.get("/city-feed")
def city_feed(
    city: str = Query(..., min_length=1, description="只看这个城市的演出"),
    size: int = Query(60, ge=1, le=200),
    nearby_k: int = Query(4, ge=0, le=8, description="列表到底后补几个附近城市"),
    per_city: int = Query(5, ge=1, le=12),
    db: Session = Depends(get_db),
):
    """首页「按城市看演出」的聚合接口。

    返回三块：
      · items  —— 该城市全部未来演出（按系列折叠，按时间排序）；
      · nearby —— 附近城市（按真实距离，不按省份）及其热门场次，
                  供该城市列表排完后继续展示，避免页面出现「到底了」的空档；
      · total  —— 该城市折叠后的演出数量，前端用来显示「共 N 场」。
    """
    now = datetime.now()
    rows = (
        db.query(models.Concert)
        .filter(models.Concert.start_time > now,
                models.Concert.city.in_(_city_variants(city)))
        .order_by(models.Concert.start_time)
        .all()
    )
    items = _fold(rows, city)

    # 附近城市：候选来自「有未来演出」的城市，按经纬度距离排序
    nearby = []
    if nearby_k:
        with_shows = [s["city"] for s in city_stats(db) if s["city"] != _display_city(city)]
        for name in nearby_cities(_display_city(city), with_shows, k=nearby_k):
            nrows = (
                db.query(models.Concert)
                .filter(models.Concert.start_time > now,
                        models.Concert.city.in_(_city_variants(name)))
                .order_by(models.Concert.start_time)
                .all()
            )
            nitems = _fold(nrows, name)[:per_city]
            if not nitems:
                continue
            nearby.append({
                "city": name,
                "distance_km": round(distance_km(_display_city(city), name), 1),
                "items": nitems,
            })

    return {
        "city": _display_city(city),
        "total": len(items),
        "items": items[:size],
        "nearby": nearby,
    }


@router.get("", response_model=list[schemas.ConcertOut])
def list_concerts(
    province: str | None = None,
    city: str | None = None,
    category: str | None = None,
    artist: str | None = None,
    sale_status: str | None = None,  # presale=预售 / onsale=在售（前端可只筛某一态）
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    q = db.query(models.Concert)
    # 实时下架：以「开演时间 > 现在」为准，不依赖 status 字段是否被定时任务刷新，
    # 这样演出一结束就立刻从列表消失（预售中的演出仍会展示）。
    now = datetime.now()
    q = q.filter(models.Concert.start_time > now)
    if sale_status == "presale":
        q = q.filter(models.Concert.sale_start_time.isnot(None),
                     models.Concert.sale_start_time > now)
    elif sale_status == "onsale":
        q = q.filter((models.Concert.sale_start_time.is_(None)) |
                     (models.Concert.sale_start_time <= now))
    # 省/市用「归一化 + 后缀变体」匹配：
    # 前端下拉传短名（"厦门"），而外部实时数据源可能存成带后缀（"厦门市"），
    # 纯精确匹配会导致「选了却筛不出来」，这里两端归一化后兼容两种写法。
    if province:
        p = norm_province(province)
        q = q.filter(models.Concert.province.in_([p] + [p + s for s in PROVINCE_SUFFIXES]))
    if city:
        c = norm_city(city)
        q = q.filter(models.Concert.city.in_([c] + [c + s for s in CITY_SUFFIXES]))
    if category:
        q = q.filter(models.Concert.category == category)
    if artist:
        q = q.filter(models.Concert.artist.contains(artist))

    # 先取全量候选再折叠：分页如果发生在折叠之前，一页里可能出现同一巡演的
    # 三个城市，折叠后这一页就只剩十几条，翻页也会错位。演出量级在千条以内，
    # 全量取回在内存里折叠更准确，代价完全可以接受。
    rows = q.order_by(models.Concert.start_time).all()
    groups, _ = build_groups(rows, lambda c: c.id, lambda c: c.title, lambda c: c.artist,
                             hard_dup_of=_dup_src)

    city_norm = norm_city(city) if city else ""
    picks = []
    for _key, members in groups:
        members.sort(key=lambda c: c.start_time)
        # 代表场次：优先用户正在筛选的城市，否则取最近一场。
        # 用户筛了「厦门」，卡片就该显示厦门的场馆和日期，而不是外地的。
        rep = members[0]
        if city_norm:
            for m in members:
                if norm_city(m.city) == city_norm:
                    rep = m
                    break
        picks.append((rep, members))
    picks.sort(key=lambda x: x[0].start_time)

    page_items = picks[(page - 1) * size: page * size]
    return [
        _fill_series(schemas.ConcertOut.model_validate(rep), members)
        for rep, members in page_items
    ]


@router.get("/hot")
def hot_concerts(
    pool: int = Query(12, ge=1, le=50, description="先按热度取前 pool 场，再从其中随机抽"),
    k: int = Query(4, ge=1, le=12, description="本次返回几场"),
    city: str | None = Query(None, description="只看该城市的热门（首页选城市后轮播用）"),
    db: Session = Depends(get_db),
):
    """
    热门抽取：首页轮播栏用。

    两步走，兼顾「最火热」与「每次都不一样」：
      1. 按热度排序取前 pool 场（热度 = 行为加权分 + 评分贡献）；
      2. 在这 pool 场里随机抽 k 场——保证每次打开首页都是新组合，但都来自真热门。

    返回值在演出字段之外附带 heat（热度分），供前端展示。
    """
    now = datetime.now()
    # 只从「还没开演」的演出里选，已结束的自然不参与
    q = db.query(models.Concert).filter(models.Concert.start_time > now)
    if city:
        # 注意：不能先用城市筛掉再折叠，否则「上海站」被筛掉后，
        # 同系列里其他城市的场次会被当成代表场次显示成外地演出。
        q = q.filter(models.Concert.city.in_(_city_variants(city)))
    concerts = q.all()
    if not concerts:
        return []

    # 行为加权：点击 1 / 收藏 3 / 购票 4（与推荐引擎的口径一致）
    beh_rows = (
        db.query(models.Behavior.concert_id, models.Behavior.behavior_type,
                 func.count(models.Behavior.id))
        .group_by(models.Behavior.concert_id, models.Behavior.behavior_type)
        .all()
    )
    beh_score: dict[int, float] = {}
    for cid, btype, cnt in beh_rows:
        beh_score[cid] = beh_score.get(cid, 0.0) + BEHAVIOR_WEIGHT.get(btype, 1.0) * cnt

    # 评分贡献：平均分 × 评价人数（人数越多越可信），再乘 2 与行为分保持在同量级
    rat_rows = (
        db.query(models.Rating.concert_id, func.avg(models.Rating.score),
                 func.count(models.Rating.id))
        .group_by(models.Rating.concert_id)
        .all()
    )
    rat_score = {cid: (avg or 0) * cnt * 2 for cid, avg, cnt in rat_rows}

    ranked = sorted(
        concerts,
        key=lambda c: (-(beh_score.get(c.id, 0.0) + rat_score.get(c.id, 0.0)), c.id),
    )
    # 同一巡演只保留最热的一场：否则 4 张轮播可能全是某轮巡演的不同城市站
    _groups, series_index = build_groups(
        concerts, lambda c: c.id, lambda c: c.title, lambda c: c.artist,
        hard_dup_of=_dup_src,
    )
    uniq, keys, seen_src = [], [], set()
    for c in ranked:
        key = series_key(c.title, c.artist)
        src = _dup_src(c).strip()
        # 铁证同源直接跳过；否则走标题系列判定
        if src and src in seen_src:
            continue
        if any(same_series(key, k2) for k2 in keys):
            continue
        if src:
            seen_src.add(src)
        keys.append(key)
        uniq.append(c)
        if len(uniq) >= pool:
            break
    ranked = uniq

    # 从热度前列里随机抽取，避免每次登录看到的都是同四场
    picks = random.sample(ranked, min(k, len(ranked)))
    # 抽完仍按热度从高到低排，让轮播的第一张就是最火的
    picks.sort(key=lambda c: -(beh_score.get(c.id, 0.0) + rat_score.get(c.id, 0.0)))

    out = []
    for c in picks:
        item = _fill_series(
            schemas.ConcertOut.model_validate(c), series_index.get(c.id, [c])
        )
        data = item.model_dump()
        data["heat"] = round(beh_score.get(c.id, 0.0) + rat_score.get(c.id, 0.0), 1)
        out.append(data)
    return out


@router.get("/{concert_id}", response_model=schemas.ConcertOut)
def get_concert(concert_id: int, db: Session = Depends(get_db)):
    c = db.get(models.Concert, concert_id)
    if not c:
        raise HTTPException(status_code=404, detail="演出不存在")

    # 同系列场次：行业惯例是「一个演出详情页列出所有城市站」，用户在这里换城市。
    # 只列还没开演的场次，已结束的站点没有购票意义。
    rows = (
        db.query(models.Concert)
        .filter(models.Concert.start_time > datetime.now())
        .all()
    )
    groups, index = build_groups(rows, lambda x: x.id, lambda x: x.title, lambda x: x.artist,
                                 hard_dup_of=_dup_src)
    members = index.get(c.id, [c])

    # 同艺人补全：标题写法不同的站点（「陈粒上海演唱会」与
    # 「2026陈粒「一粒」…-泉州站」）归一后不在同一组，但本质是同一轮巡演。
    # 这里按艺人再补一道，保证「选择场次」把该艺人的站点列全。
    have = {m.id for m in members}
    extra = [r for r in rows if r.id not in have and _same_artist(r.artist, c.artist)]
    if extra:
        members = list(members) + extra

    members = sorted(members, key=lambda x: x.start_time)

    out = _fill_series(schemas.ConcertOut.model_validate(c), members)
    out.series_sessions = [_session_brief(m) for m in members]
    return out
