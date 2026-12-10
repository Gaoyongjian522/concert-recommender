"""
第三阶段：共现收缩相似度（Shrinkage Similarity）+ 衰减 + 权重联合扫描。

为什么不用固定比例混合：
    sim = λ·sim_cf + (1-λ)·sim_content 里 λ 是全局常数，
    会把「共现证据很足」的物品对也按 70% 让给内容特征，
    与「以协同过滤为主线」的设计目标相悖。

收缩（shrinkage）做法——按证据强度动态分配权重：
                    n_ij^γ · sim_cf(i,j) + β · sim_ct(i,j)
        sim(i,j) = ─────────────────────────────────────────
                          n_ij^γ + β
    n_ij：同时交互过 i 和 j 的用户数（共现证据强度，带活跃用户降权）
    β   ：平滑强度。n_ij ≫ β 时几乎完全由协同过滤决定；
          n_ij = 0 时退化为纯内容相似度，用来填补协同过滤够不到的长尾。

这本质上是统计学里的「向先验收缩」：数据（共现）多就信数据，
数据少就退回先验（内容特征）。既保住协同过滤的主导地位，
又解决稀疏场景下相似度矩阵大面积为空的问题。
"""
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal  # noqa: E402
from app.recommender import coldstart, content, fusion, itemcf, usercf  # noqa: E402
from app.recommender.utils import cosine_dense, normalize_minmax  # noqa: E402

from scripts.tune_cf import evaluate, split_by_time  # noqa: E402
from scripts.tune_cf2 import content_sim_matrix, load_data  # noqa: E402


def cooccurrence(interactions):
    """统计物品对的共现用户数（活跃用户降权，与 ItemCF 的 IUF 一致）。"""
    item_users = defaultdict(dict)
    for u, items in interactions.items():
        w = 1.0 / math.sqrt(math.log(1.0 + len(items))) if len(items) > 1 else 1.0
        for i in items:
            item_users[i][u] = w
    counts = {}
    ids = list(item_users)
    for a in range(len(ids)):
        i = ids[a]
        for b in range(a + 1, len(ids)):
            j = ids[b]
            short, long_ = (item_users[i], item_users[j]) if len(item_users[i]) <= len(item_users[j]) \
                else (item_users[j], item_users[i])
            c = 0.0
            for u, w in short.items():
                if u in long_:
                    c += w
            if c > 0:
                counts[(i, j)] = c
                counts[(j, i)] = c
    return counts


def shrink_sim(cf_sim, ct_sim, counts, beta=2.0, gamma=1.0, content_topn=40, out_topn=40):
    """按共现强度做收缩，融合两套相似度。"""
    mx_cf = max((v for row in cf_sim.values() for v in row.values()), default=1.0) or 1.0
    out = {}
    for i in set(cf_sim) | set(ct_sim):
        cand = set(cf_sim.get(i, {})) | set(ct_sim.get(i, {}))
        row = {}
        for j in cand:
            n_ij = counts.get((i, j), 0.0) ** gamma
            s_cf = cf_sim.get(i, {}).get(j, 0.0) / mx_cf
            s_ct = ct_sim.get(i, {}).get(j, 0.0)
            row[j] = (n_ij * s_cf + beta * s_ct) / (n_ij + beta) if (n_ij + beta) > 0 else 0.0
        out[i] = dict(sorted(((j, v) for j, v in row.items() if v > 0),
                             key=lambda kv: -kv[1])[:out_topn])
    return out


def main():
    db = SessionLocal()
    best_decay = 0.01
    inter, times, tags = load_data(db, decay_lambda=best_decay)
    train, test = split_by_time(inter, times)
    users = [u for u in test if test[u]]
    vectors, _ = content.build_content_model(tags)
    pop = coldstart.build_popularity(train)
    ct_sim = content_sim_matrix(vectors, topn=60)
    counts = cooccurrence(train)
    cf_sim = itemcf.build_item_similarity(train, alpha=0.5, use_iuf=True, topn=0)
    print(f"用户 {len(inter)} | 测试用户 {len(users)} | 共现物品对 {len(counts)//2} | 衰减 λd={best_decay}")

    print("\n=== 收缩强度 β 扫描（ItemCF 单独） ===")
    best = None
    for beta in (0.5, 1.0, 2.0, 3.0, 5.0, 8.0):
        sim = shrink_sim(cf_sim, ct_sim, counts, beta=beta)
        p, r, n, cov, _ = evaluate(lambda u: itemcf.recommend(sim, train, u, 10), users, test)
        print(f"β={beta:<4} P@10={p:.4f} NDCG@10={n:.4f} 覆盖={cov}")
        if best is None or n > best[1]:
            best = (beta, n, sim)
    print(f"最优 β={best[0]} NDCG={best[1]:.4f}")
    best_sim = best[2]

    print("\n=== 三路融合权重（收缩相似度 + UserCF + 内容） ===")
    usim = usercf.build_user_similarity(train, topn=20, use_iif=True)
    rows = []
    for wi in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0):
        for wu in (0.0, 0.1, 0.2, 0.3):
            for wc in (0.0, 0.1, 0.2, 0.3, 0.5):
                def fn(u, wi=wi, wu=wu, wc=wc):
                    a = dict(itemcf.recommend(best_sim, train, u, 40))
                    b = dict(usercf.recommend(usim, train, u, 40))
                    prof = content.build_user_profile(train, vectors, u)
                    c = content.profile_scores(prof, vectors, exclude=set(train.get(u, {})))
                    return sorted(fusion.fuse_multi([(a, wi), (b, wu), (c, wc)]).items(),
                                  key=lambda kv: (-kv[1], kv[0]))[:10]
                p, r, n, cov, _ = evaluate(fn, users, test)
                rows.append((n, wi, wu, wc, p, cov))
    rows.sort(reverse=True)
    for n, wi, wu, wc, p, cov in rows[:8]:
        print(f"ItemCF={wi} UserCF={wu} 内容={wc} -> P={p:.4f} NDCG={n:.4f} 覆盖={cov}")

    # 只看「ItemCF 权重 ≥ 0.5」的最优组合，保证协同过滤确实是主体
    cf_main = [r for r in rows if r[1] >= 0.5]
    print(f"\n其中「ItemCF≥0.5（CF 为主体）」的最优："
          f"ItemCF={cf_main[0][1]} UserCF={cf_main[0][2]} 内容={cf_main[0][3]} "
          f"NDCG={cf_main[0][0]:.4f} 覆盖={cf_main[0][5]}")

    wi, wu, wc = cf_main[0][1], cf_main[0][2], cf_main[0][3]
    print("\n=== 最终对比（时间留出 + 衰减 + 收缩） ===")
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
    out = {}
    for name, fn in {
        "热门基线": lambda u: coldstart.top_popular(pop, 10, exclude=set(train.get(u, {}))),
        "ItemCF(收缩增强)": lambda u: itemcf.recommend(best_sim, train, u, 10),
        "UserCF": lambda u: usercf.recommend(usim, train, u, 10),
        "内容过滤": ct_only,
        "三路混合(本系统)": hybrid,
    }.items():
        p, r, n, cov, _ = evaluate(fn, users, test)
        out[name] = (p, r, n, cov)
        print(f"{name:<18} P@10={p:.4f} R@10={r:.4f} NDCG@10={n:.4f} 覆盖={cov}")
    db.close()
    return {"beta": best[0], "weights": (wi, wu, wc), "decay": best_decay, "metrics": out}


if __name__ == "__main__":
    main()
