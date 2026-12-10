"""
基于用户的协同过滤（UserCF）—— 协同过滤的第二路召回。

原理：
1. 用户相似度：两个用户交互的演出越重合，口味越接近（余弦相似度）。
2. 给用户 u 推荐：找最相似的若干邻居，把他们喜欢、而 u 还没看过的演出按相似度加权汇总。

相对经典实现的改进（与 ItemCF 对称的一套）：
【改进 1】热门物品惩罚（Inverse Item Frequency, IIF）
    「谁都点过」的头部演出（如维也纳新年音乐会）几乎不携带口味信息，
    两位用户都点过它并不能说明他们口味相近。用 w_i = 1/√log(1+|N(i)|) 给物品降权。
【改进 2】近邻截断（topn）
    只保留每位用户最相似的 topn 个邻居，裁掉弱相似的噪声邻居。

定位：与 ItemCF 互补——
- ItemCF 回答「和你喜欢过的演出相似的还有什么」；
- UserCF 回答「和你口味相似的人还在看什么」，能带出跨品类的意外发现，
  多样性通常高于 ItemCF，适合与 ItemCF 融合。
"""
import math

from .utils import cosine, top_k


def build_user_similarity(
    interactions: dict,
    topn: int = 20,
    use_iif: bool = True,
    alpha: float = 0.5,
) -> dict:
    """
    构建用户-用户相似度矩阵（每个用户保留最相似的 topn 个）。

    :param interactions: {user_id: {concert_id: 分值}}
    :param topn: 每个用户保留的近邻数
    :param use_iif: 是否对热门物品降权
    :param alpha: 热门物品惩罚指数，0.5 即经典余弦
    :return: {user_u: {user_v: 相似度}}
    """
    # 物品热门度：被多少用户交互过
    item_count: dict = {}
    for items in interactions.values():
        for i in items:
            item_count[i] = item_count.get(i, 0) + 1

    # 加权向量：x_ui = r_ui · w_i，使余弦自然带上热门惩罚
    weighted: dict = {}
    for u, items in interactions.items():
        vec = {}
        for i, v in items.items():
            n_i = item_count.get(i, 1)
            w = 1.0 / math.sqrt(math.log(1.0 + n_i)) if (use_iif and n_i > 1) else 1.0
            vec[i] = float(v) * w
        weighted[u] = vec

    users = list(weighted.keys())
    sim: dict = {u: {} for u in users}
    for idx_u, u in enumerate(users):
        vec_u = weighted[u]
        for v in users[idx_u + 1:]:
            s = cosine(vec_u, weighted[v])
            # alpha≠0.5 时对相似度做一次幂变换，进一步压制「大而全」的邻居
            if s > 0 and alpha != 0.5:
                s = s ** (alpha / 0.5)
            if s > 0:
                sim[u][v] = s
                sim[v][u] = s

    # 仅保留 topn 近邻，裁剪长尾噪声
    for u in users:
        sim[u] = dict(sorted(sim[u].items(), key=lambda kv: -kv[1])[:topn])
    return sim


def recommend(
    user_sim: dict,
    interactions: dict,
    user_id: int,
    k: int,
    exclude_known: bool = True,
    norm_power: float = 0.0,
) -> list:
    """
    基于相似用户给目标用户推荐 Top-K 演出。

    :return: [(concert_id, score), ...] 降序
    """
    if user_id not in user_sim:
        return []
    user_items = interactions.get(user_id, {})
    scores: dict = {}
    denom: dict = {}
    for other, s in user_sim[user_id].items():
        for item, val in interactions.get(other, {}).items():
            if exclude_known and item in user_items:
                continue
            scores[item] = scores.get(item, 0.0) + s * val
            if norm_power > 0:
                denom[item] = denom.get(item, 0.0) + s
    if norm_power > 0:
        scores = {i: v / (denom[i] ** norm_power) for i, v in scores.items() if denom.get(i, 0.0) > 0}
    return top_k(scores, k)
