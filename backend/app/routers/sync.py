# -*- coding: utf-8 -*-
"""数据同步接口：前端打开首页时据此判断是否需要拉取最新演出。

两个端点：
    GET  /api/sync/status   轻量查询（读本地状态文件，毫秒级，不打第三方站点）
    POST /api/sync/refresh  触发一轮后台同步，立即返回，不阻塞页面

前端典型用法：
    status = GET /api/sync/status
    若 status.last_sync_at 为空或已超过冷却时间 → POST /api/sync/refresh
    轮询 status 直到 running=false，再刷新列表
"""
from fastapi import APIRouter, Query

from ..data.sync import sync_state, trigger_async

router = APIRouter(prefix="/api/sync", tags=["数据同步"])


@router.get("/status")
def status():
    """返回同步状态：上次同步时间、下次可触发时间、上次新增数、各数据源可用性。"""
    return sync_state()


@router.post("/refresh")
def refresh(
    full: bool = Query(False, description="是否全量扫描（首次或数据大改时用）"),
    force: bool = Query(False, description="忽略冷却窗口，强制跑一轮"),
):
    """触发后台同步。已在运行或仍在冷却期时不会重复抓取，返回原因。"""
    return trigger_async(full=full, force=force)
