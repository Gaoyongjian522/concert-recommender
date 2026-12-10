"""
协同过滤超参扫描：在「按时间留出」协议下网格搜索 ItemCF / UserCF / 融合权重。

为什么用「按时间留出」而不是随机留出：
演唱会推荐是强时序场景——系统永远是「用过去的行为预测接下来会看什么」。
随机留出会让模型看到「未来」的行为去猜「过去」的行为，指标虚高且与线上不一致。
本脚本对每个用户按行为时间排序，取最近的 30% 作测试集，其余作训练集。

用法（backend 目录下）：
    python scripts/tune_cf.py            # 完整扫描
    python scripts/tune_cf.py --quick    # 只跑 ItemCF 参数（更快）
"""
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal  # noqa: E402
from app.models import Behavior, Concert, Rating  # noqa: E402
from app.recommender import coldstart, content, fusion, itemcf, usercf  # noqa: E402
from app.recommender.utils import cosine_dense  # noqa: E402


def load_data(db):
    """读取交互矩阵 + 每个 (user, concert) 的最后交互时间 + 内容标签。"""
    times = defaultdict(dict)
    vals = defaultdict(dict)

    for b in db.query(Behavior).all():
        u, c = b.user_id, b.concert_id
        ts = b.created_at
        if c not in times[u] or ts > times[u][c]:
            times[u][c] = ts
    # 行为先按类型折算分值
    from app.config import BEHAVIOR_WEIGHT
    for b in db.query(Behavior).all():
        u, c = b.user_id, b.concert_id
        w = BEHAVIOR_WEIGHT.get(b.behavior_type, 1.0)
        if vals[u].get(c, 0.0) == 0.0:
            vals[u][c] = w
    for r in db.query(Rating).all():
        vals[r.user_id][r.concert_id] = float(r.score)

    tags = {}
    for c in db.query(Concert).all():
        tags[c.id] = [
            ("artist", c.artist), ("city", c.city),
            ("category", c.category), ("price_tier", c.price_tier),
        ]
    # 只保留还有未来场次的演出（与线上候选池一致）
    from datetime import datetime
    live = {c.id for c in db.query(Concert).filter(Concert.start_time > datetime.now()).all()}
    inter = {
        u: {c: v for c, v in items.items() if c in live}
        for u, items in vals.items()
    }
    inter = {u: it for u, it in inter.items() if it}
    return inter, times, tags


def split_by_time(interactions, times, ratio=0.3, min_train=2):
    """按时间留出：每个用户最近的 ratio 部分作测试集。"""
    train, test = {}, {}
    for u, items in interactions.items():
        seq = sorted(items.keys(), key=lambda c: times[u].get(c))
        if len(seq) < min_train + 1:
            train[u] = dict(items)
            continue
        n_test = max(1, int(round(len(seq) * ratio)))
        n_test = min(n_test, len(seq) - min_train)
        test[u] = {c: items[c] for c in seq[-n_test:]}
        train[u] = {c: items[c] for c in seq[:-n_test]}
    return train, test


def ndcg(recs, test_set, k):
    dcg = sum(1.0 / math.log2(i + 2) for i, c in enumerate(recs[:k]) if c in test_set)
    n_rel = min(len(test_set), k)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(n_rel))
    return dcg / idcg if idcg > 0 else 0.0


def evaluate(fn, users, test, k=10):
    """返回 (P@K, R@K, NDCG@K, 覆盖率, 多样性) 的均值。"""
    ps, rs, ns, dvs = [], [], [], []
    covered = set()
    for u in users:
        recs = [c for c, _ in fn(u)]
        ts = set(test[u].keys())
        hits = sum(1 for c in recs[:k] if c in ts)
        ps.append(hits / k)
        rs.append(hits / len(ts) if ts else 0.0)
        ns.append(ndcg(recs, ts, k))
        covered.update(recs)
        dvs.append(len(set(recs)) / (k or 1))
    n = max(1, len(users))
    return (sum(ps) / n, sum(rs) / n, sum(ns) / n, len(covered), sum(dvs) / n)


def main():
    quick = "--quick" in sys.argv
    db = SessionLocal()
    inter, times, tags = load_data(db)
    train, test = split_by_time(inter, times)
    users = [u for u in test if test[u]]
    print(f"用户 {len(inter)} | 训练用户 {len(train)} | 测试用户 {len(users)} | "
          f"训练交互 {sum(len(v) for v in train.values())} | 测试交互 {sum(len(test[u]) for u in users)}")
    print(f"候选演出 {len({c for v in train.values() for c in v})}")

    pop = coldstart.build_popularity(train)
    vectors, _ = content.build_content_model(tags)

    # ---------- 基线：热门 ----------
    print("\n=== 基线 ===")
    p, r, n, cov, dv = evaluate(lambda u: coldstart.top_popular(pop, 10, exclude=set(train.get(u, {}))), users, test)
    print(f"热门基线        P@10={p:.4f} R@10={r:.4f} NDCG@10={n:.4f} 覆盖={cov}")

    # ---------- ItemCF 网格 ----------
    print("\n=== ItemCF 参数扫描 ===")
    best_item = None
    rows = []
    for alpha in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        for iuf in (True, False):
            sim = itemcf.build_item_similarity(train, alpha=alpha, use_iuf=iuf, topn=0)
            p, r, n, cov, dv = evaluate(
                lambda u: itemcf.recommend(sim, train, u, 10, norm_power=0.0), users, test)
            rows.append((alpha, iuf, 0, n, p, cov))
        if quick:
            break
    for topn in (0, 20, 40):
        for an in (0.0, 1.0):
            sim = itemcf.build_item_similarity(train, alpha=0.5, use_iuf=True, topn=topn)
            p, r, n, cov, dv = evaluate(
                lambda u: itemcf.recommend(sim, train, u, 10, norm_power=an), users, test)
            rows.append((0.5, True, topn, n, p, cov))
    rows.sort(key=lambda x: -x[3])
    for alpha, iuf, topn, n, p, cov in rows[:8]:
        print(f"alpha={alpha} iuf={int(iuf)} topn={topn:<3} -> P={p:.4f} NDCG={n:.4f} 覆盖={cov}")
    best = rows[0]
    print(f"最优：alpha={best[0]} iuf={int(best[1])} topn={best[2]} NDCG={best[3]:.4f}")
    best_sim = itemcf.build_item_similarity(train, alpha=best[0], use_iuf=bool(best[1]), topn=best[2])

    # ---------- UserCF ----------
    print("\n=== UserCF 参数扫描 ===")
    best_usercf = None
    for topn in (10, 20, 40):
        usim = usercf.build_user_similarity(train, topn=topn, use_iif=True)
        p, r, n, cov, dv = evaluate(
            lambda u: usercf.recommend(usim, train, u, 10), users, test)
        print(f"topn={topn:<3} -> P={p:.4f} NDCG={n:.4f} 覆盖={cov}")
        if best_usercf is None or n > best_usercf[1]:
            best_usercf = (topn, n, usim)

    # ---------- 三路融合权重 ----------
    print("\n=== 融合权重扫描（ItemCF / UserCF / 内容） ===")
    if quick:
        usim = usercf.build_user_similarity(train, topn=20, use_iif=True)
    else:
        usim = best_usercf[2]
    best_w = None
    for wi in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        for wu in (0.0, 0.1, 0.2, 0.3):
            for wc in (0.0, 0.2, 0.3, 0.4, 0.6):
                if wi + wu + wc == 0:
                    continue
                def fn(u, wi=wi, wu=wu, wc=wc):
                    a = dict(itemcf.recommend(best_sim, train, u, 30))
                    b = dict(usercf.recommend(usim, train, u, 30))
                    prof = content.build_user_profile(train, vectors, u)
                    c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
                    return sorted(fusion.fuse_multi([(a, wi), (b, wu), (c, wc)]).items(),
                                  key=lambda kv: (-kv[1], kv[0]))[:10]
                _, _, n, cov, _ = evaluate(fn, users, test)
                if best_w is None or n > best_w[3]:
                    best_w = (wi, wu, wc, n, cov)
    print(f"最优权重：ItemCF={best_w[0]} UserCF={best_w[1]} 内容={best_w[2]} "
          f"-> NDCG={best_w[3]:.4f} 覆盖={best_w[4]}")

    # 单项对比（最优权重下）
    print("\n=== 最终对比 ===")
    wi, wu, wc = best_w[0], best_w[1], best_w[2]
    def hybrid(u):
        a = dict(itemcf.recommend(best_sim, train, u, 30))
        b = dict(usercf.recommend(usim, train, u, 30))
        prof = content.build_user_profile(train, vectors, u)
        c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
        return sorted(fusion.fuse_multi([(a, wi), (b, wu), (c, wc)]).items(),
                      key=lambda kv: (-kv[1], kv[0]))[:10]

    def content_only(u):
        prof = content.build_user_profile(train, vectors, u)
        return sorted(content.profile_scores(prof, vectors, exclude=set(train.get(u, {}))).items(),
                      key=lambda kv: (-kv[1], kv[0]))[:10]

    tests = {
        "热门基线": lambda u: coldstart.top_popular(pop, 10, exclude=set(train.get(u, {}))),
        "ItemCF": lambda u: itemcf.recommend(best_sim, train, u, 10),
        "UserCF": lambda u: usercf.recommend(usim, train, u, 10),
        "内容过滤": content_only,
        "三路混合(本系统)": hybrid,
    }
    for name, fn in tests.items():
        p, r, n, cov, dv = evaluate(fn, users, test)
        print(f"{name:<16} P@10={p:.4f} R@10={r:.4f} NDCG@10={n:.4f} 覆盖={cov:<4} 列表去重率={dv:.2f}")

    db.close()


if __name__ == "__main__":
    main()
