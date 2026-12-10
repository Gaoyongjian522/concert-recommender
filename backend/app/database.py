"""
SQLAlchemy 引擎与会话管理。

关键点：
- 完全由 DATABASE_URL 决定底层数据库，业务代码不感知 SQLite / MySQL 差异。
- get_db() 作为 FastAPI 依赖，保证每请求一个会话、结束自动关闭。
"""
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import DATABASE_URL

# SQLite 需关闭同线程检查，否则多线程服务会报错；MySQL 不需要
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def get_db():
    """FastAPI 依赖：提供数据库会话，请求结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_extra_columns():
    """
    幂等补齐「后加的字段」——给旧库做轻量迁移。

    SQLAlchemy 的 create_all() 只会建新表，不会给已存在的表加列。
    本项目数据库里存着 200 场逐条核验过的真实演出，绝不能为了加字段而删库重建。
    这里先 inspect 现有列，缺哪列才 ALTER TABLE 补哪列；列已存在则什么都不做。
    VARCHAR(2048) 在 SQLite 与 MySQL 上都能带默认值，保证两种数据库都可用。
    """
    insp = inspect(engine)
    if "users" not in insp.get_table_names():
        return  # 全新库：create_all() 会按模型定义一次性建好，无需迁移
    cols = {c["name"] for c in insp.get_columns("users")}
    with engine.begin() as conn:
        if "pref_json" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN pref_json VARCHAR(2048) DEFAULT ''"))
        if "pref_updated_at" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN pref_updated_at DATETIME"))
