# -*- coding: utf-8 -*-
"""用户端订单接口：购票意向单的创建、查询、取消、标记已购、申请退票。

定位见 models.Order 的注释：不做在线选座与真实支付，
订单只承载「选了哪一档、几张、给谁看」以及售后（退票申请）流转。

状态机（非法跳转一律 409，不静默改状态）：
    pending → confirmed / cancelled
    confirmed → refund_requested
    refund_requested → refunded / rejected（管理员操作，见 routers/admin.py）
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Behavior, Concert, Order, User

router = APIRouter(prefix="/api/orders", tags=["订单"])

# 允许用户直接取消的状态：已进入退票流程的不能直接取消，必须走审核
CANCELLABLE = {"pending"}
# 允许用户申请退票的状态
REFUNDABLE = {"confirmed"}


class OrderIn(BaseModel):
    """创建订单入参。金额由后端按演出票档重算，前端传的价格仅作校验参考。"""
    user_id: int
    concert_id: int
    tier_zone: str = ""
    quantity: int = Field(default=1, ge=1, le=6)
    contact_name: str = ""
    contact_phone: str = ""
    remark: str = ""


class RefundIn(BaseModel):
    reason: str = ""


def _order_no() -> str:
    """单号：日期 + 6 位随机，便于人工核对（如 20261123-8F3A21）。"""
    return datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6].upper()


def _price_of(concert: Concert, tier_zone: str) -> float:
    """从演出的 price_tiers 里取所选档位单价；没匹配到就取最低档。"""
    import json

    try:
        tiers = json.loads(concert.price_tiers or "[]")
    except Exception:
        tiers = []
    prices = [(t.get("zone", ""), float(t.get("price") or 0)) for t in tiers if isinstance(t, dict)]
    if not prices:
        return 0.0
    for zone, price in prices:
        if zone and zone == tier_zone:
            return price
    return min(p for _, p in prices if p > 0) if any(p > 0 for _, p in prices) else 0.0


def _out(order: Order, concert: Concert | None = None) -> dict:
    """统一的订单响应结构：订单字段 + 扁平化的演出摘要，前端一次拿全。"""
    c = concert
    return {
        "id": order.id,
        "order_no": order.order_no,
        "user_id": order.user_id,
        "concert_id": order.concert_id,
        "tier_zone": order.tier_zone,
        "unit_price": order.unit_price,
        "quantity": order.quantity,
        "amount": order.amount,
        "status": order.status,
        "contact_name": order.contact_name,
        "contact_phone": order.contact_phone,
        "remark": order.remark,
        "refund_reason": order.refund_reason,
        "admin_note": order.admin_note,
        "created_at": order.created_at.isoformat() if order.created_at else "",
        "updated_at": order.updated_at.isoformat() if order.updated_at else "",
        "concert": {
            "id": c.id,
            "title": c.title,
            "city": c.city,
            "venue": c.venue,
            "category": c.category,
            "start_time": c.start_time.isoformat() if c.start_time else "",
            "poster_url": c.poster_url,
            "ticket_url": c.ticket_url,
        } if c else None,
    }


@router.post("")
def create_order(body: OrderIn, db: Session = Depends(get_db)):
    """创建购票意向单。金额按票价表重算，不信任前端传值。"""
    if not db.get(User, body.user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    concert = db.get(Concert, body.concert_id)
    if not concert:
        raise HTTPException(status_code=404, detail="演出不存在")
    if concert.sale_status == "ended":
        raise HTTPException(status_code=409, detail="该演出已结束，无法下单")

    unit = _price_of(concert, body.tier_zone)
    order = Order(
        order_no=_order_no(),
        user_id=body.user_id,
        concert_id=body.concert_id,
        tier_zone=body.tier_zone,
        unit_price=unit,
        quantity=body.quantity,
        amount=round(unit * body.quantity, 2),
        status="pending",
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        remark=body.remark,
    )
    db.add(order)

    # 首次为该演出下单时补一条 buy 行为：下单是比点击更强的正向信号，
    # 让协同过滤立刻吃到这次意向；重复下单不重复计入，避免刷高权重。
    exists = (
        db.query(Behavior)
        .filter(Behavior.user_id == body.user_id,
                Behavior.concert_id == body.concert_id,
                Behavior.behavior_type == "buy")
        .first()
    )
    if not exists:
        db.add(Behavior(user_id=body.user_id, concert_id=body.concert_id, behavior_type="buy"))

    db.commit()
    db.refresh(order)
    return _out(order, concert)


@router.get("")
def list_orders(user_id: int, status: str = "", db: Session = Depends(get_db)):
    """我的订单：按时间倒序，可按状态过滤。"""
    q = db.query(Order).filter(Order.user_id == user_id)
    if status:
        q = q.filter(Order.status == status)
    rows = q.order_by(Order.created_at.desc()).limit(200).all()

    # 一次把相关演出取出来，避免 N+1 查询
    ids = {r.concert_id for r in rows}
    concerts = {c.id: c for c in db.query(Concert).filter(Concert.id.in_(ids)).all()} if ids else {}
    return [_out(r, concerts.get(r.concert_id)) for r in rows]


def _get(db: Session, order_id: int, user_id: int) -> Order:
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.user_id != user_id:
        raise HTTPException(status_code=403, detail="无权操作他人订单")
    return order


@router.post("/{order_id}/confirm")
def confirm_order(order_id: int, user_id: int, db: Session = Depends(get_db)):
    """用户从官方平台付完款回来，标记「已购」。"""
    order = _get(db, order_id, user_id)
    if order.status != "pending":
        raise HTTPException(status_code=409, detail="当前状态不可标记已购")
    order.status = "confirmed"
    db.commit()
    return _out(order, db.get(Concert, order.concert_id))


@router.post("/{order_id}/cancel")
def cancel_order(order_id: int, user_id: int, db: Session = Depends(get_db)):
    """取消尚未付款的意向单。"""
    order = _get(db, order_id, user_id)
    if order.status not in CANCELLABLE:
        raise HTTPException(status_code=409, detail="当前状态不可取消")
    order.status = "cancelled"
    db.commit()
    return _out(order, db.get(Concert, order.concert_id))


@router.post("/{order_id}/refund")
def request_refund(order_id: int, body: RefundIn, user_id: int, db: Session = Depends(get_db)):
    """提交退票申请，等待管理员审核（不涉及真实退款，退款在官方渠道完成）。"""
    order = _get(db, order_id, user_id)
    if order.status not in REFUNDABLE:
        raise HTTPException(status_code=409, detail="当前状态不可申请退票")
    order.status = "refund_requested"
    order.refund_reason = (body.reason or "").strip()[:200]
    db.commit()
    return _out(order, db.get(Concert, order.concert_id))
