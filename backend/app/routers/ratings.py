"""显式评分接口。写入后触发引擎热更新，使推荐即时反映新评分。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db

router = APIRouter(prefix="/api/ratings", tags=["评分"])


@router.post("", status_code=201)
def create_rating(body: schemas.RatingIn, db: Session = Depends(get_db)):
    if not db.get(models.User, body.user_id) or not db.get(models.Concert, body.concert_id):
        raise HTTPException(status_code=404, detail="用户或演出不存在")
    # 同一用户对同一演出仅保留最新评分（覆盖更新）
    existing = (
        db.query(models.Rating)
        .filter(models.Rating.user_id == body.user_id, models.Rating.concert_id == body.concert_id)
        .first()
    )
    if existing:
        existing.score = body.score
    else:
        db.add(models.Rating(user_id=body.user_id, concert_id=body.concert_id, score=body.score))
    db.commit()

    # 热更新推荐引擎（数据量小，演示可接受）
    from ..recommender.engine import reload
    reload(db)
    return {"status": "ok", "msg": "评分已记录，推荐已更新"}
