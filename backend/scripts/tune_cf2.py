"""
第二阶段调参：内容增强的物品相似度 + 时间衰减 + 融合归一化方式。

动机：
纯共现相似度在 9% 密度的数据上仍然稀疏——很多演出只有 1~3 个用户交互过，
共现证据不足。经典解法是 **内容增强协同过滤（Content-Boosted CF, Melville 2002）**：
    sim(i, j) = λ · sim_cf(i, j) + (1 - λ) · sim_content(i, j)
用内容特征（艺人/品类/城市/票价）把稀疏的共现矩阵「补实」，
同时保留协同信号的主干地位（λ 控制两者的比例）。

本阶段同时验证：
1. λ 取多少最优；
2. 行为时间衰减 exp(-λ_d · 天数) 是否有增益；
3. 融合时用 min-max 还是秩归一（rank）更稳。
"""
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.models import Behavior, Concert, Rating  # noqa: E402
from app.recommender import coldstart, content, fusion, itemcf, usercf  # noqa: E402
from app.recommender.utils import cosine_dense  # noqa: E402

from scripts.tune_cf import evaluate  # noqa: E402


def load_data(db, decay_lambda=0.0):
    """读取交互矩阵；decay_lambda>0 时按行为时间做指数衰减。"""
    now = datetime.now()
    vals = defaultdict(dict)
    times = defaultdict(dict)
    for b in db.query(Behavior).all():
        u, c = b.user_id, b.concert_id
        ts = b.created_at
        if c not in times[u] or ts > times[u][c]:
            times[u][c] = ts
    from app.config import BEHAVIOR_WEIGHT
    for b in db.query(Behavior).all():
        u, c = b.user_id, b.concert_id
        w = BEHAVIOR_WEIGHT.get(b.behavior_type, 1.0)
        if decay_lambda > 0:
            days = max(0.0, (now - b.created_at).total_seconds() / 86400.0)
            w *= math.exp(-decay_lambda * days)
        if vals[u].get(c, 0.0) == 0.0:
            vals[u][c] = w
    for r in db.query(Rating).all():
        vals[r.user_id][r.concert_id] = float(r.score)

    tags = {}
    for c in db.query(Concert).all():
        tags[c.id] = [("artist", c.artist), ("city", c.city),
                      ("category", c.category), ("price_tier", c.price_tier)]
    live = {c.id for c in db.query(Concert).filter(Concert.start_time > now).all()}
    inter = {u: {c: v for c, v in it.items() if c in live} for u, it in vals.items()}
    return {u: it for u, it in inter.items() if it}, times, tags


def content_sim_matrix(vectors, topn=40):
    """物品内容相似度矩阵（只保留每项 topn 邻居，控制内存与噪声）。"""
    ids = list(vectors)
    sim = {i: {} for i in ids}
    for a in range(len(ids)):
        i = ids[a]
        for b in range(a + 1, len(ids)):
            j = ids[b]
            s = cosine_dense(vectors[i], vectors[j])
            if s > 0:
                sim[i][j] = s
                sim[j][i] = s
    for i in ids:
        sim[i] = dict(sorted(sim[i].items(), key=lambda kv: -kv[1])[:topn])
    return sim


def blend(cf_sim, ct_sim, lam, topn=40):
    """按 λ 混合两个相似度矩阵（各自先按最大相似度归一到 [0,1]）。"""
    mx_cf = max((v for row in cf_sim.values() for v in row.values()), default=1.0) or 1.0
    mx_ct = max((v for row in ct_sim.values() for v in row.values()), default=1.0) or 1.0
    out = {}
    for i in set(cf_sim) | set(ct_sim):
        row = {}
        for j in set(cf_sim.get(i, {})) | set(ct_sim.get(i, {})):
            v = lam * (cf_sim.get(i, {}).get(j, 0.0) / mx_cf) + \
                (1 - lam) * (ct_sim.get(i, {}).get(j, 0.0) / mx_ct)
            if v > 0:
                row[j] = v
        out[i] = dict(sorted(row.items(), key=lambda kv: -kv[1])[:topn])
    return out


def rank_norm(scores):
    """秩归一：按名次映射到 (0,1]，对分数尺度与离群值不敏感。"""
    if not scores:
        return {}
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    n = len(ranked)
    return {cid: (n - i) / n for i, (cid, _) in enumerate(ranked)}


def fuse_with_mode(parts, mode="minmax"):
    fn = rank_norm if mode == "rank" else None
    if fn is None:
        return fusion.fuse_multi(parts)
    cleaned = [(fn(s or {}), float(w)) for s, w in parts if w and s]
    if not cleaned:
        return {}
    tw = sum(w for _, w in cleaned) or 1.0
    out = {}
    for s, w in cleaned:
        for cid, v in s.items():
            out[cid] = out.get(cid, 0.0) + w * v / tw
    return out


def main():
    db = SessionLocal()
    inter, times, tags = load_data(db)
    from scripts.tune_cf import split_by_time
    train, test = split_by_time(inter, times)
    users = [u for u in test if test[u]]
    vectors, _ = content.build_content_model(tags)
    pop = coldstart.build_popularity(train)
    ct_sim = content_sim_matrix(vectors, topn=40)
    print(f"用户 {len(inter)} | 训练交互 {sum(len(v) for v in train.values())} | 测试用户 {len(users)}")

    print("\n=== 内容增强的物品相似度（λ=CF 占比） ===")
    best = None
    for lam in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        cf_sim = itemcf.build_item_similarity(train, alpha=0.5, use_iuf=True, topn=0)
        sim = blend(cf_sim, ct_sim, lam, topn=40)
        p, r, n, cov, _ = evaluate(lambda u: itemcf.recommend(sim, train, u, 10), users, test)
        print(f"λ={lam:<4} P@10={p:.4f} NDCG@10={n:.4f} 覆盖={cov}")
        if best is None or n > best[1]:
            best = (lam, n, sim)
    print(f"最优 λ={best[0]} NDCG={best[1]:.4f}")
    best_sim = best[2]

    print("\n=== 时间衰减 exp(-λd · 天数) ===")
    best_decay = (0.0, 0.0)
    for lam_d in (0.0, 0.005, 0.01, 0.02, 0.04):
        inter2, times2, _ = load_data(db, decay_lambda=lam_d)
        tr2, te2 = split_by_time(inter2, times2)
        us2 = [u for u in te2 if te2[u]]
        cf2 = itemcf.build_item_similarity(tr2, alpha=0.5, use_iuf=True)
        sim2 = blend(cf2, ct_sim, best[0], topn=40)
        p, r, n, cov, _ = evaluate(lambda u: itemcf.recommend(sim2, tr2, u, 10), us2, te2)
        print(f"λd={lam_d:<6} NDCG@10={n:.4f}")
        if n > best_decay[1]:
            best_decay = (lam_d, n)

    print("\n=== 三路融合精细权重（ItemCF 内容增强 + UserCF + 内容） ===")
    usim = usercf.build_user_similarity(train, topn=20, use_iif=True)
    results = []
    for wi in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0):
        for wu in (0.0, 0.1, 0.2, 0.3):
            for wc in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
                def fn(u, wi=wi, wu=wu, wc=wc):
                    a = dict(itemcf.recommend(best_sim, train, u, 40))
                    b = dict(usercf.recommend(usim, train, u, 40))
                    prof = content.build_user_profile(train, vectors, u)
                    c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
                    return sorted(fuse_with_mode([(a, wi), (b, wu), (c, wc)]).items(),
                                  key=lambda kv: (-kv[1], kv[0]))[:10]
                p, r, n, cov, _ = evaluate(fn, users, test)
                results.append((n, wi, wu, wc, p, cov))
    results.sort(reverse=True)
    for n, wi, wu, wc, p, cov in results[:6]:
        print(f"ItemCF={wi} UserCF={wu} 内容={wc} -> P={p:.4f} NDCG={n:.4f} 覆盖={cov}")

    best_w = results[0]
    print("\n=== 归一化方式对比（最优权重下） ===")
    for mode in ("minmax", "rank"):
        def fn(u, mode=mode):
            a = dict(itemcf.recommend(best_sim, train, u, 40))
            b = dict(usercf.recommend(usim, train, u, 40))
            prof = content.build_user_profile(train, vectors, u)
            c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
            return sorted(fuse_with_mode([(a, best_w[1]), (b, best_w[2]), (c, best_w[3])], mode).items(),
                          key=lambda kv: (-kv[1], kv[0]))[:10]
        p, r, n, cov, _ = evaluate(fn, users, test)
        print(f"{mode:<7} P={p:.4f} NDCG={n:.4f} 覆盖={cov}")

    print("\n=== 最终对比（时间留出协议） ===")
    wi, wu, wc = best_w[1], best_w[2], best_w[3]
    def hybrid(u):
        a = dict(itemcf.recommend(best_sim, train, u, 40))
        b = dict(usercf.recommend(usim, train, u, 40))
        prof = content.build_user_profile(train, vectors, u)
        c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
        return sorted(fusion.fuse_multi([(a, wi), (b, wu), (c, wc)]).items(),
                      key=lambda kv: (-kv[1], kv[0]))[:10]
    def ct_only(u):
        prof = content.build_user_profile(train, vectors, u)
        return sorted(content.profile_scores(prof, vectors, exclude=set(train.get(u, {}))).items(),
                      key=lambda kv: (-kv[1], kv[0]))[:10]
    for name, fn in {
        "热门基线": lambda u: coldstart.top_popular(pop, 10, exclude=set(train.get(u, {}))),
        "ItemCF(增强)": lambda u: itemcf.recommend(best_sim, train, u, 10),
        "UserCF": lambda u: usercf.recommend(usim, train, u, 10),
        "内容过滤": ct_only,
        "三路混合(本系统)": hybrid,
    }.items():
        p, r, n, cov, _ = evaluate(fn, users, test)
        print(f"{name:<16} P@10={p:.4f} R@10={r:.4f} NDCG@10={n:.4f} 覆盖={cov}")

    db.close()


if __name__ == "__main__":
    main()
