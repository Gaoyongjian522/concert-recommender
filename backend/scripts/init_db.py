"""
数据库初始化脚本：建表 + 注入小样本演示数据 + 预热推荐引擎。

运行（在项目 backend 目录下）：
    python -m scripts.init_db
或：
    python scripts/init_db.py

说明：若数据库已存在数据则跳过，避免重复注入。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import models
from app.database import Base, SessionLocal, engine
from app.data.generator import generate_concerts, generate_interactions, generate_users


def init():
    # 支持 python -m scripts.init_db --force 强制清空旧表后重建（用于票价档位等字段变更后刷新数据）
    if "--force" in sys.argv:
        Base.metadata.drop_all(bind=engine)
        print("[force] 已清空旧表，准备重新注入数据。")
    Base.metadata.create_all(bind=engine)  # 确保表存在
    db = SessionLocal()
    try:
        if db.query(models.Concert).first() and "--force" not in sys.argv:
            print("数据库已存在数据，跳过初始化。如需重置请先清空表。")
            return

        # 覆盖全国 34 省 / 313 地级市，演出量相应放大，保证每个城市都筛得出结果
        concerts = generate_concerts(1000)
        users = generate_users(150)

        concert_ids, user_ids = [], []
        for c in concerts:
            obj = models.Concert(**c)
            db.add(obj)
            db.flush()
            concert_ids.append(obj.id)
        for u in users:
            obj = models.User(
                username=u["username"], password_hash=u["password"],
                province=u.get("province", ""), city=u["city"],
            )
            db.add(obj)
            db.flush()
            user_ids.append(obj.id)

        interactions = generate_interactions(users, concerts)
        for it in interactions:
            uid = user_ids[it["user_idx"]]
            cid = concert_ids[it["concert_idx"]]
            db.add(models.Rating(user_id=uid, concert_id=cid, score=it["score"]))
            for b in it["behaviors"]:
                db.add(models.Behavior(user_id=uid, concert_id=cid, behavior_type=b))
        db.commit()
        print(f"初始化完成：{len(concert_ids)} 场演出，{len(user_ids)} 用户，{len(interactions)} 条交互。")

        # 预热推荐引擎
        from app.recommender.engine import reload
        reload(db)
        print("推荐引擎已预热，可调用 /api/recommend 验证。")
    finally:
        db.close()


if __name__ == "__main__":
    init()
