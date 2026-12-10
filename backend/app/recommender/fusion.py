"""
加权融合（Hybrid Fusion）—— 把多路召回分合成最终推荐分。

融合公式（N 路通用）：
    final(c) = Σ_r [ w_r · norm_r(c) ] / Σ_r w_r

- 每一路先各自 min-max 归一化到 [0,1]，消除量纲差异
  （ItemCF 的加权和、UserCF 的邻居分、内容余弦分三者尺度完全不同）。
- 某一路缺失（如冷启动无 CF 分）时，该项按 0 计，等价于自然退化为其余路的组合。
- 权重是混合推荐的关键旋钮，由 config 与离线权重扫描共同确定。

本系统的三路分别是：
    ItemCF（物品协同过滤）  —— 主召回，捕捉「相似演出的连带消费」
    UserCF（用户协同过滤）  —— 辅助召回，捕捉「同好群体的口味外溢」
    Content（内容过滤）     —— 兜底召回，解决新演出与新用户的冷启动
"""
from .utils import normalize_minmax


def fuse_multi(parts: list) -> dict:
    """
    N 路加权融合。

    :param parts: [(scores_dict, weight), ...]，weight 可为 0（该路不参与）
    :return: {concert_id: 融合分(0~1)}
    """
    cleaned = [(normalize_minmax(s or {}), float(w)) for s, w in parts if w and s]
    if not cleaned:
        return {}
    total_w = sum(w for _, w in cleaned) or 1.0

    fused: dict = {}
    for scores, w in cleaned:
        coef = w / total_w
        for cid, v in scores.items():
            fused[cid] = fused.get(cid, 0.0) + coef * v
    return fused


def fuse(
    cf_scores: dict,
    content_scores: dict,
    w_cf: float = 0.6,
    w_content: float = 0.4,
) -> dict:
    """
    两路融合（保留的兼容接口，等价于 fuse_multi 只传两路）。
    """
    return fuse_multi([(cf_scores, w_cf), (content_scores, w_content)])
