"""
多算法横向对比 + K 值曲线评估（纯 Python 手写）。

用途：回答「协同过滤到底比基线好在哪」「每一处改进贡献多少」——
这是毕设算法章节的核心论据。

协议（与线上完全一致）：
1. **按时间留出**：每位用户把最近 30% 的交互作测试集，其余作训练集。
   演唱会推荐是强时序场景，必须用过去预测未来；随机留出会让模型看到未来数据，
   指标虚高且与线上行为不一致。同时保留随机留出开关用于对照。
2. 所有算法共用同一份划分，保证对比公平。
3. 指标：Precision@K / Recall@K / NDCG@K + 覆盖率 / 多样性 / 新颖性。

参与对比的 8 种策略（含消融与隐语义对照）：
- 热门基线 Popular：不看个性化，按人气排（对照组）
- ItemCF-经典：朴素余弦共现，不做任何改进（消融基线）
- ItemCF-改进：本系统的实现（活跃用户降权 IUF + 热门惩罚 + 邻居截断）
- UserCF：口味相近的人喜欢什么
- 内容过滤 Content：标签/艺人/城市匹配
- 隐式 ALS / BPR-MF：隐语义模型对照（只离线对比，不接线上）
- 三路混合 Hybrid（本系统）：ItemCF + UserCF + 内容 加权融合
"""
import math

from ..config import W_CONTENT, W_ITEMCF, W_USERCF
from ..recommender import coldstart, content, itemcf, usercf
from ..recommender.engine import RecommendationEngine
from ..recommender.utils import cosine_dense

from .metrics import _predict_rating, _split_train_test, split_by_time


def _precision_recall_ndcg(recs, test_set, k):
    """Top-K 三项排序指标（二值相关）。"""
    hits = sum(1 for cid in recs[:k] if cid in test_set)
    precision = hits / k
    recall = hits / len(test_set) if test_set else 0.0
    dcg = sum(1.0 / math.log2(i + 2) for i, cid in enumerate(recs[:k]) if cid in test_set)
    n_rel = min(len(test_set), k)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(n_rel))
    return precision, recall, (dcg / idcg if idcg > 0 else 0.0)


def _diversity_of(engine, recs):
    """列表内平均内容相异度 = 1 - 平均两两余弦相似度。"""
    vecs = [engine.vectors.get(c) for c in recs if engine.vectors.get(c)]
    sims = []
    for a in range(len(vecs)):
        for b in range(a + 1, len(vecs)):
            sims.append(cosine_dense(vecs[a], vecs[b]))
    return 1.0 - (sum(sims) / len(sims)) if sims else 0.0


def _novelty_of(engine, recs, total_users):
    """新颖性：推荐项的平均自信息 -log2((pop+1)/(users+1))，越大越「冷门新鲜」。"""
    if not recs:
        return 0.0
    s = 0.0
    for cid in recs:
        p = (engine.popularity.get(cid, 0.0) + 1) / (total_users + 1)
        s += -math.log2(p)
    return s / len(recs)


def compare_algorithms(
    interactions: dict,
    concert_tags: dict,
    k: int = 10,
    w_itemcf: float = None,
    w_usercf: float = None,
    w_content: float = None,
    test_ratio: float = 0.3,
    seed: int = 42,
    max_users: int | None = 120,
    times: dict = None,
    protocol: str = "time",
    include_mf: bool = True,
) -> dict:
    """
    在同一划分下对比 8 种策略，返回每种策略的指标与 K 值曲线。

    :param times: {user: {concert: 时间}}，protocol="time" 时必须提供
    :param protocol: "time" 按时间留出（默认，推荐） / "random" 随机留出
    :param max_users: 参与评估的用户上限（控制耗时）
    :param include_mf: 是否纳入 ALS / BPR-MF 隐语义对照（训练约 2~8 秒）
    """
    if protocol == "time" and times:
        train, test = split_by_time(interactions, times, test_ratio)
    else:
        train, test = _split_train_test(interactions, test_ratio, seed)

    eng = RecommendationEngine().fit(train, concert_tags, {}, {})
    # 消融用：经典 ItemCF（无 IUF、无邻居截断）
    classic_sim = itemcf.build_item_similarity(
        train, alpha=0.5, use_iuf=False, topn=0
    )

    users = [u for u in test if test[u]]
    if max_users:
        users = users[:max_users]
    total_users = max(1, len(train))

    wi = W_ITEMCF if w_itemcf is None else w_itemcf
    wu = W_USERCF if w_usercf is None else w_usercf
    wc = W_CONTENT if w_content is None else w_content

    strategies = {
        "热门基线": lambda u: coldstart.top_popular(
            eng.popularity, k, exclude=set(train.get(u, {}))
        ),
        "ItemCF-经典": lambda u: itemcf.recommend(
            classic_sim, train, u, k=k, exclude_known=True
        ),
        "ItemCF-改进": lambda u: itemcf.recommend(
            eng.item_sim, train, u, k=k, exclude_known=True
        ),
        "用户协同过滤": lambda u: usercf.recommend(
            eng.user_sim, train, u, k=k, exclude_known=True
        ),
        "内容过滤": lambda u: _content_recs(eng, train, u, k),
        "三路混合": lambda u: eng.recommend(
            u, scene="home", k=k, w_itemcf=wi, w_usercf=wu, w_content=wc
        ),
    }

    # 隐语义对照：在同一份 train 上各训练一次，多个用户共享模型，避免重复训练。
    # 它们只出现在对比表里，不参与线上融合，也不改变三路权重。
    if include_mf:
        from ..config import (MF_ALS_ALPHA, MF_ALS_FACTORS, MF_ALS_ITERS,
                              MF_ALS_REG, MF_BPR_EPOCHS, MF_BPR_FACTORS,
                              MF_BPR_LR, MF_BPR_REG, MF_SEED)
        from ..recommender.mf import build_als, build_bpr

        als_model = build_als(train, factors=MF_ALS_FACTORS, alpha=MF_ALS_ALPHA,
                              reg=MF_ALS_REG, iters=MF_ALS_ITERS, seed=MF_SEED)
        bpr_model = build_bpr(train, factors=MF_BPR_FACTORS, reg=MF_BPR_REG,
                              iters=MF_BPR_EPOCHS, lr=MF_BPR_LR, seed=MF_SEED)
        hybrid_fn = strategies.pop("三路混合")   # 保持「本系统」始终排在最后
        strategies["隐式 ALS"] = lambda u, m=als_model: m.recommend(u, k=k)
        strategies["BPR-MF"] = lambda u, m=bpr_model: m.recommend(u, k=k)
        strategies["三路混合"] = hybrid_fn

    results, all_recommended = [], set()
    for name, fn in strategies.items():
        ps, rs, ns, dvs, nvs = [], [], [], [], []
        recommended = set()
        for u in users:
            recs = [cid for cid, _ in fn(u)]
            test_set = set(test[u].keys())
            p, r, n = _precision_recall_ndcg(recs, test_set, k)
            ps.append(p); rs.append(r); ns.append(n)
            dvs.append(_diversity_of(eng, recs))
            nvs.append(_novelty_of(eng, recs, total_users))
            recommended.update(recs)
        all_recommended.update(recommended)
        results.append({
            "algo": name,
            "precision": sum(ps) / len(ps) if ps else 0.0,
            "recall": sum(rs) / len(rs) if rs else 0.0,
            "ndcg": sum(ns) / len(ns) if ns else 0.0,
            "diversity": sum(dvs) / len(dvs) if dvs else 0.0,
            "novelty": sum(nvs) / len(nvs) if nvs else 0.0,
            "coverage": len(recommended),
        })

    # K 值曲线：三路混合在不同 K 下的表现（K 越大，召回越多、准确率通常越低）
    curve = []
    for kk in (5, 10, 15, 20):
        ps, rs, ns = [], [], []
        for u in users:
            recs = [cid for cid, _ in eng.recommend(
                u, scene="home", k=kk, w_itemcf=wi, w_usercf=wu, w_content=wc
            )]
            test_set = set(test[u].keys())
            p, r, n = _precision_recall_ndcg(recs, test_set, kk)
            ps.append(p); rs.append(r); ns.append(n)
        curve.append({
            "k": kk,
            "precision": sum(ps) / len(ps) if ps else 0.0,
            "recall": sum(rs) / len(rs) if rs else 0.0,
            "ndcg": sum(ns) / len(ns) if ns else 0.0,
        })

    all_concerts = set()
    for items in interactions.values():
        all_concerts.update(items.keys())

    # 评分精度 RMSE / MAE：ItemCF 预测分 vs 留出项的真实分值。
    # 与排序指标共用同一次划分，避免重复训练相似度矩阵（那是最耗时的部分）。
    sq_err, abs_err, n = 0.0, 0.0, 0
    for u in users:
        for cid, true_val in test[u].items():
            pred = _predict_rating(train, eng.item_sim, u, cid)
            if pred > 0:
                sq_err += (pred - true_val) ** 2
                abs_err += abs(pred - true_val)
                n += 1
    rmse = (sq_err / n) ** 0.5 if n else 0.0
    mae = abs_err / n if n else 0.0

    hybrid = next((r for r in results if r["algo"] == "三路混合"), None)

    return {
        "n_users": len(users),
        "n_concerts": len(all_concerts),
        "k": k,
        "protocol": "time" if (protocol == "time" and times) else "random",
        "compare": results,
        "curve": curve,
        "overall_coverage": len(all_recommended) / len(all_concerts) if all_concerts else 0.0,
        # 本系统（三路混合）的核心指标一览，供评估大屏直接展示
        "overview": {
            "n_users": len(users),
            "precision_at_k": hybrid["precision"] if hybrid else 0.0,
            "recall_at_k": hybrid["recall"] if hybrid else 0.0,
            "ndcg_at_k": hybrid["ndcg"] if hybrid else 0.0,
            "rmse": rmse,
            "mae": mae,
            "coverage": len(all_recommended) / len(all_concerts) if all_concerts else 0.0,
            "diversity": hybrid["diversity"] if hybrid else 0.0,
            "novelty": hybrid["novelty"] if hybrid else 0.0,
        },
    }


def weight_scan(
    interactions: dict,
    concert_tags: dict,
    k: int = 10,
    max_users: int = 80,
    seed: int = 42,
    times: dict = None,
) -> list:
    """
    权重敏感性扫描：固定同一次划分，扫描 ItemCF 权重占比从 0 到 1 时三路混合的 NDCG@K。
    用途：为「融合权重为什么取这个值」提供依据（论文里的权重敏感性曲线）。
    只训练一次模型，逐个权重仅重排，因此比反复训练快得多。

    ItemCF 与 UserCF 的权重按原有比例缩放，保证两者相对关系不变，
    只改变「协同过滤整体」与「内容过滤」的占比。
    """
    if times:
        train, test = split_by_time(interactions, times, 0.3)
    else:
        train, test = _split_train_test(interactions, 0.3, seed)
    eng = RecommendationEngine().fit(train, concert_tags, {}, {})
    users = [u for u in test if test[u]][:max_users]
    if not users:
        return []

    ratio = W_ITEMCF / (W_ITEMCF + W_USERCF)
    out = []
    for share in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        ns, ps = [], []
        for u in users:
            recs = [cid for cid, _ in eng.recommend(
                u, scene="home", k=k,
                w_itemcf=share * ratio * 1.0,
                w_usercf=share * (1 - ratio) * 1.0,
                w_content=(1.0 - share) * 1.0,
            )]
            p, _, n = _precision_recall_ndcg(recs, set(test[u].keys()), k)
            ns.append(n); ps.append(p)
        out.append({
            "cf_share": share,
            "content_share": round(1.0 - share, 2),
            "ndcg": sum(ns) / len(ns),
            "precision": sum(ps) / len(ps),
        })
    return out


def _content_recs(engine, train, user_id, k):
    """内容过滤召回：用户画像向量 vs 演出特征向量的余弦相似度 Top-K。"""
    profile = content.build_user_profile(train, engine.vectors, user_id)
    scores = content.profile_scores(profile, engine.vectors, exclude=set(train.get(user_id, {})))
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
