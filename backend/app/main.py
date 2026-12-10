"""
FastAPI 应用入口。

启动：uvicorn app.main:app --reload --port 8000
交互式文档：http://127.0.0.1:8000/docs
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .database import Base, engine as sa_engine, ensure_extra_columns
from . import models  # 确保模型注册到元数据
from .routers import (admin, behaviors, concerts, debug, intelligence, orders, preferences,
                     ratings, recommend, regions, report, sync, users)

app = FastAPI(title="演唱会门票个性化推荐系统", version="1.0.0")

# 允许前端（Vue 开发服务器）跨域调用
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup():
    # 开发期自动建表；生产请用 schema.sql / 迁移工具
    Base.metadata.create_all(bind=sa_engine)
    # 旧库补列（登录偏好字段）：只 ALTER TABLE，不重建，真实演出数据不丢失
    try:
        ensure_extra_columns()
    except Exception as e:
        print("[startup] 轻量迁移跳过：", e)

    from .database import SessionLocal
    from .data.sync import start_scheduler, trigger_async

    # 幂等补齐「音乐风格」标签：偏好弹窗的风格选项与歌名匹配都依赖它。
    # 新增真实演出、或标注规则调整后，重启即自动重算，不改动演出本身。
    db = SessionLocal()
    try:
        from .music_style import ensure_style_tags
        ensure_style_tags(db)
    except Exception as e:
        print("[startup] 风格标签跳过：", e)
    finally:
        db.close()

    # 启动即抓取：后台线程拉一轮最新演出，服务照常对外可用，不阻塞启动。
    # 首次使用（从未同步过）走全量扫描，之后走增量（约 1~2 分钟），避免每次重启都翻全站。
    # 抓完自动重载推荐引擎与语义索引，新演出一进来就能被推荐和搜索到。
    try:
        from .data.sync import _load_state
        first_run = not bool(_load_state().get("last_sync_at"))
        r = trigger_async(full=first_run)
        print(f"[startup] 已触发启动同步（{'全量' if first_run else '增量'}）：{r}")
    except Exception as e:
        print("[startup] 启动同步触发失败：", e)

    # 兜底：即使没人打开页面，每 6 小时也拉一轮；与打开页面触发共用同一把锁
    start_scheduler(interval_hours=6)



app.include_router(users.router)
app.include_router(orders.router)
app.include_router(report.router)
app.include_router(preferences.router)
app.include_router(regions.router)
app.include_router(concerts.router)
app.include_router(sync.router)
app.include_router(ratings.router)
app.include_router(behaviors.router)
app.include_router(recommend.router)
app.include_router(intelligence.router)
app.include_router(debug.router)
app.include_router(admin.router)


# ---------------- 单端口托管前端（公网分享用） ----------------
# 只要 frontend/dist-web 存在（npm run build:web 的产物），后端就同时当静态服务器：
# 页面、海报、接口全部同源，公网只需要暴露 8000 一个端口，不用给前端再开隧道。
# 海报不打包进产物，直接映射 frontend/public/posters，避免 164MB 被复制两份。
from pathlib import Path as _Path

from fastapi.responses import FileResponse as _FileResponse
from fastapi.staticfiles import StaticFiles as _StaticFiles

_ROOT = _Path(__file__).resolve().parents[2]          # 项目根 concert-recommender/
_WEB = _ROOT / "frontend" / "dist-web"                # 前端生产包
_POSTERS = _ROOT / "frontend" / "public" / "posters"  # 海报原图目录

WEB_BUILT = (_WEB / "index.html").is_file()

if WEB_BUILT:
    if (_WEB / "assets").is_dir():
        app.mount("/assets", _StaticFiles(directory=_WEB / "assets"), name="assets")
    if _POSTERS.is_dir():
        app.mount("/posters", _StaticFiles(directory=_POSTERS), name="posters")


if WEB_BUILT:
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        """前端是 history 路由（/browse、/orders…），刷新子路径时统一回 index.html。"""
        target = (_WEB / full_path).resolve()
        # 只放行 dist-web 内的真实文件，防止 ../ 穿越
        if full_path and target.is_file() and str(target).startswith(str(_WEB)):
            return _FileResponse(target)
        return _FileResponse(_WEB / "index.html")
else:
    @app.get("/")
    def root():
        return {"name": "演唱会门票个性化推荐系统", "docs": "/docs", "version": "1.0.0"}

# 触发重载：数据已重建，需要重新加载推荐引擎
