"""
基于物品的协同过滤（ItemCF）—— 本系统的协同过滤主线。

原理：
1. 物-物相似度：共同被同一用户交互过的两个演出更相似。
2. 给用户 u 推荐：把他交互过的演出 i 的相似演出 j 累加打分
   score(u, j) = Σ_{i∈N(u)} sim(i, j) · r(u, i)

相对经典余弦实现，这里有四处改进（每处都能在论文里单独讲）：

【改进 1】活跃用户惩罚（Inverse User Frequency, IUF）
    一位「什么都点」的用户（交互过 40 场）与一位只看 5 场的用户在共现证据上的分量
    不应该相等。用 w_u = 1/√log(1+|N(u)|) 给每位用户降权，
    抑制刷量/泛浏览用户把无关演出「连」到一起。

【改进 2】热门惩罚（指数 alpha）
    相似度分母取 (‖i‖·‖j‖)^alpha：
      alpha = 0.5 → 经典余弦
      alpha > 0.5 → 进一步压制「与谁都共现」的热门演出
      alpha < 0.5 → 放大热门演出的相似度
    演唱会场次里热门艺人（维也纳新年音乐会 9 场）极易霸榜，此项专门治它。

【改进 3】邻居截断（topn）
    每个演出只保留相似度最高的 topn 个邻居，裁掉长尾弱共现噪声；
    线上打分复杂度也从 O(n²) 降到 O(n·topn)。

【改进 4】打分归一化可选（norm_power）
    score(u, j) = Σ sim(i,j)·r(u,i) / (Σ sim(i,j))^norm_power
      norm_power = 0 → 经典加权求和（Top-N 准确率通常最高）
      norm_power = 1 → 除以相似度之和（偏向冷门，准确率会掉）
    默认 0；保留该参数是为了做消融实验。
"""
import math

from .utils import top_k


def build_item_similarity(
    interactions: dict,
    alpha: float = 0.5,
    use_iuf: bool = True,
    topn: int = 0,
) -> dict:
    """
    构建演出-演出相似度矩阵。

    :param interactions: {user_id: {concert_id: 分值}}
    :param alpha: 热门惩罚指数，0.5 即经典余弦，越大越压制热门
    :param use_iuf: 是否对活跃用户降权
    :param topn: 每个演出保留的邻居数上限，0 表示不截断
    :return: {concert_i: {concert_j: 相似度}}，仅保留正相似度
    """
    # 每个用户的降权系数：存 x = r·√w，使两向点积自然等于 r_i·r_j·w
    item_users: dict = {}
    for user, items in interactions.items():
        n_u = len(items)
        w = 1.0 / math.sqrt(math.log(1.0 + n_u)) if (use_iuf and n_u > 1) else 1.0
        for item, val in items.items():
            item_users.setdefault(item, {})[user] = float(val) * w

    norms = {i: math.sqrt(sum(x * x for x in vec.values())) for i, vec in item_users.items()}
    items = list(item_users.keys())
    sim: dict = {it: {} for it in items}

    # 对称矩阵只算一半，另一半镜像赋值
    for idx_i, i in enumerate(items):
        vec_i, norm_i = item_users[i], norms[i]
        if norm_i <= 0:
            continue
        row_i = sim[i]
        for j in items[idx_i + 1:]:
            vec_j, norm_j = item_users[j], norms[j]
            # 用较短的一边做交集，减少无谓查找
            short, long_ = (vec_i, vec_j) if len(vec_i) <= len(vec_j) else (vec_j, vec_i)
            dot = 0.0
            for u, x in short.items():
                y = long_.get(u)
                if y:
                    dot += x * y
            if dot <= 0:
                continue
            denom = (norm_i * norm_j) ** alpha
            if denom <= 0:
                continue
            s = dot / denom
            if s > 0:
                row_i[j] = s
                sim[j][i] = s

    # 邻居截断：只留最相似的前 topn 个
    if topn and topn > 0:
        for i in items:
            if len(sim[i]) > topn:
                sim[i] = dict(sorted(sim[i].items(), key=lambda kv: -kv[1])[:topn])
    return sim


def recommend(
    item_sim: dict,
    interactions: dict,
    user_id: int,
    k: int,
    exclude_known: bool = True,
    norm_power: float = 0.0,
) -> list:
    """
    基于物品相似度给用户推荐 Top-K 演出。

    :param item_sim: build_item_similarity 的输出
    :param interactions: 同上的交互矩阵
    :param user_id: 目标用户
    :param k: 返回数量
    :param exclude_known: 是否排除用户已交互过的演出
    :param norm_power: 相似度之和的归一化指数，0 表示不归一化（经典做法）
    :return: [(concert_id, score), ...] 降序
    """
    user_items = interactions.get(user_id, {})
    if not user_items:
        return []

    raw: dict = {}
    denom: dict = {}
    for i, vi in user_items.items():
        for j, s in item_sim.get(i, {}).items():
            if exclude_known and j in user_items:
                continue
            raw[j] = raw.get(j, 0.0) + s * vi
            if norm_power > 0:
                denom[j] = denom.get(j, 0.0) + s

    if norm_power > 0:
        scores = {j: raw[j] / (denom[j] ** norm_power) for j in raw if denom.get(j, 0.0) > 0}
    else:
        scores = raw
    return top_k(scores, k)


def similar_items(item_sim: dict, concert_id: int, k: int, exclude: set = None) -> list:
    """取某场演出的最相似邻居（详情页「相似演出」、解释归因共用）。"""
    exclude = exclude or set()
    neigh = item_sim.get(concert_id, {})
    cands = {cid: s for cid, s in neigh.items() if cid not in exclude}
    return top_k(cands, k)
