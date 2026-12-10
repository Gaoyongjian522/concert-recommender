"""
行为接口：点击/收藏/购买/不感兴趣 + 推荐曝光日志。

- 正向行为会改变交互矩阵，写完立即 reload 引擎；
- dislike 是负反馈，不进入交互矩阵（见 engine.build_interactions_from_db 的过滤），
  因此无需重建相似度矩阵，由 feedback_options() 每次实时读表生效；
- 点「不感兴趣」时顺带返回一条「不在当前屏幕上的」新推荐，前端无需刷新即可补位。
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..recommender.runtime import build_options

router = APIRouter(prefix="/api/behaviors", tags=["行为"])


def _replacement(db: Session, user_id: int, visible_ids: list) -> dict | None:
    """从当前推荐候选中挑一条用户没在屏幕上见过、也没点过不感兴趣的演出。"""
    from ..recommender.engine import engine, ensure_fresh

    ensure_fresh(db)
    opts = build_options(db, user_id)
    recs = engine.recommend(
        user_id=user_id, scene="home", k=max(len(visible_ids) + 8, 20), options=opts
    ) if getattr(engine, "interactions", None) else []

    blocked = set(visible_ids or [])
    blocked |= set(opts.get("disliked") or set())
    blocked |= set(opts.get("excluded") or set())
    for cid, score in recs:
        if cid in blocked:
            continue
        c = db.get(models.Concert, cid)
        if not c:
            continue
        # 字段与 /api/recommend 的 RecommendItem 对齐，前端可直接替换卡片
        return {
            "concert_id": c.id,
            "title": c.title or "",
            "artist": c.artist or "",
            "city": c.city or "",
            "province": c.province or "",
            "category": c.category or "",
            "venue": c.venue or "",
            "price_tier": c.price_tier or "",
            "start_time": c.start_time.isoformat() if c.start_time else "",
            "poster_url": c.poster_url or "",
            "sale_status": c.sale_status,
            "score": round(score, 4),
            "reason": "根据你的口味换一场",
        }
    return None


@router.post("", status_code=201)
def create_behavior(body: schemas.BehaviorIn, db: Session = Depends(get_db)):
    if not db.get(models.User, body.user_id) or not db.get(models.Concert, body.concert_id):
        raise HTTPException(status_code=404, detail="用户或演出不存在")

    db.add(models.Behavior(
        user_id=body.user_id, concert_id=body.concert_id,
        behavior_type=body.behavior_type,
    ))
    db.commit()

    negative = body.behavior_type == "dislike"
    if not negative:
        # 只有正向行为会影响协同过滤矩阵，需要热更新引擎
        from ..recommender.engine import reload
        reload(db)

    result = {"status": "ok", "msg": f"行为 {body.behavior_type} 已记录"}
    if negative:
        result["replacement"] = _replacement(db, body.user_id, body.visible_ids)
        result["msg"] = "已记录，稍后会少推这类演出"
    return result


@router.post("/exposures", status_code=201)
def log_exposures(body: schemas.ExposureIn, db: Session = Depends(get_db)):
    """前端上报「本轮推荐给用户看了哪些演出」，用于曝光去重与在线反馈闭环。"""
    if not db.get(models.User, body.user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    # 去重同一批里重复的 id，避免一次请求写多条相同曝光
    ids = list(dict.fromkeys(body.concert_ids))[:50]
    if not ids:
        return {"status": "ok", "n": 0}
    now = datetime.now()
    for cid in ids:
        db.add(models.Exposure(
            user_id=body.user_id, concert_id=cid,
            scene=body.scene or "home", created_at=now,
        ))
    db.commit()
    return {"status": "ok", "n": len(ids)}
