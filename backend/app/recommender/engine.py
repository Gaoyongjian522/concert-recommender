"""
推荐引擎编排层（Engine）。

职责：把「协同过滤（ItemCF 主 + UserCF 辅）」与「内容过滤」三路召回结果，
按场景组合并用加权融合得到最终 Top-K 推荐。同时保持一个可热更新的单例，
供 FastAPI 接口在 /api/admin/retrain 后重新加载。

三路的定位（本系统的主线设计）：
- ItemCF（主召回，权重最高）：捕捉「看过 A 的人也看 B」的连带消费关系。
  这是本系统的算法核心，也是论文的主算法。
- UserCF（辅助召回）：捕捉「和你口味相似的人还在看什么」，
  能带出跨品类的意外发现，弥补 ItemCF 只看物品关系的局限。
- 内容过滤（兜底召回）：艺人/品类/城市标签匹配。
  主要用于新演出冷启动（还没有任何人交互）与新用户冷启动。

设计要点：
- fit() 接收纯 Python 数据结构（不依赖 DB），因此引擎本身可被单元测试直接驱动。
- 推荐分两阶段：召回（多路候选）→ 融合打分排序。
- 冷启动、相似演出、维度推荐作为独立场景分支，路由层按 scene 参数调用。
"""
from collections import Counter
from datetime import datetime, timedelta

from ..config import (
    DISLIKE_DECAY, DISLIKE_NEIGHBOR_TOPN, EE_EPSILON, EE_POOL,
    ITEMCF_ALPHA, ITEMCF_IUF, ITEMCF_TOPN, MMR_LAMBDA,
    NEW_ITEM_PROXY_STRENGTH, NEW_ITEM_PROXY_TOPN,
    USERCF_IIF, USERCF_TOPN, W_CONTENT, W_ITEMCF, W_USERCF,
)
from . import coldstart, content, fusion, itemcf, rerank, usercf
from .utils import cosine_dense, normalize_minmax, top_k


def build_proxy_similarity(item_sim: dict, vectors: dict, known_items: set,
                           topn: int = 5, strength: float = 0.6):
    """
    新演出属性投影（冷启动物品的处理）。

    问题：ItemCF 只依赖「共同被谁交互过」，一场新上架演出没有任何交互，
    它在 item_sim 里根本不存在，于是永远不可能被 ItemCF 召回。

    做法：用内容向量给新演出找 topn 个最相似的「老演出」（有真实共现相似度），
    再用这些老演出的相似度行加权平均，估计新演出与各物品的相似度：
        sim_proxy(i, c) ≈ Σ_d w_cd · sim(i, d) · strength
    其中 w_cd 是内容余弦相似度归一化后的权重，strength 是整体缩放，
    保证「估计值」不会盖过真实共现证据。

    注意：代理只写进 item_sim_aug（增强矩阵），原始 item_sim 保持不变，
    这样离线对比实验里的 ItemCF-经典 / ItemCF-改进 结论完全不受影响。
    一旦该演出有了真实交互，下一轮 fit 它就不再出现在代理列表里，自动退出。

    :return: (增强矩阵, {新演出 id: 代理列})，后者供调试页展示
    """
    donors = [i for i in known_items if item_sim.get(i)]
    proxy_cols = {}
    for cid, vc in vectors.items():
        if item_sim.get(cid) or not vc or not donors:
            continue
        sims = sorted(
            ((cosine_dense(vc, vectors[d]), d) for d in donors if vectors.get(d)),
            key=lambda x: (-x[0], x[1]),
        )[:topn]
        weights = [(s, d) for s, d in sims if s > 0]
        total = sum(s for s, _d in weights)
        if total <= 0:
            continue
        col = {}
        for s, d in weights:
            for i, sim_id in item_sim.get(d, {}).items():
                col[i] = col.get(i, 0.0) + (s / total) * sim_id * strength
        if col:
            proxy_cols[cid] = col

    aug = {i: dict(row) for i, row in item_sim.items()}
    for cid, col in proxy_cols.items():
        for i, s in col.items():
            if i == cid:
                continue
            row = aug.setdefault(i, {})
            row[cid] = max(row.get(cid, 0.0), s)
    return aug, proxy_cols


class RecommendationEngine:
    def fit(
        self,
        interactions: dict,
        concert_tags: dict,
        concert_meta: dict,
        user_city: dict,
    ):
        """
        :param interactions: {user_id: {concert_id: 有效分值}}（显式评分/隐式行为折算）
        :param concert_tags: {concert_id: [(tag_type, tag_value), ...]} 内容特征来源
        :param concert_meta: {concert_id: {"city","artist","category",...}} 冷启动/维度用
        :param user_city:    {user_id: 偏好城市} 冷启动同城兜底用
        """
        self.interactions = interactions
        self.concert_meta = concert_meta
        self.user_city = user_city

        # 离线预计算：两套协同过滤相似度 + 内容特征向量 + 热门度
        self.item_sim = itemcf.build_item_similarity(
            interactions, alpha=ITEMCF_ALPHA, use_iuf=ITEMCF_IUF, topn=ITEMCF_TOPN
        )
        self.user_sim = usercf.build_user_similarity(
            interactions, topn=USERCF_TOPN, use_iif=USERCF_IIF
        )
        self.vectors, _ = content.build_content_model(concert_tags)
        self.popularity = coldstart.build_popularity(interactions)
        # 新演出代理相似度：单独存一份增强矩阵，不污染离线对比用的原始 item_sim
        self.item_sim_aug, self.proxy_cols = build_proxy_similarity(
            self.item_sim, self.vectors, set(self.item_sim.keys()),
            topn=NEW_ITEM_PROXY_TOPN, strength=NEW_ITEM_PROXY_STRENGTH,
        )
        return self

    # ---------------- 三路召回 ----------------
    def _recall(self, user_id, size, exclude=None, use_proxy=False):
        """跑三路召回，返回 (itemcf 分, usercf 分, 内容分)。

        use_proxy=True 时 ItemCF 使用「含新演出代理列」的增强矩阵；
        离线对比实验永远走 False，保证主结论口径不变。
        """
        user_items = self.interactions.get(user_id, {})
        exclude = set(user_items) if exclude is None else (set(user_items) | set(exclude))
        sim = self.item_sim_aug if use_proxy else self.item_sim

        cf_item = dict(
            itemcf.recommend(sim, self.interactions, user_id, k=size, exclude_known=True)
        )
        cf_user = dict(
            usercf.recommend(self.user_sim, self.interactions, user_id, k=size, exclude_known=True)
        )
        profile = content.build_user_profile(self.interactions, self.vectors, user_id)
        ct = content.profile_scores(profile, self.vectors, exclude=exclude)
        return cf_item, cf_user, ct

    def _fuse(self, cf_item, cf_user, ct, w_itemcf=None, w_usercf=None, w_content=None):
        return fusion.fuse_multi([
            (cf_item, W_ITEMCF if w_itemcf is None else w_itemcf),
            (cf_user, W_USERCF if w_usercf is None else w_usercf),
            (ct, W_CONTENT if w_content is None else w_content),
        ])

    # ---------------- 对外推荐入口 ----------------
    def recommend(
        self,
        user_id: int,
        scene: str = "home",
        k: int = 10,
        w_itemcf: float = None,
        w_usercf: float = None,
        w_content: float = None,
        concert_id: int = None,
        options: dict = None,
        use_proxy: bool = False,
    ) -> list:
        """
        返回 [(concert_id, score), ...] 降序。
        scene ∈ {home, similar, coldstart, dimension}

        :param options: 排序层运行时选项（不落库、不改变权重与离线结论）：
            new_item_proxy / seed 等见 :param options；
            use_proxy 是独立的召回开关，供路由层在「不做排序层后处理」时也能启用投影。
        """
        user_items = self.interactions.get(user_id, {})

        # 显式冷启动场景（热门/同城页）：永远走热门 + 同城兜底
        if scene == "coldstart":
            return self._coldstart(user_id, k, user_items)

        if scene == "similar":
            return self._similar(concert_id, k, user_items, w_itemcf, w_content)

        if scene == "dimension":
            # 有历史 → 按偏好城市/艺人召回；无历史 → 城市逛逛视图（与热门页刻意不同）
            return self._dimension(user_id, k, user_items) if user_items else self._dimension_cold(user_id, k)

        # 默认 home：
        # 有历史 → ItemCF + UserCF + 内容 三路融合
        # 无历史 → 多样化「发现流」，跨类型/城市均衡精选，避免与热门页雷同
        if user_items:
            opts = options or {}
            cf_item, cf_user, ct = self._recall(
                user_id, size=max(k * 4, 40),
                use_proxy=bool(opts.get("new_item_proxy", use_proxy)),
            )
            fused = self._fuse(cf_item, cf_user, ct, w_itemcf, w_usercf, w_content)
            if not opts:
                # 无运行时选项：与原有逻辑逐字一致，离线对比实验走这条路径
                return top_k(fused, k)
            return self._postprocess(top_k(fused, max(k * 4, 40)), k, opts)
        return self._discover(user_id, k)

    def _postprocess(self, ranked: list, k: int, opts: dict) -> list:
        """排序层流水线：反馈过滤 → MMR 重排 → EE 探索，全部按开关可选。"""
        original = list(ranked)
        ranked = rerank.apply_feedback(
            original, excluded=opts.get("excluded"), penalties=opts.get("penalties")
        )
        # 保留重排前的完整候选，供 EE 探索长尾（MMR 之后 ranked 只剩 K 条）
        pool_ranked = list(ranked)
        # 保底：负反馈 + 曝光去重后候选不足 K 条时，按原顺序补回被排除项，
        # 绝不把空列表或半页结果丢给前端（与偏好引导的宽松策略一致）。
        if len(ranked) < k:
            used = {cid for cid, _ in ranked}
            for cid, s in original:
                if cid not in used:
                    ranked.append((cid, s))
                    used.add(cid)
                    if len(ranked) >= k:
                        break
        ranked = sorted(ranked, key=lambda kv: (-kv[1], kv[0]))
        if opts.get("mmr"):
            ranked = rerank.mmr_rerank(
                ranked, self.vectors,
                lam=float(opts.get("mmr_lambda", MMR_LAMBDA)), k=k,
                meta=self.concert_meta,
            )
        else:
            ranked = ranked[:k]
        if opts.get("ee"):
            ranked = rerank.epsilon_greedy(
                ranked, self.popularity,
                eps=float(opts.get("ee_epsilon", EE_EPSILON)),
                k=k, pool=max(EE_POOL, k * 4),
                seed=int(opts.get("seed", 20261110)),
                tail=pool_ranked,
            )
        return ranked[:k]

    def feedback_options(self, db, user_id: int) -> dict:
        """
        从数据库组装「负反馈 + 曝光去重」的排除项与衰减项。

        由路由层调用后并入 options，这样引擎本体仍不依赖 ORM，
        离线评估可以完全脱离数据库运行。
        """
        from ..config import EXPOSURE_DEDUP_DAYS, EXPOSURE_DEDUP_MIN_COUNT, NEGATIVE_BEHAVIORS
        from ..models import Behavior, Exposure, Rating

        # 明确点过「不感兴趣」的演出，永久排除
        disliked = {
            b.concert_id for b in db.query(Behavior).filter(
                Behavior.user_id == user_id,
                Behavior.behavior_type.in_(sorted(NEGATIVE_BEHAVIORS)),
            ).all()
        }
        excluded = set(disliked)

        # 曝光达到阈值且从未产生正向行为（点击/收藏/购票/评分）的演出不再重复推。
        # 用「次数阈值」而非「曝光即排除」，是为了避免刷新一次页面推荐就全部换掉。
        from sqlalchemy import func

        cutoff = datetime.now() - timedelta(days=EXPOSURE_DEDUP_DAYS)
        exp_rows = db.query(Exposure.concert_id, func.count(Exposure.id)).filter(
            Exposure.user_id == user_id, Exposure.created_at >= cutoff,
        ).group_by(Exposure.concert_id).all()
        positive = {
            r.concert_id for r in db.query(Rating).filter(Rating.user_id == user_id).all()
        }
        positive |= {
            b.concert_id for b in db.query(Behavior).filter(
                Behavior.user_id == user_id,
                Behavior.behavior_type.notin_(sorted(NEGATIVE_BEHAVIORS)),
            ).all()
        }
        excluded |= {
            cid for cid, cnt in exp_rows
            if cnt >= EXPOSURE_DEDUP_MIN_COUNT and cid not in positive
        }

        penalties = rerank.build_dislike_penalties(
            disliked, self.item_sim,
            decay=DISLIKE_DECAY, topn=DISLIKE_NEIGHBOR_TOPN,
        )
        return {"excluded": excluded, "penalties": penalties, "disliked": disliked}

    # ---------------- 可解释推荐（Explainable Recommendation） ----------------
    def explain(self, user_id: int, k: int = 10,
                w_itemcf: float = None, w_usercf: float = None, w_content: float = None) -> list:
        """
        在给出推荐的同时，给出「为什么推荐它」的归因。

        返回 [{concert_id, score, cf_item, cf_user, content, sources, tags, kind}, ...]
        - 三路贡献占比各自归一到 0~1，三者相加为 1
        - sources：触发这条推荐的「依据」——
          * 协同过滤依据：用户历史中与该演出物品相似度最高的 1~2 场
          * 群体依据：最相似的邻居用户也看过（UserCF 证据）
        - tags：与目标演出最匹配的内容标签（内容过滤的依据）
        - kind：主导因素 itemcf / usercf / content / both
        """
        user_items = self.interactions.get(user_id, {})
        if not user_items:
            return []

        cf_item, cf_user, ct = self._recall(user_id, size=max(k * 4, 40))
        fused = self._fuse(cf_item, cf_user, ct, w_itemcf, w_usercf, w_content)
        top = top_k(fused, k)

        w_i = W_ITEMCF if w_itemcf is None else w_itemcf
        w_u = W_USERCF if w_usercf is None else w_usercf
        w_c = W_CONTENT if w_content is None else w_content
        ni, nu, nc = normalize_minmax(cf_item), normalize_minmax(cf_user), normalize_minmax(ct)

        out = []
        for cid, score in top:
            c_i = w_i * ni.get(cid, 0.0)
            c_u = w_u * nu.get(cid, 0.0)
            c_c = w_c * nc.get(cid, 0.0)
            total = c_i + c_u + c_c
            if total <= 0:
                continue
            r_i, r_u, r_c = c_i / total, c_u / total, c_c / total

            # 证据 1：用户历史中与该演出最相似的几场（ItemCF 近邻证据）
            sims = sorted(
                ((self.item_sim.get(h, {}).get(cid, 0.0), h) for h in user_items),
                key=lambda x: (-x[0], x[1]),
            )[:2]
            sources = [
                {
                    "concert_id": h,
                    "title": self.concert_meta.get(h, {}).get("title", ""),
                    "sim": round(s, 4),
                }
                for s, h in sims if s > 0
            ]

            # 证据 2：最相似的邻居用户也看过（UserCF 证据）
            peers = 0
            for other, _sim in sorted(self.user_sim.get(user_id, {}).items(), key=lambda kv: -kv[1])[:10]:
                if cid in self.interactions.get(other, {}):
                    peers += 1

            meta = self.concert_meta.get(cid, {})
            tags = [meta.get("artist", ""), meta.get("category", ""), meta.get("city", "")]
            tags = [t for t in tags if t]

            kind = _dominant(r_i, r_u, r_c)
            out.append({
                "concert_id": cid,
                "score": round(score, 4),
                "cf_item": round(r_i, 4),
                "cf_user": round(r_u, 4),
                "content": round(r_c, 4),
                "cf": round(r_i + r_u, 4),          # 兼容旧前端：协同过滤总占比
                "sources": sources,
                "peers": peers,
                "tags": tags,
                "kind": kind,
            })
        return out

    # ---------------- 各场景实现 ----------------
    def _coldstart(self, user_id, k, user_items):
        exclude = set(user_items)
        items = []
        city = self.user_city.get(user_id, "")
        if city:
            items += coldstart.same_city_candidates(
                self.concert_meta, self.popularity, city, k, exclude
            )
        items += coldstart.top_popular(self.popularity, k, exclude)
        # 去重并保持顺序
        seen, res = set(), []
        for cid, score in items:
            if cid not in seen:
                seen.add(cid)
                res.append((cid, score))
        return res[:k]

    def _similar(self, concert_id, k, user_items, w_itemcf=None, w_content=None):
        """详情页「相似演出」：物品协同过滤邻居为主，内容相似度补位。"""
        exclude = set(user_items) | {concert_id}
        cf = dict(itemcf.similar_items(self.item_sim, concert_id, k * 2, exclude))
        ct = dict(content.similar_concerts(self.vectors, concert_id, k * 2, exclude))
        fused = fusion.fuse_multi([
            (cf, 0.7 if w_itemcf is None else w_itemcf),
            (ct, 0.3 if w_content is None else w_content),
        ])
        return top_k(fused, k)

    def _dimension(self, user_id, k, user_items):
        """维度推荐：依据用户交互历史中最偏好的城市/艺人召回匹配演出。"""
        city_c, artist_c = Counter(), Counter()
        for cid in user_items:
            m = self.concert_meta.get(cid, {})
            if m.get("city"):
                city_c[m["city"]] += 1
            if m.get("artist"):
                artist_c[m["artist"]] += 1
        pref_city = city_c.most_common(1)[0][0] if city_c else ""
        pref_artist = artist_c.most_common(1)[0][0] if artist_c else ""

        exclude = set(user_items)
        scores = {}
        for cid, m in self.concert_meta.items():
            if cid in exclude:
                continue
            s = 0.0
            if pref_city and m.get("city") == pref_city:
                s += 2.0
            if pref_artist and m.get("artist") == pref_artist:
                s += 3.0
            if s > 0:
                # 命中维度得分 + 轻微热门度偏置，热门且匹配的优先
                scores[cid] = s + self.popularity.get(cid, 0.0) * 0.01
        return top_k(scores, k)

    def _discover(self, user_id, k):
        """
        新人「发现流」（无历史用户的首页）：跨类型/城市均衡精选，而非纯热门榜。
        做法：把演出按类型分组，每类轮流取当前人气最高的若干场，最后整体按人气排序，
        保证列表在类型上多样，与「热门/同城」页形成明显差异。
        """
        by_cat = {}
        for cid, m in self.concert_meta.items():
            by_cat.setdefault(m.get("category", ""), []).append(cid)
        # 每类内部按人气降序
        ranked = {
            c: sorted(ids, key=lambda x: -self.popularity.get(x, 0.0))
            for c, ids in by_cat.items()
        }
        cats = list(ranked.keys())
        ptr = {c: 0 for c in cats}
        picked = []
        guard = 0
        while len(picked) < k and guard < k * len(cats) + 5:
            guard += 1
            advanced = False
            for c in cats:
                if len(picked) >= k:
                    break
                if ptr[c] < len(ranked[c]):
                    picked.append(ranked[c][ptr[c]])
                    ptr[c] += 1
                    advanced = True
            if not advanced:
                break
        # 保持「按类型轮转」的顺序（演唱会/Livehouse/音乐节交替），
        # 让发现流在视觉与排序上都与纯人气热门榜明显不同。
        return [(cid, float(self.popularity.get(cid, 0.0))) for cid in picked[:k]]

    def _dimension_cold(self, user_id, k):
        """
        无历史用户的「懂你」页：按城市聚合的逛逛视图。
        - 若用户设置了常看城市 → 优先展示该城市的演出；
        - 否则 → 各城市最具人气的代表演出，形成「城市巡礼」式列表，与热门榜区分。
        """
        city = self.user_city.get(user_id, "")
        if city:
            cands = [
                (cid, float(self.popularity.get(cid, 0.0)))
                for cid, m in self.concert_meta.items()
                if m.get("city") == city
            ]
            cands.sort(key=lambda x: -x[1])
            return cands[:k]
        by_city = {}
        for cid, m in self.concert_meta.items():
            by_city.setdefault(m.get("city", ""), []).append(cid)
        picked = []
        # 演出数量多的城市优先，每城取人气最高的 2 场作为代表
        for city_name, ids in sorted(by_city.items(), key=lambda kv: -len(kv[1])):
            top = sorted(ids, key=lambda x: -self.popularity.get(x, 0.0))[:2]
            picked.extend(top)
            if len(picked) >= k:
                break
        return [(cid, float(self.popularity.get(cid, 0.0))) for cid in picked[:k]]


def _dominant(r_item, r_user, r_content) -> str:
    """判断三路中谁是主导因素（超过次高者 35% 才算显著主导）。"""
    parts = [("itemcf", r_item), ("usercf", r_user), ("content", r_content)]
    parts.sort(key=lambda x: -x[1])
    if parts[0][1] <= 0:
        return "none"
    if parts[0][1] >= parts[1][1] * 1.35:
        return parts[0][0]
    return "both"


# ---------------- 单例与从数据库加载 ----------------
engine = RecommendationEngine()


def build_interactions_from_db(db, decay_lambda: float = None):
    """
    从数据库读取评分与行为，合成协同过滤交互矩阵。

    规则：
    1. 有显式评分则用评分(1~5)；否则按行为类型权重累加（click=1/favorite=3/buy=4）；
    2. 若启用时间衰减（decay_lambda > 0），行为分值再乘 exp(-λ·距今天数)，
       让「三个月前随手点过」的权重低于「昨天刚收藏」。

    :return: (interactions, times)  times 记录每位用户对每场演出的最后交互时间，
             供离线评估做「按时间留出」划分使用。
    """
    from ..config import BEHAVIOR_WEIGHT, NEGATIVE_BEHAVIORS, TIME_DECAY_LAMBDA
    from ..models import Behavior, Rating

    lam = TIME_DECAY_LAMBDA if decay_lambda is None else decay_lambda
    now = datetime.now()

    interactions: dict = {}
    times: dict = {}
    for r in db.query(Rating).all():
        interactions.setdefault(r.user_id, {})[r.concert_id] = float(r.score)
        times.setdefault(r.user_id, {})[r.concert_id] = r.created_at
    for b in db.query(Behavior).all():
        # 负反馈（dislike）不是「喜欢」，绝不能变成交互矩阵里的正分值，
        # 否则会把用户明确拒绝的演出当成偏好，越推越错。
        if b.behavior_type in NEGATIVE_BEHAVIORS:
            continue
        u, c = b.user_id, b.concert_id
        w = BEHAVIOR_WEIGHT.get(b.behavior_type, 1.0)
        if lam > 0 and b.created_at:
            days = max(0.0, (now - b.created_at).total_seconds() / 86400.0)
            w *= pow(2.718281828, -lam * days)
        cur = interactions.setdefault(u, {}).get(c, 0.0)
        if cur == 0.0:  # 无显式评分才累计隐式行为
            interactions[u][c] = w
        if c not in times.setdefault(u, {}):
            times[u][c] = b.created_at
    return interactions, times


def build_tags_and_meta_from_db(db):
    """从演出表抽取内容标签与元数据。"""
    from ..models import Concert

    concert_tags, concert_meta = {}, {}
    for c in db.query(Concert).filter(Concert.status == "active",
                                        Concert.start_time > datetime.now()).all():
        concert_tags[c.id] = [
            ("artist", c.artist),
            ("city", c.city),
            ("category", c.category),
            ("price_tier", c.price_tier),
        ]
        concert_meta[c.id] = {
            "title": c.title,  # 归因文案需要显示「因为你喜欢过 XXX」
            "city": c.city,
            "artist": c.artist,
            "category": c.category,
            "price_tier": c.price_tier,
        }
    return concert_tags, concert_meta


def reload(db):
    """重新训练引擎：从 DB 读取全部数据并 fit。供 /api/admin/retrain 调用。"""
    interactions, _times = build_interactions_from_db(db)
    concert_tags, concert_meta = build_tags_and_meta_from_db(db)

    # 一致性兜底：只保留「当前仍在售」演出的交互记录。
    # 演出会被定期下架/清理，若交互矩阵里残留已不存在的 concert_id，
    # ItemCF 的相似度会被这些「幽灵物品」污染，推荐结果也会指向查不到的演出。
    interactions = {
        u: {c: v for c, v in items.items() if c in concert_meta}
        for u, items in interactions.items()
    }
    interactions = {u: items for u, items in interactions.items() if items}

    # 用户偏好城市
    from ..models import User
    user_city = {u.id: u.city for u in db.query(User).all()}
    engine.fit(interactions, concert_tags, concert_meta, user_city)

    # 记录本次训练对应的数据指纹，避免下一次请求重复重建
    global _LAST_FP, _FP_TS
    try:
        import time as _time
        _LAST_FP = data_fingerprint(db)
        _FP_TS = _time.time()
    except Exception:  # 指纹失败不影响引擎本身
        pass
    return engine


# ---------------- 数据变更自动感知 ----------------
# 引擎是内存单例：数据被重新导入（增删演出、清空重建 id）后，若一直沿用旧实例，
# 推荐结果会指向已不存在的演出而变成空列表。这里用一组「轻量指纹」判断数据是否变化：
# 演出条数/最大 id/未结束场次数/最晚开场时间，以及行为、评分的条数。
# 只在变化时才重建，避免每次请求都重算相似度矩阵。
_LAST_FP = None
_FP_TS = 0.0
_FP_TTL = 3.0  # 指纹缓存 3 秒，防止高频请求反复做 count 查询


def data_fingerprint(db):
    """
    生成数据指纹：(演出数, 最大演出id, 未结束场次数, 最晚开场时间, 行为数, 评分数)。

    其中「未结束场次数」专门用于捕捉「随时间推移自然结束」这种没有写库的变化：
    一场演出到点下架后，条数与 id 都不变，但可推荐池少了一场，必须重建索引。
    """
    from sqlalchemy import func

    from ..models import Behavior, Concert, Rating

    n_concert, max_id, max_start = db.query(
        func.count(Concert.id), func.max(Concert.id), func.max(Concert.start_time)
    ).one()
    n_live = db.query(func.count(Concert.id)).filter(
        Concert.start_time > datetime.now()
    ).scalar() or 0
    n_behavior = db.query(func.count(Behavior.id)).scalar() or 0
    n_rating = db.query(func.count(Rating.id)).scalar() or 0
    return (n_concert, max_id, n_live, str(max_start), n_behavior, n_rating)


def ensure_fresh(db, ttl: float = None) -> bool:
    """
    保证引擎与数据库一致：数据指纹变化或引擎从未加载时重建。

    :return: True 表示本次触发了重建
    """
    global _LAST_FP, _FP_TS
    import time as _time

    ttl = _FP_TTL if ttl is None else ttl
    now = _time.time()
    # 指纹有缓存：短期内直接认为没变化，省掉 count 查询开销
    if _LAST_FP is not None and (now - _FP_TS) < ttl and getattr(engine, "interactions", None):
        return False

    fp = data_fingerprint(db)
    _FP_TS = now
    if fp == _LAST_FP and getattr(engine, "interactions", None):
        return False

    _LAST_FP = fp
    reload(db)
    return True
