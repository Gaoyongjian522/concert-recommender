"""
离线评估指标。

覆盖本项目选定的全部指标：
- 排序质量（Top-N）：Precision@K、Recall@K、NDCG@K
- 评分精度：RMSE、MAE（基于 ItemCF 评分预测 vs 实际交互分值）
- 系统健康度：覆盖率 Coverage、多样性 Diversity、新颖性 Novelty

评估协议（两种，可按需选择）：
1. **按时间留出（默认，推荐）**：把每位用户最近 30% 的交互作测试集。
   演唱会推荐是强时序场景，系统永远用「过去」预测「接下来会看什么」，
   随机留出会让模型看到未来行为去猜过去，指标虚高且与线上不一致。
2. 随机留出：每位用户随机留出 30%。作为对照实验保留。
"""
import math
import random

from ..recommender.engine import RecommendationEngine
from ..recommender.utils import cosine_dense


def split_by_time(interactions: dict, times: dict = None, test_ratio: float = 0.3,
                  min_train: int = 2):
    """
    按时间留出：每位用户把「最近的 test_ratio 部分」作测试集。

    :param times: {user_id: {concert_id: 交互时间}}；缺失时退化为随机留出
    """
    if not times:
        return _split_train_test(interactions, test_ratio)

    train, test = {}, {}
    for u, items in interactions.items():
        seq = sorted(items.keys(), key=lambda c: times.get(u, {}).get(c) or 0)
        if len(seq) < min_train + 1:
            train[u] = dict(items)
            continue
        n_test = max(1, int(round(len(seq) * test_ratio)))
        n_test = min(n_test, len(seq) - min_train)
        test[u] = {c: items[c] for c in seq[-n_test:]}
        train[u] = {c: items[c] for c in seq[:-n_test]}
    return train, test


def _split_train_test(interactions: dict, test_ratio: float = 0.3, seed: int = 42):
    """按用户随机留出测试集（对照实验用）。"""
    rng = random.Random(seed)
    train, test = {}, {}
    for u, items in interactions.items():
        if len(items) < 3:
            # 交互过少无法留出，全作训练（不进测试用户）
            train[u] = dict(items)
            continue
        keys = list(items.keys())
        rng.shuffle(keys)
        n_test = max(1, int(len(keys) * test_ratio))
        test[u] = {k: items[k] for k in keys[:n_test]}
        train[u] = {k: items[k] for k in keys[n_test:]}
    return train, test


def _ndcg_at_k(recs, test_set, k):
    """二值相关的 NDCG@K。"""
    dcg = 0.0
    for i, cid in enumerate(recs[:k]):
        if cid in test_set:
            dcg += 1.0 / math.log2(i + 2)
    n_rel = min(len(test_set), k)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(n_rel))
    return dcg / idcg if idcg > 0 else 0.0


def _predict_rating(train, item_sim, user_id, concert_id):
    """ItemCF 评分预测：用相似演出的已知分值加权平均。"""
    numer, denom = 0.0, 0.0
    for i, vi in train.get(user_id, {}).items():
        s = item_sim.get(i, {}).get(concert_id, 0.0)
        if s > 0:
            numer += s * vi
            denom += s
    return numer / denom if denom > 0 else 0.0


def evaluate(
    interactions: dict,
    concert_tags: dict,
    k: int = 10,
    w_itemcf: float = None,
    w_usercf: float = None,
    w_content: float = None,
    times: dict = None,
    test_ratio: float = 0.3,
    seed: int = 42,
) -> dict:
    """
    一键离线评估，返回各指标字典。

    :param interactions: 全量交互矩阵 {user: {concert: 分值}}
    :param concert_tags: 内容标签，用于内容过滤与多样性计算
    :param times: {user: {concert: 交互时间}}；给了就按时间留出，否则随机留出
    """
    train, test = split_by_time(interactions, times, test_ratio) if times \
        else _split_train_test(interactions, test_ratio, seed)
    eng = RecommendationEngine().fit(train, concert_tags, {}, {})

    precisions, recalls, ndcgs = [], [], []
    all_recommended = set()
    total_concerts = set()
    for items in interactions.values():
        total_concerts.update(items.keys())

    # 多样性/新颖性所需
    popularity = eng.popularity
    total_users = max(1, len(train))

    per_user_div, per_user_nov = [], []

    for u, test_items in test.items():
        recs = [cid for cid, _ in eng.recommend(
            u, scene="home", k=k,
            w_itemcf=w_itemcf, w_usercf=w_usercf, w_content=w_content,
        )]
        test_set = set(test_items.keys())
        hits = sum(1 for cid in recs if cid in test_set)

        precisions.append(hits / k)
        recalls.append(hits / len(test_set) if test_set else 0.0)
        ndcgs.append(_ndcg_at_k(recs, test_set, k))
        all_recommended.update(recs)

        # 多样性：列表内平均内容相异度 = 1 - 平均内容相似度
        sims = []
        vecs = [eng.vectors.get(c) for c in recs if eng.vectors.get(c)]
        for a in range(len(vecs)):
            for b in range(a + 1, len(vecs)):
                sims.append(cosine_dense(vecs[a], vecs[b]))
        div = 1.0 - (sum(sims) / len(sims)) if sims else 0.0
        per_user_div.append(div)

        # 新颖性：推荐项的平均自信息 -log2(pop/total_users)
        nov = 0.0
        for cid in recs:
            pop = popularity.get(cid, 0.0)
            p = (pop + 1) / (total_users + 1)
            nov += -math.log2(p)
        per_user_nov.append(nov / len(recs)) if recs else per_user_nov.append(0.0)

    # 评分精度 RMSE / MAE（基于 ItemCF 预测分 vs 实际交互分值，作为代理指标）
    sq_err, abs_err, n = 0.0, 0.0, 0
    for u, test_items in test.items():
        for cid, true_val in test_items.items():
            pred = _predict_rating(train, eng.item_sim, u, cid)
            if pred > 0:
                sq_err += (pred - true_val) ** 2
                abs_err += abs(pred - true_val)
                n += 1
    rmse = (sq_err / n) ** 0.5 if n else 0.0
    mae = abs_err / n if n else 0.0

    return {
        "n_users": len(test),
        "precision_at_k": sum(precisions) / len(precisions) if precisions else 0.0,
        "recall_at_k": sum(recalls) / len(recalls) if recalls else 0.0,
        "ndcg_at_k": sum(ndcgs) / len(ndcgs) if ndcgs else 0.0,
        "rmse": rmse,
        "mae": mae,
        "coverage": len(all_recommended) / len(total_concerts) if total_concerts else 0.0,
        "diversity": sum(per_user_div) / len(per_user_div) if per_user_div else 0.0,
        "novelty": sum(per_user_nov) / len(per_user_nov) if per_user_nov else 0.0,
    }


# ---------------- 补充评估协议（论文第十章） ----------------
# 这些协议不取代「5 档时间留出平均」这个主结论，而是回答三类追问：
#   LOO/负采样 → 换一套更严格的协议，结论是否还成立？
#   分群       → 新用户/低频用户会不会被平均数字掩盖？
#   bootstrap  → 「混合比 ItemCF 好」这点在统计上显著吗？

def split_leave_one_out(interactions: dict, times: dict = None, min_train: int = 2):
    """Leave-One-Out：每位用户只留最近 1 条交互作测试，其余全部用于训练。

    这是推荐系统文献常用的严格协议，训练数据比 30% 留出更充分。
    :return: (train, test)
    """
    if not times:
        rng = random.Random(42)
        train, test = {}, {}
        for u, items in interactions.items():
            if len(items) < min_train + 1:
                train[u] = dict(items)
                continue
            key = rng.choice(list(items.keys()))
            test[u] = {key: items[key]}
            train[u] = {c: v for c, v in items.items() if c != key}
        return train, test

    train, test = {}, {}
    for u, items in interactions.items():
        if len(items) < min_train + 1:
            train[u] = dict(items)
            continue
        last = max(items.keys(), key=lambda c: times.get(u, {}).get(c) or 0)
        test[u] = {last: items[last]}
        train[u] = {c: v for c, v in items.items() if c != last}
    return train, test


def sample_negatives(train: dict, test: dict, all_items: set,
                     n_neg: int = 99, seed: int = 42) -> dict:
    """为每个测试正样本配 n_neg 个「用户从未交互过」的负样本。

    负采样评估的指标是 HitRatio@K（正样本是否排进候选前 K），
    它的数值与全量排序的 NDCG@K 口径不同，**不可直接横向比较**，
    文档与答辩必须说明这一点。
    :return: {user_id: [(正样本, [负样本...]), ...]}
    """
    rng = random.Random(seed)
    items = sorted(all_items)
    out = {}
    for u, pos_dict in test.items():
        seen = set(train.get(u, {})) | set(pos_dict)
        candidates = [c for c in items if c not in seen]
        rows = []
        for pos in pos_dict:
            neg = rng.sample(candidates, min(n_neg, len(candidates))) if candidates else []
            rows.append((pos, neg))
        out[u] = rows
    return out


def group_users_by_activity(train: dict, test: dict,
                            low_max: int = 3, mid_max: int = 8) -> dict:
    """按训练集交互数把测试用户分成冷启动 / 低频 / 活跃三群。

    分群能暴露「平均数掩盖了新用户」的问题：一个在全量上表现好的算法，
    可能在交互数 <3 的用户上完全失效。
    """
    groups = {"冷启动": [], "低频": [], "活跃": []}
    for u in test:
        if not test[u]:
            continue
        n = len(train.get(u, {}))
        if n < low_max:
            groups["冷启动"].append(u)
        elif n <= mid_max:
            groups["低频"].append(u)
        else:
            groups["活跃"].append(u)
    return groups


def paired_bootstrap(values_a: list, values_b: list,
                     n_boot: int = 1000, seed: int = 42) -> dict:
    """配对 bootstrap：检验「算法 A 比 B 好」是否统计显著。

    values_a / values_b 是同一批用户在两个算法上的逐用户指标（如 NDCG@10）。
    对差值向量做有放回重采样，给出均值差的 95% 置信区间与双尾经验 p 值。
    置信区间下界 > 0 即说明 A 显著优于 B。
    """
    n = min(len(values_a), len(values_b))
    if n == 0:
        return {"n": 0, "mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p_value": 1.0}
    diffs = [values_a[i] - values_b[i] for i in range(n)]
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        means.append(sum(diffs[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    low = means[int(0.025 * n_boot)]
    high = means[min(n_boot - 1, int(0.975 * n_boot))]
    # 双尾经验 p：重采样均值差 ≤ 0 的比例乘 2（截断到 1）
    non_positive = sum(1 for m in means if m <= 0) / n_boot
    return {
        "n": n,
        "mean_a": sum(values_a[:n]) / n,
        "mean_b": sum(values_b[:n]) / n,
        "mean_diff": sum(diffs) / n,
        "ci_low": low,
        "ci_high": high,
        "p_value": min(1.0, 2 * min(non_positive, 1 - non_positive)),
    }
