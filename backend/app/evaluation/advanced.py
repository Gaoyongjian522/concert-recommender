"""
补充实验编排（论文第十章）：分群评估、Leave-One-Out、负采样、显著性检验、
MMR / EE 消融。

与主评估 `compare.py` 的关系：
- `compare.py` 给出「8 种算法在同一划分下的横向对比」，是主结论。
- 本文件回答三类追问：换更严格的协议还成立吗？新用户会不会被平均数掩盖？
  提升在统计上显著吗？多样性/探索的代价有多大？
- 所有实验共用 `split_by_time` 口径与固定种子，保证可复现。
"""
from ..recommender import coldstart, itemcf
from ..recommender.engine import RecommendationEngine
from ..recommender.utils import top_k
from .compare import _diversity_of, _novelty_of, _precision_recall_ndcg
from .metrics import (group_users_by_activity, paired_bootstrap,
                      sample_negatives, split_by_time, split_leave_one_out)


def _meta_from_tags(concert_tags: dict) -> dict:
    """从内容标签里还原 MMR 需要的业务属性（艺人/城市/品类/价位）。"""
    meta = {}
    for cid, tags in concert_tags.items():
        d = {}
        for ttype, tval in tags:
            if ttype in ("artist", "city", "category", "price_tier"):
                d[ttype] = tval
        meta[cid] = d
    return meta


def _fused_scores(eng, user_id, size=80) -> dict:
    """取三路融合后的完整候选分（未截断），供多种后处理配置复用，避免重复召回。"""
    cf_item, cf_user, ct = eng._recall(user_id, size=size)
    return eng._fuse(cf_item, cf_user, ct)


def _three_strategies(eng, train, user_id, size, all_items):
    """返回 3 个代表性策略的 Top-size 结果：热门 / ItemCF / 三路混合。"""
    return {
        "热门基线": coldstart.top_popular(
            eng.popularity, size, exclude=set(train.get(user_id, {}))
        ),
        "ItemCF-改进": itemcf.recommend(
            eng.item_sim, train, user_id, k=size, exclude_known=True
        ),
        "三路混合": top_k(_fused_scores(eng, user_id, size), size),
    }


def by_group(interactions, concert_tags, times, k=10, max_users=120) -> list:
    """按训练交互数分群，比较各群上的 NDCG@K，暴露「平均数掩盖新用户」。"""
    train, test = split_by_time(interactions, times, 0.3)
    eng = RecommendationEngine().fit(train, concert_tags, _meta_from_tags(concert_tags), {})
    groups = group_users_by_activity(train, test)
    all_items = {c for items in interactions.values() for c in items}
    out = []
    for gname, users in groups.items():
        users = users[:max_users]
        if not users:
            out.append({"group": gname, "n_users": 0, "strategies": {}})
            continue
        per_strategy = {name: [] for name in ("热门基线", "ItemCF-改进", "三路混合")}
        for u in users:
            recs_map = _three_strategies(eng, train, u, k * 4, all_items)
            for name, recs in recs_map.items():
                ndcg = _precision_recall_ndcg(
                    [c for c, _ in recs[:k]], set(test[u]), k
                )[2]
                per_strategy[name].append(ndcg)
        out.append({
            "group": gname,
            "n_users": len(users),
            "strategies": {
                name: round(sum(v) / len(v), 4) if v else 0.0
                for name, v in per_strategy.items()
            },
        })
    return out


def loo_and_negative(interactions, concert_tags, times, k=10,
                     n_neg=99, max_users=120) -> dict:
    """Leave-One-Out 与负采样两套更严格的协议。

    LOO 报 HR@K / NDCG@K；负采样报 HitRatio@K（正样本在 1+N 个候选中的排名）。
    注意：负采样是采样指标，绝对数值不能与主表的全量 NDCG 直接比较。
    """
    all_items = {c for items in interactions.values() for c in items}
    train, test = split_leave_one_out(interactions, times)
    eng = RecommendationEngine().fit(train, concert_tags, _meta_from_tags(concert_tags), {})
    users = [u for u in test if test[u]][:max_users]

    # --- LOO：每用户仅 1 个正样本，HR@K 即「是否命中」 ---
    loo = {name: {"hr": [], "ndcg": []}
           for name in ("热门基线", "ItemCF-改进", "三路混合")}
    for u in users:
        recs_map = _three_strategies(eng, train, u, k, all_items)
        for name, recs in recs_map.items():
            ids = [c for c, _ in recs[:k]]
            pos = next(iter(test[u]))
            loo[name]["hr"].append(1.0 if pos in ids else 0.0)
            loo[name]["ndcg"].append(
                _precision_recall_ndcg(ids, set(test[u]), k)[2]
            )
    loo_out = {
        name: {
            "hr_at_k": round(sum(v["hr"]) / len(v["hr"]), 4) if v["hr"] else 0.0,
            "ndcg_at_k": round(sum(v["ndcg"]) / len(v["ndcg"]), 4) if v["ndcg"] else 0.0,
        }
        for name, v in loo.items()
    }

    # --- 负采样：1 个正样本 + N 个从未交互的负样本，看正样本能否排进前 K ---
    train30, test30 = split_by_time(interactions, times, 0.3)
    eng30 = RecommendationEngine().fit(train30, concert_tags, _meta_from_tags(concert_tags), {})
    samples = sample_negatives(train30, test30, all_items, n_neg=n_neg)
    hit = {"ItemCF-改进": [], "三路混合": []}
    for u, rows in list(samples.items())[:max_users]:
        itemcf_scores = dict(itemcf.recommend(
            eng30.item_sim, train30, u, k=len(all_items), exclude_known=True
        ))
        fused = _fused_scores(eng30, u, len(all_items))
        for pos, negs in rows:
            candidates = [pos] + negs
            for name, scores in (("ItemCF-改进", itemcf_scores), ("三路混合", fused)):
                ranked = sorted(candidates, key=lambda c: (-scores.get(c, 0.0), c))
                hit[name].append(1.0 if pos in ranked[:k] else 0.0)
    neg_out = {
        name: round(sum(v) / len(v), 4) if v else 0.0
        for name, v in hit.items()
    }
    return {
        "loo": loo_out,
        "negative_sampling": {"n_neg": n_neg, "hit_ratio_at_k": neg_out},
        "note": "负采样 HitRatio 为采样指标，不可与全量 NDCG 横向比较",
    }


def ablation_rerank(interactions, concert_tags, times, k=10, max_users=80) -> list:
    """MMR / EE 消融：一次召回、多种后处理配置，给出准确率与多样性的权衡。

    配置里 λ=1.0 等价于关闭 MMR，ε=0 等价于关闭 EE，便于读表比较。
    """
    meta = _meta_from_tags(concert_tags)
    train, test = split_by_time(interactions, times, 0.3)
    eng = RecommendationEngine().fit(train, concert_tags, meta, {})
    users = [u for u in test if test[u]][:max_users]

    configs = [
        ("三路混合（无后处理）", {"mmr": False, "ee": False}),
        ("MMR λ=1.0", {"mmr": True, "mmr_lambda": 1.0, "ee": False}),
        ("MMR λ=0.85", {"mmr": True, "mmr_lambda": 0.85, "ee": False}),
        ("MMR λ=0.7", {"mmr": True, "mmr_lambda": 0.7, "ee": False}),
        ("MMR λ=0.5", {"mmr": True, "mmr_lambda": 0.5, "ee": False}),
        ("EE ε=0.1", {"mmr": False, "ee": True, "ee_epsilon": 0.1}),
        ("EE ε=0.2", {"mmr": False, "ee": True, "ee_epsilon": 0.2}),
        ("线上默认 MMR+EE", {"mmr": True, "mmr_lambda": 0.85,
                            "ee": True, "ee_epsilon": 0.1}),
    ]
    acc = {name: {"ndcg": [], "div": [], "nov": [], "rec": set()} for name, _ in configs}
    for u in users:
        fused = _fused_scores(eng, u, 80)
        ranked = top_k(fused, 80)
        # EE 的长尾池需要重排前的完整候选，由引擎 _postprocess 内部处理
        for name, opts in configs:
            final = eng._postprocess(list(ranked), k, opts)
            ids = [c for c, _ in final]
            acc[name]["ndcg"].append(
                _precision_recall_ndcg(ids, set(test[u]), k)[2]
            )
            acc[name]["div"].append(_diversity_of(eng, ids))
            acc[name]["nov"].append(_novelty_of(eng, ids, len(train)))
            acc[name]["rec"].update(ids)

    all_items = {c for items in interactions.values() for c in items}
    return [
        {
            "config": name,
            "ndcg": round(sum(v["ndcg"]) / len(v["ndcg"]), 4) if v["ndcg"] else 0.0,
            "diversity": round(sum(v["div"]) / len(v["div"]), 4) if v["div"] else 0.0,
            "novelty": round(sum(v["nov"]) / len(v["nov"]), 4) if v["nov"] else 0.0,
            "coverage": round(len(v["rec"]) / len(all_items), 4) if all_items else 0.0,
        }
        for name, v in acc.items()
    ]


def bootstrap_hybrid_vs_itemcf(interactions, concert_tags, times,
                               ratios=(0.2, 0.25, 0.3, 0.35, 0.4),
                               k=10, max_users=120) -> dict:
    """5 档留出比例下收集逐用户 NDCG 差值，做配对 bootstrap 显著性检验。"""
    per_ratio, diffs_a, diffs_b = [], [], []
    for ratio in ratios:
        train, test = split_by_time(interactions, times, ratio)
        eng = RecommendationEngine().fit(train, concert_tags, {}, {})
        users = [u for u in test if test[u]][:max_users]
        a, b = [], []
        for u in users:
            rec_h = [c for c, _ in eng.recommend(u, scene="home", k=k)]
            rec_i = [c for c, _ in itemcf.recommend(
                eng.item_sim, train, u, k=k, exclude_known=True
            )]
            tset = set(test[u])
            a.append(_precision_recall_ndcg(rec_h, tset, k)[2])
            b.append(_precision_recall_ndcg(rec_i, tset, k)[2])
        per_ratio.append({
            "ratio": ratio,
            "n_users": len(users),
            "hybrid": round(sum(a) / len(a), 4) if a else 0.0,
            "itemcf": round(sum(b) / len(b), 4) if b else 0.0,
        })
        diffs_a.extend(a)
        diffs_b.extend(b)
    return {
        "per_ratio": per_ratio,
        "test": paired_bootstrap(diffs_a, diffs_b, n_boot=1000),
        "note": "H0：三路混合与 ItemCF-改进无差异；CI 下界>0 或 p<0.05 即显著更优",
    }


def run_all(interactions, concert_tags, times, k=10, max_users=80) -> dict:
    """一键跑完补充实验，供 /api/evaluation/advanced 缓存后返回给实验室页面。"""
    return {
        "k": k,
        "n_users": max_users,
        "by_group": by_group(interactions, concert_tags, times, k, max_users),
        **loo_and_negative(interactions, concert_tags, times, k,
                           max_users=max_users),
        "ablation": ablation_rerank(interactions, concert_tags, times, k, max_users),
        "bootstrap": bootstrap_hybrid_vs_itemcf(
            # 显著性检验用全量测试用户（约 137 人 × 5 档 = 685 个配对差值），
            # 不跟随页面上的 users_limit 截断：样本变少会让 CI 跨过 0，
            # 得出与小样本不一致的结论，论文里会造成两种口径。
            interactions, concert_tags, times, k=k, max_users=150
        ),
    }
