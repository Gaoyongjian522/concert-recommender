"""
算法调试接口：把「三路召回 → 融合 → 排序层」的中间结果摊开给实验室页面。

纯只读接口，不写数据库、不修改 .env，所有开关与权重都只对本次请求生效。
作用：答辩现场可以当场拖动权重、开关 MMR/EE，直观展示协同过滤是怎么工作的。
"""
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import models
from ..config import W_CONTENT, W_ITEMCF, W_USERCF
from ..database import get_db
from ..recommender.engine import (build_tags_and_meta_from_db, engine,
                                  ensure_fresh)
from ..recommender.runtime import build_options, current_defaults
from ..recommender.utils import top_k

router = APIRouter(prefix="/api/debug", tags=["算法调试"])


def _info(db: Session, ids) -> dict:
    """批量取演出展示信息，避免 N+1 查询。"""
    ids = list(dict.fromkeys(ids))[:120]
    if not ids:
        return {}
    rows = db.query(models.Concert).filter(models.Concert.id.in_(ids)).all()
    return {
        c.id: {
            "concert_id": c.id,
            "title": c.title or "",
            "artist": c.artist or "",
            "city": c.city or "",
            "category": c.category or "",
        }
        for c in rows
    }


def _items(ranked, info: dict) -> list:
    out = []
    for cid, score in ranked:
        d = dict(info.get(cid) or {"concert_id": cid, "title": f"#{cid}"})
        d["score"] = round(float(score), 4)
        out.append(d)
    return out


@router.get("/options")
def debug_options():
    """线上默认开关与权重，实验室页面据此初始化滑块。"""
    return {
        "defaults": current_defaults(),
        "weights": {"w_itemcf": W_ITEMCF, "w_usercf": W_USERCF, "w_content": W_CONTENT},
    }


@router.get("/recall")
def debug_recall(
    user_id: int,
    k: int = 8,
    w_itemcf: float | None = None,
    w_usercf: float | None = None,
    w_content: float | None = None,
    mmr: bool | None = None,
    mmr_lambda: float | None = None,
    ee: bool | None = None,
    ee_epsilon: float | None = None,
    proxy: bool | None = None,
    dedup: bool | None = None,
    db: Session = Depends(get_db),
):
    """同一用户、同一次请求下，四路结果并排：ItemCF / UserCF / 内容 / 融合 / 线上最终。"""
    ensure_fresh(db)
    wi = W_ITEMCF if w_itemcf is None else w_itemcf
    wu = W_USERCF if w_usercf is None else w_usercf
    wc = W_CONTENT if w_content is None else w_content
    size = max(k * 5, 40)

    cf_item, cf_user, ct = engine._recall(user_id, size=size)
    fused = engine._fuse(cf_item, cf_user, ct, wi, wu, wc)
    ranked = top_k(fused, size)
    overrides = {
        "mmr": mmr, "mmr_lambda": mmr_lambda,
        "ee": ee, "ee_epsilon": ee_epsilon,
        "proxy": proxy, "dedup": dedup,
    }
    opts = build_options(db, user_id, overrides)
    # 先按系列去重（与首页口径一致），再走排序层，保证实验室与首页可比
    from ..routers.recommend import _dedup_by_series
    deduped = _dedup_by_series(db, ranked, max(k * 3, 30))
    final = engine._postprocess(deduped, k, opts)

    ids = ([c for c, _ in top_k(cf_item, k)] +
           [c for c, _ in top_k(cf_user, k)] +
           [c for c, _ in top_k(ct, k)] +
           [c for c, _ in final])
    info = _info(db, ids)
    parts = [
        {"key": "itemcf", "name": "物品协同过滤 ItemCF", "items": _items(top_k(cf_item, k), info)},
        {"key": "usercf", "name": "用户协同过滤 UserCF", "items": _items(top_k(cf_user, k), info)},
        {"key": "content", "name": "内容过滤（兜底）", "items": _items(top_k(ct, k), info)},
        {"key": "hybrid", "name": "三路融合（未后处理）", "items": _items(top_k(fused, k), info)},
        {"key": "final", "name": "线上最终 Top-K", "items": _items(final, info)},
    ]
    return {
        "user_id": user_id, "k": k, "parts": parts,
        "weights": {"w_itemcf": wi, "w_usercf": wu, "w_content": wc},
        "options": {key: opts.get(key) for key in
                    ("mmr", "mmr_lambda", "ee", "ee_epsilon", "new_item_proxy")},
        "has_history": bool(engine.interactions.get(user_id)),
    }


@router.get("/similarity")
def debug_similarity(user_id: int, k: int = 8, db: Session = Depends(get_db)):
    """ItemCF 相似度热力图：用户历史演出 × 候选演出。"""
    ensure_fresh(db)
    user_items = engine.interactions.get(user_id, {})
    # 取分值最高的 6 场历史演出作行，融合分 Top-K 作列
    history = [c for c, _ in sorted(user_items.items(), key=lambda kv: -kv[1])[:6]]
    cf_item, cf_user, ct = engine._recall(user_id, size=max(k * 5, 40))
    fused = engine._fuse(cf_item, cf_user, ct)
    candidates = [c for c, _ in top_k(fused, k)]
    info = _info(db, history + candidates)
    raw = [[engine.item_sim.get(h, {}).get(c, 0.0) for c in candidates] for h in history]
    peak = max((v for row in raw for v in row), default=0.0) or 1.0
    matrix = [[round(v / peak, 4) for v in row] for row in raw]
    return {
        "user_id": user_id,
        "history": [info.get(h, {"concert_id": h, "title": f"#{h}"}) for h in history],
        "candidates": [info.get(c, {"concert_id": c, "title": f"#{c}"}) for c in candidates],
        "matrix": matrix,
        "proxy_items": [
            info.get(c, {"concert_id": c, "title": f"#{c}"})
            for c in list(getattr(engine, "proxy_cols", {}) or {})[:10]
        ],
        "note": "数值为 ItemCF 共现相似度按本表最大值归一化后的结果",
    }


def _neighbors(user_id: int, k: int = 5, db: Session = None) -> list:
    """UserCF 近邻用户 + 共同看过的演出（实验室与口味画像页共用）。"""
    mine = set(engine.interactions.get(user_id, {}))
    sims = sorted(engine.user_sim.get(user_id, {}).items(), key=lambda kv: -kv[1])[:k]
    shared_all = set()
    out = []
    for other, sim in sims:
        common = sorted(mine & set(engine.interactions.get(other, {})))
        shared_all.update(common[:3])
        out.append({
            "user_id": other,
            "similarity": round(float(sim), 4),
            "n_shared": len(common),
            "shared_ids": common[:5],
        })
    info = _info(db, shared_all) if db is not None else {}
    for row in out:
        row["shared"] = [
            info.get(c, {"concert_id": c, "title": f"#{c}"}) for c in row["shared_ids"]
        ]
    return out


@router.get("/neighbors")
def debug_neighbors(user_id: int, k: int = 5, db: Session = Depends(get_db)):
    ensure_fresh(db)
    return {"user_id": user_id, "neighbors": _neighbors(user_id, k, db)}


@router.get("/taste")
def debug_taste(user_id: int, db: Session = Depends(get_db)):
    """用户口味画像：标签云、近邻用户、行为→相似演出的依据时间线。"""
    ensure_fresh(db)
    user_items = engine.interactions.get(user_id, {})
    ids = list(user_items)
    info = _info(db, ids)

    # 标签云：按「交互分值加权」聚合歌手/城市/品类/曲风标签
    tag_scores = {}
    for cid, weight in user_items.items():
        c = info.get(cid, {})
        for key in ("artist", "city", "category"):
            v = c.get(key)
            # artist 字段里有少量「标题截断」的历史脏值，
            # 过滤掉过长或带分隔符的，保证口味标签里只出现读得通的人名/团名
            if key == "artist" and v and (
                len(v) > 10 or any(ch in v for ch in "｜|·「」《》【】[]（）")
            ):
                continue
            if v:
                tag_scores[v] = tag_scores.get(v, 0.0) + float(weight)
    style_rows = []
    if ids:
        style_rows = (
            db.query(models.ConcertTag.tag_value)
            .filter(models.ConcertTag.tag_type == "style",
                    models.ConcertTag.concert_id.in_(ids))
            .all()
        )
    for (s,) in style_rows:
        if s:
            tag_scores[s] = tag_scores.get(s, 0.0) + 1.0
    tags = [
        {"name": n, "weight": round(v, 2)}
        for n, v in sorted(tag_scores.items(), key=lambda kv: -kv[1])[:18]
    ]

    # 依据时间线：最近 8 条正向行为，各自带出 ItemCF 最相似的 2 场演出
    behaviors = (
        db.query(models.Behavior)
        .filter(models.Behavior.user_id == user_id,
                models.Behavior.behavior_type != "dislike")
        .order_by(models.Behavior.created_at.desc()).limit(8).all()
    )
    timeline_ids = set()
    timeline = []
    for b in behaviors:
        sims = sorted(engine.item_sim.get(b.concert_id, {}).items(),
                      key=lambda kv: -kv[1])[:2]
        timeline_ids.update(c for c, _ in sims)
        timeline_ids.add(b.concert_id)
        timeline.append({
            "type": b.behavior_type,
            "concert_id": b.concert_id,
            "at": b.created_at.isoformat() if b.created_at else "",
            "triggered": [c for c, _ in sims],
        })
    tinfo = _info(db, timeline_ids)
    for row in timeline:
        row["title"] = tinfo.get(row["concert_id"], {}).get("title", "")
        row["triggered_titles"] = [
            tinfo.get(c, {}).get("title", f"#{c}") for c in row["triggered"]
        ]

    return {
        "user_id": user_id,
        "n_interactions": len(user_items),
        "tags": tags,
        "neighbors": _neighbors(user_id, 5, db),
        "timeline": timeline,
        "has_history": bool(user_items),
    }
