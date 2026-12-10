"""
算法通用工具函数：余弦相似度、Top-K 截取、最小-最大归一化。

这些函数不依赖任何第三方库，纯 Python 实现，便于在毕设中逐行讲解原理。
"""


def cosine(a: dict, b: dict) -> float:
    """
    计算两个稀疏向量（dict 形式：{维度: 取值}）的余弦相似度。
    仅对两向量共有维度做点积，避免全量遍历。
    """
    # 取较短的向量做外循环，减少字典查找次数
    if len(a) > len(b):
        a, b = b, a
    dot = 0.0
    norm_a = 0.0
    for key, va in a.items():
        norm_a += va * va
        vb = b.get(key)
        if vb:
            dot += va * vb
    norm_b = sum(v * v for v in b.values())
    denom = (norm_a ** 0.5) * (norm_b ** 0.5)
    return dot / denom if denom > 0 else 0.0


def cosine_dense(a: list, b: list) -> float:
    """稠密向量（list）余弦相似度，用于内容过滤特征向量。"""
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    denom = na * nb
    return dot / denom if denom > 0 else 0.0


def normalize_minmax(scores: dict) -> dict:
    """
    将 {key: score} 线性归一到 [0, 1]，便于不同来源的打分（CF 分、内容分）可比、可加权。
    若全部相等则统一置 1.0。
    """
    if not scores:
        return {}
    lo = min(scores.values())
    hi = max(scores.values())
    if hi == lo:
        return {k: 1.0 for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def top_k(scores: dict, k: int):
    """
    对 {key: score} 按分值降序取前 k 个，返回 [(key, score), ...]。
    分数相等时按 key 稳定排序。
    """
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:k]
