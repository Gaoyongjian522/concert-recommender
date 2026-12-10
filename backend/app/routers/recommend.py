"""推荐接口：多场景个性化推荐 + 相似演出。"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import W_CONTENT, W_ITEMCF, W_USERCF
from ..database import get_db
from ..preferences import apply_pref_to_recs, load_pref, pref_summary
from ..recommender.engine import engine, ensure_fresh, reload
from ..recommender.runtime import build_options
from ..series import build_groups, same_series
from ..series import series_key as _series_key

router = APIRouter(prefix="/api", tags=["推荐"])


def _dedup_by_series(db: Session, recs: list, k: int) -> list:
    """
    同一巡演只保留排序最高的一场，避免推荐列表同质化。
    调用方通常多取一些候选，去重后再截断到 k 条。
    """
    if not recs:
        return recs
    ids = [cid for cid, _ in recs]
    info = {
        cid: (title, artist, src)
        for cid, title, artist, src in db.query(
            models.Concert.id, models.Concert.title, models.Concert.artist,
            models.Concert.source_url,
        ).filter(models.Concert.id.in_(ids)).all()
    }
    seen, out = set(), []
    seen_keys: list[str] = []
    seen_src: set[str] = set()
    for cid, score in recs:
        title, artist, src = info.get(cid, ("", "", ""))
        src = (src or "").strip()
        # 铁证：同一来源详情页的重复入库（标题写法/艺人字段可能被抓取批次写歪），
        # 直接跳过，避免首页「为你推荐」出现同一场的两张卡。
        if src and src in seen_src:
            continue
        key = _series_key(title, artist)
        # 同一轮巡演的标题常只差冠名/年份（「爱·永恒—…2027新年钢琴音乐会成都站」
        # vs「…钢琴音乐会武汉站」），精确比对会漏，这里用系列近似判定。
        if key in seen or any(same_series(key, k) for k in seen_keys):
            continue
        seen.add(key)
        seen_keys.append(key)
        if src:
            seen_src.add(src)
        out.append((cid, score))
        if len(out) >= k:
            break
    return out


def _reason(scene: str) -> str:
    # 用户可见的推荐理由：避免算法黑话，用大白话表达。
    # home_cold / dimension_cold 为「无历史新用户」的冷启动文案，与热门页刻意区分。
    return {
        "home": "根据你的口味精心挑选",
        "home_cold": "为你发现不同类型的好演出",
        "similar": "和这场风格相近的演出",
        "coldstart": "大家都在看 / 你所在城市的热门",
        "dimension": "你偏好的城市与艺人相关演出",
        "dimension_cold": "按城市为你挑选的演出",
    }.get(scene, "为你推荐")


def _iso(v):
    """把时间安全地转成字符串（datetime 与 str 都能兼容）。"""
    if not v:
        return ""
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _explain_text(ex: dict) -> str:
    """
    把归因结构翻译成用户看得懂的一句话（大白话，不出现算法黑话）。
    这是「可解释推荐」面向用户的那一层：告诉用户「为什么给你推这个」。

    kind 由三路召回的贡献占比得出：
      itemcf  —— 与你看过的某场演出相似（物品协同过滤）
      usercf  —— 口味相近的人也常看（用户协同过滤）
      content —— 标签/艺人/城市匹配（内容过滤）
      both    —— 多路共同作用
    """
    if not ex:
        return ""
    kind = ex.get("kind")
    sources = ex.get("sources") or []
    tags = ex.get("tags") or []
    peers = ex.get("peers") or 0
    cf, ct = ex.get("cf", 0.0), ex.get("content", 0.0)

    if kind == "itemcf" and sources:
        return f"因为你喜欢过《{sources[0]['title']}》，这场和它很像"
    if kind == "usercf" and peers:
        return f"和你口味相近的 {peers} 位观众也关注了这场"
    if kind == "content" and tags:
        return f"和你偏好的「{tags[0]}」高度匹配"
    if sources and peers:
        return f"喜欢《{sources[0]['title']}》的人，也常看这类「{tags[0] if tags else '演出'}」"
    if sources and tags:
        return f"你偏好的「{tags[0]}」里，这场和你之前看过的很像"
    # 兜底：用占比说话
    return f"协同过滤匹配 {int(round(cf * 100))}%、标签匹配 {int(round(ct * 100))}%"


def _build_response(
    user_id, scene, recs, db, explain_map: dict = None,
    pref_hits_map: dict = None, pref_applied: bool = False,
    pref_text: str = "", pref_relaxed: str = "",
) -> schemas.RecommendResponse:
    ids = [cid for cid, _ in recs]
    # 兜底过滤：即便引擎索引比库里慢半拍，也绝不把「已开演/已结束」的演出推给用户
    concerts = (
        {
            c.id: c
            for c in db.query(models.Concert)
            .filter(models.Concert.id.in_(ids), models.Concert.start_time > datetime.now())
            .all()
        }
        if ids else {}
    )
    explain_map = explain_map or {}
    pref_hits_map = pref_hits_map or {}

    # 同系列场次数：卡片角标用（「5 城 6 场」）。只在有结果时才算，避免空请求扫全表。
    series_index: dict[int, list] = {}
    if concerts:
        rows_all = (
            db.query(models.Concert)
            .filter(models.Concert.start_time > datetime.now())
            .all()
        )
        _groups, series_index = build_groups(
            rows_all, lambda x: x.id, lambda x: x.title, lambda x: x.artist,
            hard_dup_of=lambda x: x.source_url or "",
        )

    items = []
    for cid, score in recs:
        c = concerts.get(cid)
        if not c:
            continue
        ex = explain_map.get(cid)
        # 有归因就用归因文案，否则退回场景通用文案（冷启动/相似/维度场景）
        reason = _explain_text(ex) if ex else _reason(scene)
        # 命中的登录偏好放在理由最前面，让用户一眼看到「为什么是这场」
        hits = pref_hits_map.get(cid) or []
        if hits:
            reason = " · ".join(hits[:2]) + " · " + reason
        members = series_index.get(c.id, [c])
        items.append(schemas.RecommendItem(
            concert_id=c.id, title=c.title, artist=c.artist,
            province=c.province or "", city=c.city,
            category=c.category, score=round(score, 4), reason=reason,
            explain=ex, pref_hits=hits,
            # 完整演出信息，供列表卡片直接展示与购票跳转
            venue=c.venue or "", price_tier=c.price_tier or "",
            # 票档/场次明细一并带出：没有这两项时卡片只能显示「价格未知」，
            # 而用户偏偏是按预算筛的，看不到价格会以为筛选没生效。
            price_tiers=c.price_tiers or "", sessions=c.sessions or "",
            start_time=_iso(c.start_time), description=c.description or "",
            poster_url=c.poster_url or "", platform=c.platform or "",
            ticket_url=c.ticket_url or "", duration=c.duration or "",
            language=c.language or "",
            # 同一轮巡演共几场、覆盖哪些城市（卡片显示「多城 N 场」）
            series_count=len(members),
            series_cities=sorted({m.city for m in members if m.city}),
        ))
    return schemas.RecommendResponse(
        user_id=user_id, scene=scene, items=items,
        pref_applied=pref_applied, pref_summary=pref_text, pref_relaxed=pref_relaxed,
    )


@router.get("/recommend", response_model=schemas.RecommendResponse)
def recommend(
    user_id: int,
    scene: str = "home",
    concert_id: int | None = None,
    k: int = 10,
    apply_pref: bool = False,  # 首页推荐专用：是否应用本次登录选择的偏好
    # 实验室运行时开关：不传 = 用 config 默认值；传了只对本次请求生效，不落库
    mmr: bool | None = None,
    mmr_lambda: float | None = None,
    ee: bool | None = None,
    ee_epsilon: float | None = None,
    proxy: bool | None = None,
    dedup: bool | None = None,
    # 融合权重滑块（同样只对本次请求生效）
    w_itemcf: float | None = None,
    w_usercf: float | None = None,
    w_content: float | None = None,
    # 首页显式上报曝光日志，用于「看过却没点」的去重
    log_exposure: bool = False,
    db: Session = Depends(get_db),
):
    # 引擎未加载或数据已变化（演出下架/预售上架/数据重导）时自动重建
    ensure_fresh(db)
    if scene == "similar" and concert_id is None:
        raise HTTPException(status_code=400, detail="similar 场景需提供 concert_id")

    # 不同场景由引擎各自处理冷启动，不再统一退化到热门列表，
    # 从而保证「猜你喜欢 / 热门同城 / 懂你」三页内容彼此不同。
    has_history = user_id in engine.interactions
    display_scene = scene
    if scene in ("home", "dimension") and not has_history:
        display_scene = scene + "_cold"  # 用于展示更贴切的冷启动文案

    # 登录偏好引导：只有首页显式带 apply_pref=1 时才启用。
    # 热门页 / 懂你页 / 详情页相似推荐 / 离线评估一律不受影响，保持原有 CF 结果。
    pref = None
    if apply_pref:
        user = db.get(models.User, user_id)
        if user:
            p = load_pref(user)
            if not p.get("skipped_all"):
                pref = p

    # 启用偏好时多取一些候选：硬约束会筛掉一部分，软偏好重排后也要够去重截断
    candidate_n = max(k * 8, 60) if pref else max(k * 5, 40)
    wi = W_ITEMCF if w_itemcf is None else w_itemcf
    wu = W_USERCF if w_usercf is None else w_usercf
    wc = W_CONTENT if w_content is None else w_content

    # 排序层运行时选项在「首页 + 有历史」时启用；详情页相似推荐、
    # 热门页、离线评估一律保持原有 CF 结果，不受开关影响。
    # 推荐页（/dimension）复用 home 场景，因此自动拥有同一套能力。
    if scene == "home" and has_history:
        overrides = {
            "mmr": mmr, "mmr_lambda": mmr_lambda,
            "ee": ee, "ee_epsilon": ee_epsilon,
            "proxy": proxy, "dedup": dedup,
        }
        opts = build_options(db, user_id, overrides)
    else:
        opts = {}

    recs = engine.recommend(
        user_id=user_id, scene=scene, k=candidate_n,
        w_itemcf=wi, w_usercf=wu, w_content=wc,
        concert_id=concert_id,
        # 新演出属性投影作用在召回阶段：单独开关，避免污染排序层语义
        use_proxy=bool(opts.get("new_item_proxy", False)),
    )
    pref_hits_map, pref_relaxed = {}, ""
    if pref:
        # 约束过滤 + 软偏好重排（底分仍是三路融合分，CF 权重不变）
        recs, pref_relaxed, pref_hits_map = apply_pref_to_recs(db, recs, pref, k)

    # 先做内容层去重（同巡演只留一场），再交给排序层后处理。
    # 这样 MMR / EE 的 K 就是用户真正看到的 K，探索项不会被后续截断吃掉。
    recs = _dedup_by_series(db, recs, max(k * 3, 30))
    if opts:
        recs = engine._postprocess(recs, k, opts)
    else:
        recs = recs[:k]

    # 曝光日志：只记录实际返回给用户的结果，供「曝光 N 次未点击」去重
    if log_exposure and scene == "home" and recs:
        now = datetime.now()
        for cid, _s in recs:
            db.add(models.Exposure(user_id=user_id, concert_id=cid,
                                   scene="home", created_at=now))
        db.commit()

    # 首页个性化推荐额外产出「归因」，让每条推荐都能说出理由（可解释推荐）
    explain_map = {}
    if scene == "home" and has_history:
        try:
            explain_map = {
                e["concert_id"]: e
                for e in engine.explain(
                    user_id, k=candidate_n,
                    w_itemcf=wi, w_usercf=wu, w_content=wc,
                )
            }
        except Exception:  # 归因失败不影响推荐本身
            explain_map = {}
    return _build_response(
        user_id, display_scene, recs, db, explain_map,
        pref_hits_map=pref_hits_map, pref_applied=bool(pref),
        pref_text=pref_summary(pref) if pref else "", pref_relaxed=pref_relaxed,
    )


@router.get("/concerts/{concert_id}/similar", response_model=schemas.RecommendResponse)
def similar_concerts(concert_id: int, user_id: int = 0, k: int = 10, db: Session = Depends(get_db)):
    ensure_fresh(db)
    if not db.get(models.Concert, concert_id):
        raise HTTPException(status_code=404, detail="演出不存在")
    recs = engine.recommend(
        user_id=user_id, scene="similar", k=max(k * 3, 20),
        w_itemcf=W_ITEMCF, w_content=W_CONTENT, concert_id=concert_id,
    )
    recs = _dedup_by_series(db, recs, k)
    return _build_response(user_id, "similar", recs, db)
