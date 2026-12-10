"""
冷启动处理（Cold Start）。

两类典型冷启动：
1. 新用户（无交互行为）：无法用 CF，退而用「全局热门 + 同城演出」兜底，
   这些内容对绝大多数用户都有基础吸引力，且同城演出与用户强相关。
2. 新演出（无交互记录）：无法用 CF 相似度，退而用「内容相似」推给偏好匹配的用户。

说明：内容过滤（content 模块）本身也能缓解冷启动，这里补充「全局热门/同城」这类
不依赖任何个性化信号的强鲁棒兜底策略，保证任何情况下推荐列表非空。
"""
from .utils import top_k


def build_popularity(interactions: dict) -> dict:
    """
    计算每个演出的热门度：交互用户数（带分值累计），用于热门兜底与覆盖率评估。
    """
    pop: dict = {}
    for items in interactions.values():
        for cid, val in items.items():
            pop[cid] = pop.get(cid, 0.0) + val
    return pop


def top_popular(popularity: dict, k: int, exclude: set = None) -> list:
    """全局热门 Top-K（排除已交互）。"""
    exclude = exclude or set()
    cands = {cid: s for cid, s in popularity.items() if cid not in exclude}
    return top_k(cands, k)


def same_city_candidates(
    concert_meta: dict,
    popularity: dict,
    city: str,
    k: int,
    exclude: set = None,
) -> list:
    """
    同城演出，按热门度排序（冷启动同城兜底）。
    :param concert_meta: {concert_id: {"city": ..., ...}}
    """
    exclude = exclude or set()
    cands = {
        cid: popularity.get(cid, 0.0)
        for cid, meta in concert_meta.items()
        if meta.get("city") == city and cid not in exclude
    }
    return top_k(cands, k)
