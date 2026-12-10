# -*- coding: utf-8 -*-
"""已人工核实的地方演出种子（票务站未收录 / 收录不全的那一类）。

为什么单独放一层：
    自动抓取只能覆盖「票务站收录了」的演出。像「音综王牌·超级LIVE演唱会 三明站」
    这种地方主办、由本地商会/传媒公司承办的拼盘，大河票务压根没有条目，
    只能靠官方公众号、地方新闻等公开信息核实后手工登记。

数据纪律（很重要，答辩时会被问）：
    - 每条必须有 source_url，指向可公开核验的原始出处；
    - 只登记「已官宣、有明确时间与场馆」的场次，不写推测信息；
    - source 统一标记 real_cn，享受最高保护级：外部数据源（含大模型检索结果）
      不得覆盖，避免真实明细被冲掉。

如何追加：
    在 VERIFIED_SEEDS 里按同样结构追加一条即可，重启后自动入库。
"""
from datetime import datetime

# 字段说明：
#   start_time  —— 开演时间（本地时间）
#   price_tiers —— [(档位名, 区域, 价格)]，用于详情页票价表
#   sale_status_setting —— "presale"（未开售）/ "onsale"（在售）
#     注意：真正的三态由 Concert.sale_status 按当前时间实时计算，
#     sale_start_time 为空时即为「在售」，这里仅用于表达「是否已开票」。
VERIFIED_SEEDS: list[dict] = [
    {
        "title": "2026张韶涵「玩家」巡回演唱会-福州站",
        "artist": "张韶涵",
        "city": "福州",
        "province": "福建",
        "venue": "福州海峡奥体中心体育场",
        "category": "演唱会",
        "start_time": datetime(2026, 12, 12, 19, 0),
        # 官方票档：380 / 400 / 480 / 500 / 580 / 680 / 880 / 1080 / 1580
        "prices": [380, 400, 480, 500, 580, 680, 880, 1080, 1580],
        "source_url": "https://www.dahepiao.com/yanchupiaowu1/ych/20260918549856.html",
        "platform": "大河票务",
        "note": "「玩家」巡演福州站，12 月 12 日 19:00，预售中",
    },
    {
        "title": "音综王牌·超级LIVE演唱会 三明站 第二季",
        "artist": "林志颖 / 阿杜 / 海来阿木 / 吉克隽逸",
        "city": "三明",
        "province": "福建",
        "venue": "三明市体育中心体育场",
        "category": "演唱会",
        "start_time": datetime(2026, 12, 12, 19, 0),
        # 官方票档：看台 299/399/499，内场 599/699/799
        "prices": [299, 399, 499, 599, 699, 799],
        "source_url": "https://www.huanghepiao.com/event/42575",
        "platform": "大麦 / 猫眼",
        "note": "四位音综王牌合体，12 月 12 日 19:00，售票中",
    },
]


def seed_dicts() -> list[dict]:
    """把种子展开为 Concert 字典（供 sync.upsert_concert 幂等写入）。

    source_id 用「城市 + 标题 + 日期」的稳定哈希，保证同一场演出不会被重复插入；
    source 固定为 real_cn，使其在 upsert 时享有最高保护级。
    """
    import hashlib
    import json

    out = []
    for s in VERIFIED_SEEDS:
        start: datetime = s["start_time"]
        title = s["title"]
        city = s["city"]
        prices: list[int] = s["prices"]
        sid = "seed_" + hashlib.md5(
            f"{city}|{title}|{start:%Y-%m-%d %H%M}".encode()
        ).hexdigest()[:16]

        mid = prices[len(prices) // 2] if prices else 0
        tiers = [
            {"zone": f"票档{i + 1}（{p}元）",
             "area": "看台" if p <= mid else "内场",
             "price": p, "note": ""}
            for i, p in enumerate(prices)
        ]
        wd = "周" + "一二三四五六日"[start.weekday()]
        sessions = [{"date": start.strftime("%Y-%m-%d"), "weekday": wd,
                     "time": start.strftime("%H:%M"), "note": ""}]

        out.append({
            "title": title,
            "artist": s["artist"],
            "province": s.get("province", ""),
            "city": city,
            "venue": s["venue"],
            "category": s.get("category", "演唱会"),
            "price_tier": "低" if min(prices) < 300 else ("中" if min(prices) < 800 else "高"),
            "start_time": start,
            "description": f"{title}，{start:%Y年%m月%d日 %H:%M} 于{city}{s['venue']}演出。{s.get('note', '')}",
            "poster_url": "",
            "platform": s.get("platform", ""),
            "ticket_url": s["source_url"],
            "duration": "",
            "language": "中文",
            "status": "active",
            "source": "real_cn",
            "source_id": sid,
            "sessions": json.dumps(sessions, ensure_ascii=False),
            "price_tiers": json.dumps(tiers, ensure_ascii=False),
            "source_url": s["source_url"],
            "verified": 1,
            "sale_platform": s.get("platform", ""),
            "sale_start_time": None,
        })
    return out
