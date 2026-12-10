"""
智能能力接口：离线评估大屏 + TF-IDF 语义检索。

- GET /api/evaluation          离线评估：核心指标、K 值曲线、8 种算法横向对比
- GET /api/evaluation/advanced 补充实验：分群 / LOO / 负采样 / 显著性 / 消融
- GET /api/search             检索演出：精确匹配（艺人 / 地点 / 标题）优先，语义兜底
"""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import W_CONTENT, W_ITEMCF, W_USERCF
from ..database import get_db
from ..evaluation.advanced import run_all
from ..evaluation.compare import compare_algorithms, weight_scan
from ..intelligence.tfidf import TfidfIndex
from ..recommender.engine import build_interactions_from_db, build_tags_and_meta_from_db
from ..series import build_groups, same_series, series_key

router = APIRouter(prefix="/api", tags=["智能能力"])

# ---------------- TF-IDF 索引（惰性构建 + 进程内缓存） ----------------
_index_cache = {"index": None}


def _get_index(db: Session) -> TfidfIndex:
    """首次调用时基于全库演出构建索引，之后复用（重建数据后调 /api/admin/retrain 会刷新）。"""
    if _index_cache["index"] is None:
        docs = {}
        for c in db.query(models.Concert).filter(models.Concert.status == "active",
                                                   models.Concert.start_time > datetime.now()).all():
            # 文档 = 标题 + 艺人 + 品类 + 城市 + 场馆 + 简介，字段越全语义越准
            docs[c.id] = " ".join([
                c.title or "", c.artist or "", c.category or "",
                c.city or "", c.province or "", c.venue or "",
                (c.description or "")[:200],
            ])
        _index_cache["index"] = TfidfIndex().fit(docs)
    return _index_cache["index"]


def refresh_index():
    """数据变更后清空索引缓存，下次搜索自动重建。"""
    _index_cache["index"] = None


# ---------------- 离线评估 ----------------
# 评估要跑 5 种策略 × 上百用户，单次约 30~70 秒，
# 因此按参数做进程内缓存：相同参数第二次请求直接秒回。
_eval_cache = {}


@router.get("/evaluation")
def evaluation(
    k: int = Query(10, ge=1, le=50),
    w_itemcf: float = Query(W_ITEMCF, ge=0.0, le=2.0),
    w_usercf: float = Query(W_USERCF, ge=0.0, le=2.0),
    w_content: float = Query(W_CONTENT, ge=0.0, le=2.0),
    users_limit: int = Query(80, ge=10, le=500, description="参与评估的用户数，越大越稳但越慢"),
    force: bool = Query(False, description="忽略缓存重新计算"),
    scan: bool = Query(False, description="附带权重敏感性扫描"),
    include_mf: bool = Query(True, description="纳入 ALS / BPR-MF 隐语义对照"),
    db: Session = Depends(get_db),
):
    """
    跑一次离线评估并返回：核心指标、K 值曲线、8 种算法横向对比。

    修复记录（历史缺陷）：build_interactions_from_db() 返回的是
    (interactions, times) 元组，旧代码把整个元组当成交互矩阵传入，
    且调用了已被重命名删除的 w_cf 参数，导致该接口必然报错。
    现在显式解包，并把 times 传给 compare_algorithms 走「按时间留出」协议。
    """
    cache_key = (k, round(w_itemcf, 2), round(w_usercf, 2),
                 round(w_content, 2), users_limit, scan, include_mf)
    if not force and cache_key in _eval_cache:
        return {**_eval_cache[cache_key], "cached": True}

    interactions, times = build_interactions_from_db(db)
    concert_tags, _ = build_tags_and_meta_from_db(db)
    if not interactions:
        return {"empty": True, "message": "暂无交互数据，先注册用户并评分后再来看评估"}

    cmp = compare_algorithms(
        interactions, concert_tags, k=k,
        w_itemcf=w_itemcf, w_usercf=w_usercf, w_content=w_content,
        max_users=users_limit, times=times, protocol="time",
        include_mf=include_mf,
    )
    scan_curve = weight_scan(interactions, concert_tags, k=k,
                             max_users=users_limit, times=times) if scan else None
    payload = {
        "empty": False,
        "cached": False,
        "overview": cmp["overview"],
        "curve": cmp["curve"],
        "compare": cmp["compare"],
        "n_users": cmp["n_users"],
        "n_concerts": cmp["n_concerts"],
        "k": k,
        "protocol": cmp["protocol"],
        "weights": {"w_itemcf": w_itemcf, "w_usercf": w_usercf, "w_content": w_content},
        "weight_scan": scan_curve if scan else None,
    }
    _eval_cache[cache_key] = payload
    return payload


# ---------------- 补充实验（第十章） ----------------
# 分群 / LOO / 负采样 / bootstrap / 消融跑一次约 20~60 秒，按需触发并缓存。
_advanced_cache = {}


@router.get("/evaluation/advanced")
def evaluation_advanced(
    k: int = Query(10, ge=1, le=50),
    users_limit: int = Query(80, ge=10, le=300),
    force: bool = Query(False),
    db: Session = Depends(get_db),
):
    """补充实验：回答「结论是否稳健 / 新用户如何 / 提升是否显著 / 多样性代价」。"""
    cache_key = (k, users_limit)
    if not force and cache_key in _advanced_cache:
        return {**_advanced_cache[cache_key], "cached": True}
    interactions, times = build_interactions_from_db(db)
    concert_tags, _ = build_tags_and_meta_from_db(db)
    if not interactions:
        return {"empty": True, "message": "暂无交互数据"}
    data = run_all(interactions, concert_tags, times, k=k, max_users=users_limit)
    _advanced_cache[cache_key] = data
    return {**data, "cached": False}


# ---------------- 检索：精确匹配优先，语义兜底 ----------------
def _norm(s: str) -> str:
    """统一小写并去掉首尾空白，让中英文与大小写的比较保持一致。"""
    return (s or "").strip().lower()


def _haystack(c: models.Concert) -> str:
    """一场演出的可检索文本：标题 / 艺人 / 城市 / 省份 / 场馆 / 品类。"""
    return _norm(" ".join([
        c.title or "", c.artist or "", c.city or "",
        c.province or "", c.venue or "", c.category or "",
    ]))


def _exact_match(db: Session, kw: str, limit: int = 60):
    """
    精确匹配：用户明确输入艺人名或地点时，只返回真正相关的结果。

    分级顺序（先严后宽，命中即返回，绝不再混入其它演出）：
      1. 地点 —— 城市或省份与关键词完全一致（搜「无锡」就只看无锡）
      2. 艺人 —— 完全一致优先，其次包含（≥2 字，避免单字命中一堆人）
      3. 标题 —— 标题包含关键词（≥2 字）
      4. 多词 —— 「陈粒 无锡」这类组合，要求每个词都出现在同一场演出的文本里

    与语义检索的关键区别：这里**不做巡演折叠**。同一轮巡演的各城市场次
    逐条返回，用户才看得到「陈粒不止无锡站」。
    """
    q = _norm(kw)
    if not q:
        return [], ""

    rows = (
        db.query(models.Concert)
        .filter(models.Concert.status == "active",
                models.Concert.start_time > datetime.now())
        .all()
    )

    # 1) 地点：城市或省份完全一致
    place = [c for c in rows if _norm(c.city) == q or _norm(c.province) == q]
    if place:
        place.sort(key=lambda c: (c.start_time, c.city))
        return place[:limit], "city"

    # 2) 艺人：完全一致 + 包含（≥2 字）+ 标题包含，三者合并去重。
    #    抓取源常把城市名或曲名写进艺人字段（「陈粒上海」「兰亭序·武汉」），
    #    只认艺人字段会让「周杰伦」这类记录凭空消失；只返回艺人命中又会漏掉
    #    「艺人是曲名、标题才写歌手」的场次。所以必须合并而不是早退。
    exact = [c for c in rows if _norm(c.artist) == q]
    loose = [c for c in rows if len(q) >= 2 and q in _norm(c.artist)]
    in_title = [c for c in rows if len(q) >= 2 and q in _norm(c.title)]
    if exact or loose or in_title:
        seen = set()
        artist = []
        for c in exact + loose + in_title:
            if c.id in seen:
                continue
            seen.add(c.id)
            artist.append(c)
        artist.sort(key=lambda c: (c.start_time, c.city))
        return artist[:limit], "artist"

    # 3) 标题包含
    if len(q) >= 2:
        title = [c for c in rows if q in _norm(c.title)]
        if title:
            title.sort(key=lambda c: c.start_time)
            return title[:limit], "title"

    # 4) 多词组合（空格 / 逗号 / 顿号 / 斜杠分隔），要求全部命中同一场
    terms = [t for t in re.split(r"[\s,，、/]+", q) if t]
    if len(terms) > 1:
        hits = [c for c in rows if all(t in _haystack(c) for t in terms)]
        if hits:
            hits.sort(key=lambda c: c.start_time)
            return hits[:limit], "mixed"

    return [], ""


def _pack_exact(rows):
    """精确结果打包：每场独立展示，series_count=1，卡片不再显示「N 场」角标。"""
    out = []
    for c in rows:
        item = schemas.ConcertOut.model_validate(c)
        item.semantic_score = 1.0
        out.append(item)
    return out


@router.get("/search", response_model=list[schemas.ConcertOut])
def semantic_search(
    kw: str = Query(..., min_length=1, description="艺人名、城市名、演出标题或自然语言"),
    k: int = Query(20, ge=1, le=100),
    mode: str = Query("auto", pattern="^(auto|semantic)$",
                      description="auto：精确匹配优先、语义兜底；semantic：强制语义检索"),
    db: Session = Depends(get_db),
):
    """
    检索演出，两级策略：

    1. **精确匹配（先走）**：搜「陈粒」只返回陈粒的各城市全部场次；
       搜「无锡」只返回无锡的演出。不再混入「陈小春」「陈佳」这类沾边结果。
    2. **语义兜底**：精确匹配无结果时才启用 TF-IDF，支持「摇滚」「孟京辉 话剧」
       这类没有直接字面命中的自然语言查询。
    """
    q = kw.strip()

    if mode == "auto":
        # 精确匹配固定给足额度：用户明确搜了艺人/城市，就该看到全部场次。
        # 早期这里按前端的 k（默认 60）截断，导致搜「广东」（94 场）时被砍掉三分之一。
        rows, _hit = _exact_match(db, q, limit=max(k, 300))
        if rows:
            return _pack_exact(rows)

    # ---- 语义兜底（TF-IDF；同轮巡演仍折叠，避免一次占满整个结果页）----
    index = _get_index(db)
    hits = index.search(q, k=k, min_score=0.08)
    if not hits:
        return []
    order = {cid: i for i, (cid, _) in enumerate(hits)}
    sims = {cid: s for cid, s in hits}
    concerts = db.query(models.Concert).filter(
        models.Concert.id.in_(list(order)),
        models.Concert.status == "active",
        models.Concert.start_time > datetime.now(),
    ).all()
    concerts.sort(key=lambda c: order.get(c.id, 999))

    # 同一轮巡演只返回一条（语义分最高的那场）：搜「钢琴音乐会」时，
    # 如果按城市把同一轮巡演的二十个站都列出来，其他结果就被挤没了。
    rows_all = (
        db.query(models.Concert)
        .filter(models.Concert.status == "active",
                models.Concert.start_time > datetime.now())
        .all()
    )
    _groups, series_index = build_groups(
        rows_all, lambda x: x.id, lambda x: x.title, lambda x: x.artist
    )

    # 把语义匹配度塞进 description 之外的字段不方便，这里用 poster_url 之外的方式：
    # 直接给 ORM 对象挂一个临时属性，Pydantic from_attributes 会读取。
    out, seen_keys = [], []
    for c in concerts:
        key = series_key(c.title, c.artist)
        if any(same_series(key, k2) for k2 in seen_keys):
            continue
        seen_keys.append(key)

        members = series_index.get(c.id, [c])
        c.semantic_score = round(sims.get(c.id, 0.0), 4)
        item = schemas.ConcertOut.model_validate(c)
        item.series_count = len(members)
        item.series_cities = sorted({m.city for m in members if m.city})
        out.append(item)
        if len(out) >= k:
            break
    return out


@router.get("/search/explain")
def search_explain(
    kw: str,
    k: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
):
    """检索归因：返回每个结果命中的关键词，解释「为什么它被搜出来」。"""
    index = _get_index(db)
    hits = index.search(kw, k=k, min_score=0.01)
    titles = {c.id: c.title for c in
              db.query(models.Concert).filter(models.Concert.id.in_([h[0] for h in hits])).all()}
    return {
        "keyword": kw,
        "items": [
            {
                "concert_id": cid,
                "title": titles.get(cid, ""),
                "score": round(sim, 4),
                "matched_terms": index.explain_terms(kw, cid),
            }
            for cid, sim in hits
        ],
    }
