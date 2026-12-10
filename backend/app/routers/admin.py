"""
管理接口：模型重训、离线评估、线上指标统计、用户与行为明细。

权限说明：
- /api/admin/login      公开（用于获取 token）
- 其余接口均需 Bearer token（require_admin），未登录返回 401

本系统管理端定位为「只读运维看板」，不开放增删改写接口；
演出/用户信息均来自现有数据表，供答辩演示与系统监控使用。
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .. import schemas
from ..auth.admin_auth import issue_token, require_admin, verify_admin
from ..config import W_CONTENT, W_ITEMCF, W_USERCF
from ..database import get_db
from ..models import Behavior, Concert, Order, Rating, User
from ..recommender.engine import engine, reload

router = APIRouter(prefix="/api/admin", tags=["管理"])


# 省份/城市归一化统一从 data.regions 引用（与前台列表同源），
# 避免两套实现漂移。前端传「广东省」「广东」「厦门市」「台湾」都能正确匹配。
from ..data.regions import norm_city, norm_province  # noqa: E402


class AdminLoginIn(BaseModel):
    username: str
    password: str


def _iso(v):
    """安全地把时间转成字符串。"""
    if not v:
        return ""
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


# ---------------- 登录（公开） ----------------
@router.post("/login")
def admin_login(body: AdminLoginIn, db: Session = Depends(get_db)):
    if not verify_admin(body.username, body.password):
        raise HTTPException(status_code=401, detail="管理员账号或密码错误")
    return {"token": issue_token(body.username), "username": body.username}


# ---------------- 立即同步（需登录） ----------------
@router.post("/sync")
def sync_now(admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """
    手动触发一次实时同步：过期下架 -> 策展真实演出 upsert -> Ticketmaster 国际源 upsert -> 重载引擎。
    返回本次同步报告，便于演示「今天结束的自动去除、新开预售的自动增加」。
    """
    from ..data.sync import sync_all
    report = sync_all(db, include_ticketmaster=True)
    return {"status": "ok", "report": report}


# ---------------- 演出列表（需登录，分页 + 关键词 + 省市筛选） ----------------
@router.get("/concerts")
def list_admin_concerts(
    admin: str = Depends(require_admin),
    page: int = 1,
    size: int = 20,
    category: str = "",
    province: str = "",
    city: str = "",
    keyword: str = "",
    db: Session = Depends(get_db),
):
    """
    管理端专用演出列表：返回标准分页结构 {items, total}（前端管理表格依赖此格式），
    支持按品类 / 省份 / 城市 / 关键词（标题、艺人、描述）筛选。
    省份、城市采用「两端归一化」比较，兼容「广东」「广东省」「台湾省」等写法。
    """
    q = db.query(Concert).filter(Concert.status == "active")  # 只看在售（已结束自动下架）
    if category:
        q = q.filter(Concert.category == category)
    if keyword:
        kw = keyword.strip()
        q = q.filter(
            or_(
                Concert.title.contains(kw),
                Concert.artist.contains(kw),
                Concert.description.contains(kw),
            )
        )
    rows = q.order_by(Concert.start_time).all()

    if province:
        pv = norm_province(province)
        rows = [c for c in rows if norm_province(c.province or "") == pv]
    if city:
        cv = norm_city(city)
        rows = [c for c in rows if norm_city(c.city or "") == cv]

    total = len(rows)
    start = (page - 1) * size
    page_rows = rows[start : start + size]
    return {
        "items": [schemas.ConcertOut.model_validate(c) for c in page_rows],
        "total": total,
        "page": page,
        "size": size,
    }



# ---------------- 重训练（需登录） ----------------
@router.post("/retrain")
def retrain(admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    reload(db)
    # 数据可能已变，清空 TF-IDF 索引缓存，下次搜索自动重建
    try:
        from .intelligence import refresh_index
        refresh_index()
    except Exception:
        pass
    return {"status": "ok", "msg": "推荐引擎已重训"}


# ---------------- 离线评估（需登录） ----------------
@router.get("/evaluate", response_model=schemas.EvaluateResponse)
def evaluate(admin: str = Depends(require_admin), k: int = 10,
             protocol: str = "time", db: Session = Depends(get_db)):
    """
    离线评估（按时间留出协议）。

    注意：这里必须用 build_interactions_from_db 构造 {user: {concert: 分值}} 矩阵，
    不能直接拿 db.query(Rating...) 的元组列表——那只是流水行，不是交互矩阵。
    """
    from ..evaluation.metrics import evaluate as eval_fn
    from ..recommender.engine import build_interactions_from_db

    interactions, times = build_interactions_from_db(db)
    concert_tags, _ = build_tags_and_meta_from_db(db)
    if not interactions:
        raise HTTPException(status_code=400, detail="暂无数据，请先初始化数据库（运行 scripts/init_db.py）")
    metrics = eval_fn(
        interactions, concert_tags, k=k,
        w_itemcf=W_ITEMCF, w_usercf=W_USERCF, w_content=W_CONTENT,
        times=times if protocol == "time" else None,
    )
    return metrics


# ---------------- 统计看板（需登录） ----------------
@router.get("/stats")
def stats(admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """总览统计 + 分布 + 引擎状态，供数据统计看板使用。"""
    n_users = db.query(func.count(User.id)).scalar()
    n_concerts = db.query(func.count(Concert.id)).filter(Concert.status == "active").scalar()
    n_ended = db.query(func.count(Concert.id)).filter(Concert.status == "ended").scalar()
    n_ratings = db.query(func.count(Rating.id)).scalar()
    n_behaviors = db.query(func.count(Behavior.id)).scalar()

    clicks = db.query(func.count(Behavior.id)).filter(Behavior.behavior_type == "click").scalar()
    favorites = db.query(func.count(Behavior.id)).filter(Behavior.behavior_type == "favorite").scalar()
    buys = db.query(func.count(Behavior.id)).filter(Behavior.behavior_type == "buy").scalar()

    # 品类分布
    cat_rows = (
        db.query(Concert.category, func.count(Concert.id))
        .filter(Concert.status == "active")
        .group_by(Concert.category)
        .all()
    )
    category_dist = [{"name": c, "count": n} for c, n in cat_rows]

    # 省份分布
    prov_rows = (
        db.query(Concert.province, func.count(Concert.id))
        .filter(Concert.status == "active")
        .group_by(Concert.province)
        .all()
    )
    province_dist = [{"name": p, "count": n} for p, n in prov_rows]

    # 城市 Top10
    city_rows = (
        db.query(Concert.city, func.count(Concert.id))
        .filter(Concert.status == "active")
        .group_by(Concert.city)
        .order_by(func.count(Concert.id).desc())
        .limit(10)
        .all()
    )
    city_top = [{"name": c, "count": n} for c, n in city_rows]

    # 评分分布（按星级聚合）
    score_rows = (
        db.query(Rating.score, func.count(Rating.id)).group_by(Rating.score).all()
    )
    rating_dist = [{"score": s, "count": n} for s, n in sorted(score_rows, key=lambda x: x[0])]

    # 数据源构成（在售演出按真实 source 字段聚合）
    # 之前这里写死了 real_cn / ticketmaster / volcengine / generated 四个名字，
    # 与实际入库的 real_dahe / real_probe / manual 对不上，统计出来永远是 0。
    src_rows = (
        db.query(Concert.source, func.count(Concert.id))
        .filter(Concert.status == "active")
        .group_by(Concert.source)
        .all()
    )
    source_dist = {(s or "unknown"): n for s, n in src_rows}

    # 引擎状态：引擎可能尚未加载（例如启动后还没拉数据）。
    # 这里顺手 ensure_fresh 一次，保证「算法监控」看到的是真实状态而不是「未加载」假象；
    # 失败也不影响统计本身，所以整体包在 try 里。
    try:
        from ..recommender.engine import ensure_fresh
        ensure_fresh(db)
    except Exception as e:
        print("[admin/stats] 引擎刷新跳过：", e)

    # getattr 拿到 None 后不能再直接取属性，否则整个统计接口 500
    inter = getattr(engine, "interactions", None)
    loaded = bool(inter)
    engine_users = len(inter) if isinstance(inter, dict) else 0

    fav_rate = favorites / clicks if clicks else 0.0
    cvr = buys / clicks if clicks else 0.0
    return {
        "users": n_users,
        "concerts": n_concerts,
        "ended": n_ended,
        "ratings": n_ratings,
        "behaviors": n_behaviors,
        "clicks": clicks,
        "favorites": favorites,
        "buys": buys,
        "favorite_rate": round(fav_rate, 4),
        "cvr_buy_per_click": round(cvr, 4),
        "category_dist": category_dist,
        "province_dist": province_dist,
        "city_top": city_top,
        "rating_dist": rating_dist,
        "source_dist": source_dist,
        "engine_loaded": loaded,
        "engine_users": engine_users,
        "w_itemcf": W_ITEMCF,
        "w_usercf": W_USERCF,
        "w_content": W_CONTENT,
    }


# ---------------- 用户列表（需登录，分页 + 关键词） ----------------
@router.get("/users")
def list_users(
    admin: str = Depends(require_admin),
    page: int = 1,
    size: int = 20,
    keyword: str = "",
    db: Session = Depends(get_db),
):
    q = db.query(User)
    if keyword:
        q = q.filter(User.username.contains(keyword))
    total = q.count()
    users = q.order_by(User.id).offset((page - 1) * size).limit(size).all()

    items = []
    for u in users:
        n_r = db.query(func.count(Rating.id)).filter(Rating.user_id == u.id).scalar()
        n_click = db.query(func.count(Behavior.id)).filter(Behavior.user_id == u.id, Behavior.behavior_type == "click").scalar()
        n_fav = db.query(func.count(Behavior.id)).filter(Behavior.user_id == u.id, Behavior.behavior_type == "favorite").scalar()
        n_buy = db.query(func.count(Behavior.id)).filter(Behavior.user_id == u.id, Behavior.behavior_type == "buy").scalar()
        items.append({
            "id": u.id,
            "username": u.username,
            "province": u.province or "",
            "city": u.city or "",
            "ratings": n_r,
            "clicks": n_click,
            "favorites": n_fav,
            "buys": n_buy,
        })
    return {"total": total, "page": page, "size": size, "items": items}


# ---------------- 用户详情（需登录，含行为明细） ----------------
@router.get("/users/{user_id}")
def user_detail(user_id: int, admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 评分记录（带演出标题、按分数降序）
    rating_rows = (
        db.query(Rating, Concert)
        .join(Concert, Rating.concert_id == Concert.id)
        .filter(Rating.user_id == user_id)
        .order_by(Rating.score.desc())
        .all()
    )
    rating_list = [
        {"concert_id": c.id, "title": c.title, "artist": c.artist, "score": r.score}
        for r, c in rating_rows
    ]

    # 行为明细（最近 50 条）
    behavior_rows = (
        db.query(Behavior, Concert)
        .join(Concert, Behavior.concert_id == Concert.id)
        .filter(Behavior.user_id == user_id)
        .order_by(Behavior.created_at.desc())
        .limit(50)
        .all()
    )
    behavior_list = [
        {"concert_id": c.id, "title": c.title, "type": b.behavior_type, "at": _iso(b.created_at)}
        for b, c in behavior_rows
    ]

    return {
        "id": u.id,
        "username": u.username,
        "province": u.province or "",
        "city": u.city or "",
        "ratings": rating_list,
        "behaviors": behavior_list,
    }


def build_tags_and_meta_from_db(db: Session):
    """复刻 intelligence 中的索引构建，供评估使用（避免循环 import）。"""
    from ..recommender.engine import build_tags_and_meta_from_db as _b
    return _b(db)


# ==================== 管理端：演出增删改 ====================
# 之前管理端只读，演出数据完全依赖抓取。答辩演示「人工维护一场演出」时没有入口，
# 这里补齐最小可用的 CRUD：新增、编辑、下架（软删除，保留历史订单关联）。

class ConcertIn(BaseModel):
    """演出表单。时间接受 "2026-12-01 19:30" / "2026-12-01T19:30" / "2026-12-01"。"""
    title: str
    artist: str = ""
    category: str = "演唱会"
    province: str = ""
    city: str = ""
    venue: str = ""
    start_time: str = ""
    description: str = ""
    ticket_url: str = ""
    poster_url: str = ""
    platform: str = ""
    price_tiers: str = ""     # JSON 数组字符串，与 concerts.price_tiers 同结构


def _parse_dt(s: str):
    """宽松解析时间；解析不出来返回 None，由调用方决定报错还是忽略。"""
    s = (s or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


@router.post("/concerts")
def create_concert(body: ConcertIn, admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """新增一场演出。人工录入的数据标记为 verified=1、source=manual，便于与抓取数据区分。"""
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="演出标题不能为空")
    dt = _parse_dt(body.start_time)
    if not dt:
        raise HTTPException(status_code=400, detail="开演时间格式不正确")

    c = Concert(
        title=body.title.strip(),
        artist=body.artist.strip(),
        category=body.category or "演唱会",
        province=norm_province(body.province or ""),
        city=norm_city(body.city or ""),
        venue=body.venue.strip(),
        start_time=dt,
        description=body.description.strip(),
        ticket_url=body.ticket_url.strip(),
        poster_url=body.poster_url.strip(),
        platform=body.platform.strip() or "人工录入",
        price_tiers=body.price_tiers.strip(),
        status="active",
        source="manual",
        source_id="manual_" + datetime.now().strftime("%Y%m%d%H%M%S%f"),
        verified=1,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return {"status": "ok", "id": c.id}


@router.put("/concerts/{concert_id}")
def update_concert(concert_id: int, body: ConcertIn,
                   admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """编辑演出。空字符串视为「不修改」，避免前端局部提交把字段清空。"""
    c = db.get(Concert, concert_id)
    if not c:
        raise HTTPException(status_code=404, detail="演出不存在")

    for field in ("title", "artist", "category", "venue", "description",
                  "ticket_url", "poster_url", "platform", "price_tiers"):
        val = getattr(body, field, "")
        if val and val.strip():
            setattr(c, field, val.strip())
    if body.province.strip():
        c.province = norm_province(body.province)
    if body.city.strip():
        c.city = norm_city(body.city)
    if body.start_time.strip():
        dt = _parse_dt(body.start_time)
        if not dt:
            raise HTTPException(status_code=400, detail="开演时间格式不正确")
        c.start_time = dt

    db.commit()
    return {"status": "ok", "id": c.id}


@router.delete("/concerts/{concert_id}")
def take_down_concert(concert_id: int, admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """下架演出（软删除）：置 status=ended，用户端立刻不可见，历史订单仍可追溯。"""
    c = db.get(Concert, concert_id)
    if not c:
        raise HTTPException(status_code=404, detail="演出不存在")
    c.status = "ended"
    db.commit()
    return {"status": "ok", "id": c.id}


# ==================== 管理端：订单审核 ====================

class OrderAuditIn(BaseModel):
    action: str          # confirm（确认已购）/ refund（同意退票）/ reject（驳回退票）
    note: str = ""


def _admin_order_out(o: Order, c: Concert | None, username: str = "") -> dict:
    return {
        "id": o.id,
        "order_no": o.order_no,
        "user_id": o.user_id,
        "username": username,
        "concert_id": o.concert_id,
        "concert_title": c.title if c else "",
        "city": c.city if c else "",
        "start_time": _iso(c.start_time) if c else "",
        "tier_zone": o.tier_zone,
        "quantity": o.quantity,
        "amount": o.amount,
        "status": o.status,
        "contact_name": o.contact_name,
        "contact_phone": o.contact_phone,
        "remark": o.remark,
        "refund_reason": o.refund_reason,
        "admin_note": o.admin_note,
        "created_at": _iso(o.created_at),
    }


@router.get("/orders")
def list_admin_orders(
    admin: str = Depends(require_admin),
    page: int = 1,
    size: int = 20,
    status: str = "",
    keyword: str = "",
    db: Session = Depends(get_db),
):
    """订单列表：按状态筛选，支持单号/联系人/演出标题关键词。"""
    q = db.query(Order)
    if status:
        q = q.filter(Order.status == status)
    if keyword:
        kw = keyword.strip()
        q = q.filter(or_(
            Order.order_no.contains(kw),
            Order.contact_name.contains(kw),
            Order.contact_phone.contains(kw),
        ))
    total = q.count()
    rows = q.order_by(Order.created_at.desc()).offset((page - 1) * size).limit(size).all()

    cids = {r.concert_id for r in rows}
    uids = {r.user_id for r in rows}
    concerts = {c.id: c for c in db.query(Concert).filter(Concert.id.in_(cids)).all()} if cids else {}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(uids)).all()} if uids else {}

    items = [
        _admin_order_out(r, concerts.get(r.concert_id), (users.get(r.user_id).username if users.get(r.user_id) else ""))
        for r in rows
    ]

    # 各状态计数，前端做标签页角标
    counts = dict(db.query(Order.status, func.count(Order.id)).group_by(Order.status).all())
    return {"total": total, "page": page, "size": size, "items": items, "counts": counts}


@router.post("/orders/{order_id}/audit")
def audit_order(order_id: int, body: OrderAuditIn,
                admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    """订单审核：确认已购 / 同意退票 / 驳回退票。

    状态机与用户端共用一套语义，非法跳转返回 409 而不是硬改状态。
    """
    o = db.get(Order, order_id)
    if not o:
        raise HTTPException(status_code=404, detail="订单不存在")

    if body.action == "confirm":
        if o.status != "pending":
            raise HTTPException(status_code=409, detail="只有待确认订单可以确认")
        o.status = "confirmed"
    elif body.action == "refund":
        if o.status != "refund_requested":
            raise HTTPException(status_code=409, detail="只有退票申请中的订单可以同意")
        o.status = "refunded"
    elif body.action == "reject":
        if o.status != "refund_requested":
            raise HTTPException(status_code=409, detail="只有退票申请中的订单可以驳回")
        o.status = "confirmed"
    else:
        raise HTTPException(status_code=400, detail="未知操作")

    if body.note.strip():
        o.admin_note = body.note.strip()[:200]
    db.commit()
    return {"status": "ok", "id": o.id, "now": o.status}
