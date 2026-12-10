"""
基于内容的过滤（Content-Based Filtering）。

思路：
- 把每个演出用「标签特征向量」表示（艺人/城市/类型/票价档位 one-hot，艺人权重更高）。
- 演出之间的内容相似度 = 特征向量余弦。
- 用户画像 = 其交互过的演出特征向量，按交互分值加权累加。
- 给用户的推荐分 = 用户画像 与 候选演出特征向量 的余弦相似度。

作用：
1. 解决协同过滤的「冷启动」——新用户无行为时也可用画像/热门兜底；
2. 与 CF 融合后，缓解 CF 只推「相似口味」导致的多样性不足。
"""
from .utils import cosine_dense


# 不同标签类型对演唱会推荐的重要性不同：艺人最重要，其次类型，城市/票价次之
TAG_WEIGHTS = {
    "artist": 3.0,
    "category": 2.0,
    "city": 1.0,
    "price_tier": 1.0,
}


def build_content_model(concert_tags: dict) -> tuple:
    """
    构建内容特征模型。

    :param concert_tags: {concert_id: [(tag_type, tag_value), ...]} 或 {concert_id: [tag_value, ...]}。
                        这里约定传入 [(tag_type, tag_value)] 以便区分权重。
    :return: (vectors, index)
        vectors: {concert_id: 稠密特征向量(list)}
        index:   {tag_value: 维度下标}
    """
    # 统一输入格式：允许传入 list[str]（无类型）或 list[tuple]
    normalized = {}
    for cid, tags in concert_tags.items():
        if tags and isinstance(tags[0], tuple):
            normalized[cid] = tags
        else:
            # 无类型信息时默认按通用标签处理（权重 1.0）
            normalized[cid] = [(None, t) for t in tags]

    # 建立词表（用 "type:value" 作为唯一特征名，避免不同维度同名冲突）
    vocab = []
    seen = set()
    for tags in normalized.values():
        for ttype, tval in tags:
            key = f"{ttype}:{tval}" if ttype else str(tval)
            if key not in seen:
                seen.add(key)
                vocab.append(key)
    index = {key: i for i, key in enumerate(vocab)}

    vectors = {}
    for cid, tags in normalized.items():
        vec = [0.0] * len(vocab)
        for ttype, tval in tags:
            key = f"{ttype}:{tval}" if ttype else str(tval)
            w = TAG_WEIGHTS.get(ttype, 1.0)
            vec[index[key]] = w  # one-hot（带权），同一标签只出现一次
        vectors[cid] = vec
    return vectors, index


def similar_concerts(vectors: dict, concert_id: int, k: int, exclude: set = None) -> list:
    """
    返回与指定演出在内容上最相似的 Top-K 演出（详情页「相似演出」用）。
    """
    exclude = exclude or set()
    base = vectors.get(concert_id)
    if not base:
        return []
    scores = {
        cid: cosine_dense(base, vec)
        for cid, vec in vectors.items()
        if cid != concert_id and cid not in exclude
    }
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:k]


def build_user_profile(interactions: dict, vectors: dict, user_id: int) -> list:
    """
    由用户交互过的演出聚合出用户画像向量（按交互分值加权）。
    """
    if not vectors:
        return []
    dim = len(next(iter(vectors.values())))
    profile = [0.0] * dim
    user_items = interactions.get(user_id, {})
    for cid, val in user_items.items():
        vec = vectors.get(cid)
        if vec:
            for i, x in enumerate(vec):
                profile[i] += x * val
    return profile


def profile_scores(profile: list, vectors: dict, exclude: set = None) -> dict:
    """
    计算用户画像与每个候选演出特征向量的余弦相似度。
    """
    exclude = exclude or set()
    if not profile:
        return {}
    return {
        cid: cosine_dense(profile, vec)
        for cid, vec in vectors.items()
        if cid not in exclude
    }
