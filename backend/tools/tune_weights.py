# -*- coding: utf-8 -*-
"""融合权重敏感性扫描（细粒度）。

## 为什么要重扫
config.py 里 W_ITEMCF=0.8 / W_USERCF=0.1 / W_CONTENT=0.6 来自早期的网格搜索，
但此后数据库经历了多轮清洗（去重 787→668、清理非演出、修复链接），
交互矩阵已经变了，旧权重不再最优：实测「三路混合」NDCG@10 只有 8.67%，
反而低于纯 ItemCF 的 9.93%——内容过滤的 0.6 权重把准确率稀释了。

## 扫描口径
固定同一次「按时间留出」划分（30% 测试），只改变协同过滤整体占比 share：
    w_itemcf = share * ratio
    w_usercf = share * (1 - ratio)     ratio = W_ITEMCF / (W_ITEMCF + W_USERCF)
    w_content = 1 - share
share=0 是纯内容过滤，share=1 是纯协同过滤。只 fit 一次模型，逐点仅重排。

除 NDCG / Precision，同时记录**覆盖率**：去掉内容过滤会让零交互的新演出
永远推不出去（当前 730 场里有 532 场没有交互），所以最优权重是
「NDCG 损失可接受 + 覆盖率不明显下降」的折中点，而不是单纯追最高 NDCG。

用法：
    python tools/tune_weights.py            # 默认 100 用户、步长 0.05
    python tools/tune_weights.py --users 80 --step 0.1
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import W_ITEMCF, W_USERCF  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.evaluation.compare import _precision_recall_ndcg, split_by_time  # noqa: E402
from app.recommender.engine import (  # noqa: E402
    RecommendationEngine,
    build_interactions_from_db,
    build_tags_and_meta_from_db,
)


def arg(name: str, default):
    if name in sys.argv:
        return type(default)(sys.argv[sys.argv.index(name) + 1])
    return default


def main() -> None:
    max_users = arg("--users", 100)
    step = arg("--step", 0.05)
    k = 10

    db = SessionLocal()
    interactions, times = build_interactions_from_db(db)
    tags, _ = build_tags_and_meta_from_db(db)
    train, test = split_by_time(interactions, times, 0.3)

    eng = RecommendationEngine().fit(train, tags, {}, {})
    users = [u for u in test if test[u]][:max_users]
    if not users:
        print("测试集为空，无法扫描")
        return

    # 协同过滤内部的 ItemCF : UserCF 比例保持不变，只调 CF 与内容的占比
    ratio = W_ITEMCF / (W_ITEMCF + W_USERCF)
    total_items = max(1, len(eng.vectors))   # 可推荐物品总数，用于算覆盖率

    print(f"扫描用户 {len(users)} / 训练集物品 {total_items} / K={k} / "
          f"ItemCF:UserCF={ratio:.2f}:{1 - ratio:.2f}\n")
    print(f"{'CF占比':>7} {'w_item':>7} {'w_user':>7} {'w_content':>10} "
          f"{'P@10':>7} {'R@10':>7} {'NDCG@10':>8} {'覆盖率':>7}")
    print("-" * 76)

    rows = []
    share = 0.0
    while share <= 1.0001:
        wi = round(share * ratio, 3)
        wu = round(share * (1 - ratio), 3)
        wc = round(1.0 - share, 3)

        ps, rs, ns, seen = [], [], [], set()
        for u in users:
            recs = [cid for cid, _ in eng.recommend(
                u, scene="home", k=k, w_itemcf=wi, w_usercf=wu, w_content=wc,
            )]
            p, r, n = _precision_recall_ndcg(recs, set(test[u].keys()), k)
            ps.append(p); rs.append(r); ns.append(n)
            seen.update(recs)

        row = {
            "share": round(share, 2), "wi": wi, "wu": wu, "wc": wc,
            "p": sum(ps) / len(ps), "r": sum(rs) / len(rs),
            "ndcg": sum(ns) / len(ns), "cov": len(seen) / total_items,
        }
        rows.append(row)
        print(f"{row['share']:7.2f} {wi:7.3f} {wu:7.3f} {wc:10.3f} "
              f"{row['p'] * 100:6.2f}% {row['r'] * 100:6.2f}% "
              f"{row['ndcg'] * 100:7.2f}% {row['cov'] * 100:6.1f}%")
        share = round(share + step, 4)

    # 选点原则：NDCG 达到峰值 97% 以上的前提下，取覆盖率最高的那档
    best = max(rows, key=lambda x: x["ndcg"])
    ok = [x for x in rows if x["ndcg"] >= best["ndcg"] * 0.97]
    pick = max(ok, key=lambda x: x["cov"])

    print(f"\nNDCG 峰值：{best['ndcg'] * 100:.2f}%（CF 占比 {best['share']:.2f}）")
    print(f"推荐取值：CF 占比 {pick['share']:.2f} → "
          f"W_ITEMCF={pick['wi']} / W_USERCF={pick['wu']} / W_CONTENT={pick['wc']}")
    print(f"           NDCG {pick['ndcg'] * 100:.2f}% / 覆盖率 {pick['cov'] * 100:.1f}%")
    print("           （取 NDCG≥峰值97% 且覆盖率最高的点，兼顾新演出曝光）")


if __name__ == "__main__":
    main()
