"""
TF-IDF 文本表示与语义检索（纯 Python 手写，不依赖 jieba / numpy / sklearn）。

为什么自己写：
- 毕业设计需要能逐行讲清原理（分词 → 词频 → 逆文档频率 → 向量余弦）；
- 避免引入体积庞大的第三方依赖，环境更干净。

中文分词策略（无词典方案）：
- 英文与数字按「词」切分（连续字母/数字串）；
- 中文按「字」切分，并额外生成相邻二元组（bigram）。
  例："孟京辉话剧" -> ["孟","京","辉","话","剧","孟京","京辉","话剧"]。
  bigram 让「话剧」「摇滚」这类复合词能被完整命中，弥补无词典分词的不足。

TF-IDF：
- TF(t,d)  = 词 t 在文档 d 中的出现次数 / d 的总词数（消除长文档优势）
- IDF(t)   = log((N + 1) / (DF(t) + 1)) + 1（平滑，避免除零与负值）
- 权重 w   = TF × IDF

检索：查询串做同样分词与加权，与文档向量求余弦相似度，取 Top-K。
"""
import math
import re
from collections import Counter

# 连续的数字/字母视为一个英文词；其余逐字符处理
_TOKEN_RE = re.compile(r"[a-z0-9]+")

# 常见无意义单字，降低噪声（中文停用字，仅用于单字 gram）
STOP_CHARS = set("的了是在和与及为对很都要会有就也还吧呢啊哦呀啦嘛")


# ---------------- 分词 ----------------
def tokenize(text: str) -> list:
    """中英文混合分词：英文按词，中文按单字 + 相邻二元组。"""
    s = (text or "").lower()
    tokens = []
    # 英文 / 数字：直接按词提取
    for m in _TOKEN_RE.findall(s):
        if len(m) >= 2:  # 过短的单字母/数字噪声大
            tokens.append(m)
    # 中文：逐字 + bigram
    chars = [ch for ch in s if "\u4e00" <= ch <= "\u9fff"]
    for ch in chars:
        if ch not in STOP_CHARS:
            tokens.append(ch)
    for i in range(len(chars) - 1):
        a, b = chars[i], chars[i + 1]
        if a not in STOP_CHARS and b not in STOP_CHARS:
            tokens.append(a + b)
    return tokens


# ---------------- TF-IDF 索引 ----------------
class TfidfIndex:
    """
    稀疏向量（dict）实现的 TF-IDF 索引。
    向量维度 = 全库词表大小，但每行只存非零项，1000 篇文档的检索仍在毫秒级。
    """

    def __init__(self):
        self.docs: dict = {}          # {doc_id: [tokens]}
        self.vectors: dict = {}       # {doc_id: {term: weight}}
        self.idf: dict = {}           # {term: idf}
        self.norms: dict = {}         # {doc_id: 向量模长}（余弦分母可预计算）

    def fit(self, documents: dict):
        """
        :param documents: {doc_id: 文本}
        """
        self.docs = {did: tokenize(t) for did, t in documents.items()}
        n_docs = max(1, len(self.docs))

        # 1) 词频 TF
        tf_list = {}
        df = Counter()
        for did, tokens in self.docs.items():
            cnt = Counter(tokens)
            total = sum(cnt.values()) or 1
            tf_list[did] = {t: c / total for t, c in cnt.items()}
            df.update(cnt.keys())

        # 2) 逆文档频率 IDF
        self.idf = {t: math.log((n_docs + 1) / (d + 1)) + 1.0 for t, d in df.items()}

        # 3) 加权得到向量，并预计算模长
        self.vectors, self.norms = {}, {}
        for did, tf in tf_list.items():
            vec = {t: v * self.idf.get(t, 0.0) for t, v in tf.items()}
            self.vectors[did] = vec
            self.norms[did] = math.sqrt(sum(w * w for w in vec.values())) or 1.0
        return self

    def _query_vector(self, query: str) -> dict:
        """查询串 -> TF-IDF 向量（与文档同样的加权方式）。"""
        tokens = tokenize(query)
        if not tokens:
            return {}
        cnt = Counter(tokens)
        total = sum(cnt.values()) or 1
        return {t: (c / total) * self.idf.get(t, 0.0) for t, c in cnt.items()}

    def search(self, query: str, k: int = 20, min_score: float = 0.0) -> list:
        """
        语义检索：返回 [(doc_id, similarity), ...] 降序，similarity ∈ [0,1]。
        """
        qv = self._query_vector(query)
        if not qv:
            return []
        qnorm = math.sqrt(sum(w * w for w in qv.values())) or 1.0
        scores = []
        for did, vec in self.vectors.items():
            # 余弦相似度 = (q·d) / (|q|·|d|)，只在较短的向量上遍历以省时间
            if len(qv) > len(vec):
                dot = sum(w * vec.get(t, 0.0) for t, w in vec.items())
            else:
                dot = sum(w * vec.get(t, 0.0) for t, w in qv.items())
            sim = dot / (qnorm * self.norms.get(did, 1.0))
            if sim >= min_score:
                scores.append((did, sim))
        scores.sort(key=lambda kv: (-kv[1], kv[0]))
        return scores[:k]

    def explain_terms(self, query: str, doc_id: int, top: int = 3) -> list:
        """命中词归因：查询里哪些词对这篇文档的得分贡献最大（可解释检索）。"""
        qv = self._query_vector(query)
        vec = self.vectors.get(doc_id, {})
        contrib = [(t, w * vec.get(t, 0.0)) for t, w in qv.items() if vec.get(t, 0.0) > 0]
        contrib.sort(key=lambda x: -x[1])
        return [t for t, _ in contrib[:top]]


def build_index(documents: dict) -> TfidfIndex:
    return TfidfIndex().fit(documents)
