"""
模型重训脚本：从数据库重新构建协同过滤相似度与内容特征，刷新推荐引擎缓存。

运行：python -m scripts.retrain
等价于调用 POST /api/admin/retrain。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.recommender.engine import reload


def main():
    db = SessionLocal()
    try:
        reload(db)
        print("推荐引擎重训完成。")
    finally:
        db.close()


if __name__ == "__main__":
    main()
