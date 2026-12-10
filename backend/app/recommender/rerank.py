"""
推荐后处理：负反馈、曝光去重、MMR 多样性重排、探索与利用（EE）。

这四步都发生在「三路融合打分之后、返回 Top-K 之前」，属于排序层，
不改变 ItemCF / UserCF 的相似度矩阵，也不改变融合权重 W_*。
因此离线评估的主结论不受影响，每一项都能单独开关做消融与现场演示。

【MMR】最大边际相关：
    score(c) = λ·norm(相关度) - (1-λ)·max_{s∈已选} cos(内容向量 c, 内容向量 s)
    λ=1 退化为纯相关度排序；λ 越小越强调「别和已选的太像」。
    本项目已有的覆盖率/多样性指标只在离线报告里出现，MMR 把它变成线上能力。

【EE】ε-greedy：
    把 Top-K 末尾 ε 比例的位置换成低热门度（高新颖性）的长尾候选，
    在准确率与「发现新口味」之间做可控权衡；只在候选池充足时才替换。
"""
import random

from .itemcf import similar_items
from .utils import cosine_dense


def build_dislike_penalties(disliked: set, item_sim: dict,
                            decay: float = 0.6, topn: int = 10) -> dict:
    """
    负反馈扩散：用户点「不感兴趣」的演出本身会被直接排除（由 excluded 处理），
    这里再把它的 ItemCF 相似邻居分数乘以 decay，避免「换了个马甲又推回来」。

    :return: {concert_id: 分数乘数}，多个 dislike 命中同一邻居不重复叠加。
    """
    penalties = {}
    for cid in disliked:
        for neighbor, _sim in similar_items(item_sim, cid, topn, exclude=disliked):
            penalties[neighbor] = min(penalties.get(neighbor, 1.0), decay)
    return penalties


def apply_feedback(ranked: list, excluded: set = None, penalties: dict = None) -> list:
    """
    应用硬排除与软衰减。保留全部候选（不截断），供 MMR / EE 继续挑选。

    - excluded：dislike 的演出 + N 天内曝光过却没有任何正向行为的演出
    - penalties：dislike 相似邻居的分数乘数
    """
    out = []
    for cid, score in ranked:
        if excluded and cid in excluded:
            continue
        mult = penalties.get(cid, 1.0) if penalties else 1.0
        out.append((cid, score * mult))
    # 乘数可能改变相对次序，重新排一次
    return sorted(out, key=lambda kv: (-kv[1], kv[0]))


def mmr_rerank(ranked: list, vectors: dict, lam: float = 0.85,
               k: int = 10, pool: int = 60, meta: dict = None) -> list:
    """
    贪心 MMR 重排。返回值仍是 [(concert_id, 原始融合分), ...]，
    分数保持原值便于前端展示与归因，只有顺序改变。

    :param vectors: {concert_id: 内容特征向量}，复用 content.build_content_model 的结果
    :param meta: {concert_id: {artist, city, category, ...}}，用于补一层业务重合度
    :param pool: 参与重排的候选数量上限，控制计算量
    """
    cand = ranked[:pool]
    if not cand:
        return []
    if lam >= 1.0 or not vectors:
        return cand[:k]

    def redundancy(c, s):
        """冗余度 = max(内容余弦, 业务属性重合度)。

        内容向量是稀疏 one-hot，两场没有共同标签时余弦恒为 0，
        单靠它 MMR 会退化成纯相关度排序。因此补一层可解释的业务重合度：
        同艺人 0.55 / 同城市 0.30 / 同品类 0.15，正好治理「同巡演刷屏」。
        """
        vc, vs = vectors.get(c), vectors.get(s)
        r = cosine_dense(vc, vs) if vc and vs else 0.0
        m1, m2 = (meta or {}).get(c), (meta or {}).get(s)
        if m1 and m2:
            overlap = 0.0
            if m1.get("artist") and m1.get("artist") == m2.get("artist"):
                overlap += 0.55
            if m1.get("city") and m1.get("city") == m2.get("city"):
                overlap += 0.30
            if m1.get("category") and m1.get("category") == m2.get("category"):
                overlap += 0.15
            r = max(r, overlap)
        return r

    # 相关度用「候选池内的归一化排序位置」而不是融合分 min-max。
    # 原因：三路融合分在完整候选池里呈断崖式分布（Top1 与第 10 名差一个量级），
    # 直接 min-max 会让 λ·相关度 的差距远大于 (1-λ)·冗余度，惩罚永远翻不了盘，
    # MMR 退化成原排序。位置归一化与分值尺度无关，且不会把低分长尾硬推到首位。
    # 预计算候选两两冗余度：贪心循环原本每步都要重算 selected×候选 次余弦，
    # 这里一次算完存表，线上每次推荐与离线消融都能省下数倍计算量。
    cand_ids = [c for c, _ in cand]
    red_cache = {}
    for x, a in enumerate(cand_ids):
        for b in cand_ids[x + 1:]:
            # 冗余度对称，键统一按数值排序，取值时才能用同一规则命中
            key = (a, b) if a < b else (b, a)
            red_cache[key] = redundancy(a, b)

    def get_red(a, b):
        return red_cache[(a, b)] if a < b else red_cache[(b, a)]

    rel = {cid: 1.0 - i / len(cand) for i, (cid, _s) in enumerate(cand)}
    remaining = [cid for cid, _ in cand]
    score_map = dict(cand)
    selected = []
    for _ in range(min(k, len(remaining))):
        best, best_val = None, float("-inf")
        for cid in remaining:
            # 与已选列表的最大内容相似度，即「同质化惩罚」
            max_sim = 0.0
            if selected:
                for s in selected:
                    sim = get_red(cid, s)
                    if sim > max_sim:
                        max_sim = sim
            val = lam * rel.get(cid, 0.0) - (1.0 - lam) * max_sim
            # 同分时按 id 稳定，保证结果可复现
            if val > best_val + 1e-12:
                best, best_val = cid, val
        if best is None:
            break
        selected.append(best)
        remaining.remove(best)
    return [(cid, score_map[cid]) for cid in selected]


def epsilon_greedy(ranked: list, popularity: dict, eps: float = 0.1,
                   k: int = 10, pool: int = 60, seed: int = 20261110,
                   tail: list = None) -> list:
    """
    ε-greedy 探索：保留前 k-n 个高相关结果，末尾 n 个位置换成冷门长尾。

    长尾按「热门度越低越优先」排序，并加一点固定种子的随机扰动，
    避免每次都推同一批冷门演出；候选不足时自动少换或不换。

    :param tail: 外部传入的长尾候选池。MMR 会把 ranked 截成 K 条，
                 此时必须把重排前的完整候选传进来，否则无长尾可探索。
    """
    base = ranked[:k]
    n = int(round(k * eps))
    if n <= 0 or not popularity:
        return base
    pool_items = tail if tail else ranked[k:pool]
    # 长尾池里剔除已经出现在 Top-K 的演出，避免「探索」推出重复项
    base_ids = {cid for cid, _ in base}
    pool_items = [(cid, s) for cid, s in pool_items if cid not in base_ids]
    if not pool_items:
        return base
    rng = random.Random(seed)
    # 归一化热门度到 0~1，扰动幅度 0.15 足以打散同热度演出
    pops = [popularity.get(cid, 0.0) for cid, _ in pool_items]
    hi = max(pops) or 1.0
    scored = sorted(
        ((p / hi + rng.random() * 0.15, cid, s)
         for (cid, s), p in zip(pool_items, pops)),
        key=lambda x: (x[0], x[1]),
    )[:n]
    picked = [(cid, s) for _v, cid, s in scored]
    return base[:k - len(picked)] + picked
