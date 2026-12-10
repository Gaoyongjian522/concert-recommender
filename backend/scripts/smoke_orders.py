# -*- coding: utf-8 -*-
"""订单链路冒烟测试：创建 → 查询 → 标记已购 → 申请退票 → 管理端审核。

只读写本机开发服务（localhost:8000），不碰真实支付，跑完会留下一条测试订单，
用于验证「用户端与管理端」两套接口的状态机是否配合正确。

用法：
    python scripts/smoke_orders.py
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime

BASE = "http://localhost:8000"
ADMIN = ("admin", "admin123")   # 与 .env 中的默认管理员一致


def call(method: str, path: str, body: dict | None = None, token: str = ""):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "_body": e.read().decode()[:300]}


def main() -> int:
    print("1) 取一个可下单的演出与用户")
    concerts = call("GET", "/api/concerts?page=1&size=1")
    if not concerts:
        print("   没有可用演出，先同步数据")
        return 1
    c = concerts[0]
    print(f"   演出 #{c['id']} {c['title'][:20]} | {c.get('city')}")

    # 体验账号 user_000 的 id 从登录接口拿
    login = call("POST", "/api/users/login", {"username": "user_000", "password": "123456"})
    uid = login.get("id")
    if not uid:
        print("   登录失败：", login)
        return 1
    print(f"   用户 #{uid} {login.get('username')}")

    print("2) 创建订单")
    order = call("POST", "/api/orders", {
        "user_id": uid, "concert_id": c["id"],
        "tier_zone": "", "quantity": 2,
        "contact_name": "冒烟测试", "contact_phone": "13800000000",
        "remark": "自动化测试，可忽略",
    })
    if "id" not in order:
        print("   失败：", order)
        return 1
    oid = order["id"]
    print(f"   订单 {order['order_no']} | 状态 {order['status']} | 金额 ¥{order['amount']}")

    print("3) 我的订单列表")
    mine = call("GET", f"/api/orders?user_id={uid}")
    print(f"   共 {len(mine)} 条，最新状态 {mine[0]['status'] if mine else '-'}")

    print("4) 标记已购")
    r = call("POST", f"/api/orders/{oid}/confirm?user_id={uid}")
    print("   ->", r.get("status") or r)

    print("5) 申请退票")
    r = call("POST", f"/api/orders/{oid}/refund?user_id={uid}", {"reason": "行程有变（测试）"})
    print("   ->", r.get("status") or r)

    print("6) 管理端查看待审核订单")
    token = call("POST", "/api/admin/login", {"username": ADMIN[0], "password": ADMIN[1]}).get("token", "")
    if not token:
        print("   管理员登录失败")
        return 1
    lst = call("GET", "/api/admin/orders?status=refund_requested&size=5", token=token)
    print(f"   退票申请 {lst.get('total')} 条，计数 {lst.get('counts')}")

    print("7) 管理员同意退票")
    r = call("POST", f"/api/admin/orders/{oid}/audit", {"action": "refund", "note": "同意，测试数据"}, token=token)
    print("   ->", r)

    print("8) 管理端演出 CRUD 抽查（新增→编辑→下架）")
    created = call("POST", "/api/admin/concerts", {
        "title": "冒烟测试演出（可删除）", "artist": "测试艺人",
        "category": "演唱会", "province": "福建", "city": "福州",
        "venue": "测试场馆", "start_time": "2027-01-01 19:30",
        "price_tiers": '[{"zone":"看台","price":180}]',
    }, token=token)
    print("   新增 ->", created)
    if created.get("id"):
        cid = created["id"]
        print("   编辑 ->", call("PUT", f"/api/admin/concerts/{cid}",
                              {"title": "", "venue": "测试场馆 B"}, token=token))
        print("   下架 ->", call("DELETE", f"/api/admin/concerts/{cid}", token=token))

    print(f"\n完成于 {datetime.now():%H:%M:%S}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
