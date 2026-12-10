"""
隐语义模型离线对照：隐式 ALS + BPR-MF。

定位（重要）：
- 这两个模型**只用于离线评估的横向对比**，不接入线上三路融合、不改变
  W_ITEMCF / W_USERCF / W_CONTENT，也不落库。理由是论文需要回答
  「邻域法（ItemCF/UserCF）与隐语义法在同一份数据上谁更好」，
  而不是把已调好的主链路推倒重来。
- 与项目其余算法一致，**纯 Python 实现、零第三方依赖**，便于答辩逐行讲解。

【隐式 ALS】Hu 等人的 implicit feedback ALS：
    c_ui = 1 + α·r_ui      （置信度：交互越强越确信用户喜欢）
    p_ui = 1[r_ui > 0]      （二值偏好）
    交替最小化  Σ c_ui(p_ui - x_uᵀy_i)² + λ(‖X‖² + ‖Y‖²)
    闭式解  x_u = (YᵀC_uY + λI)⁻¹ YᵀC_up_u
    注：YᵀC_uY = Σ_all_i y_i y_iᵀ + Σ_pos (c_ui-1) y_i y_iᵀ，
    前者是全局 Gram 矩阵（每轮只算一次），故不必真的求逆。
    这里用「逐坐标下降」解 F×F 线性方程组，避免引入 numpy 或手写矩阵求逆。

【BPR-MF】贝叶斯个性化排序：
    对每个 (u, 正样本 i, 未交互负样本 j) 三元组最大化 x_uᵀ(y_i - y_j)，
    SGD 更新 x_u、y_i、y_j。它直接优化「排序」而非评分误差，
    与 NDCG@K / HR@K 这类排序指标口径一致。
"""
import math
import random

from .utils import top_k


def _build_index(interactions: dict):
    """把稀疏交互字典映射成连续下标，并建立正向样本倒排表。"""
    user_ids = sorted(interactions.keys())
    item_ids = sorted({i for items in interactions.values() for i in items})
    u2i = {u: idx for idx, u in enumerate(user_ids)}
    i2i = {it: idx for idx, it in enumerate(item_ids)}

    pos_by_user, pos_by_item = {}, {}
    for u, items in interactions.items():
        ui = u2i[u]
        for it, r in items.items():
            ii = i2i[it]
            pos_by_user.setdefault(ui, {})[ii] = float(r)
            pos_by_item.setdefault(ii, {})[ui] = float(r)
    return user_ids, item_ids, u2i, i2i, pos_by_user, pos_by_item


def _gram(matrix):
    """计算 F×F 的 Gram 矩阵 Σ v vᵀ（对称，ALS 每轮的公共部分）。"""
    f = len(matrix[0]) if matrix else 0
    g = [[0.0] * f for _ in range(f)]
    for v in matrix:
        for a in range(f):
            va = v[a]
            if va == 0.0:
                continue
            row = g[a]
            for b in range(a, f):
                row[b] += va * v[b]
    # 对称补全：上面只填了上三角
    for a in range(f):
        for b in range(a + 1, f):
            g[b][a] = g[a][b]
    return g


def _solve_coordinate(A, b, x0, passes: int = 2):
    """用逐坐标下降解 A x = b；A 为对称正定（带 λ 正则），2 轮已足够收敛。"""
    f = len(b)
    x = list(x0)
    for _ in range(passes):
        for a in range(f):
            row = A[a]
            s = b[a] - sum(row[c] * x[c] for c in range(f) if c != a)
            diag = row[a]
            x[a] = s / diag if diag > 1e-12 else 0.0
    return x


class LatentFactorModel:
    """统一的隐语义模型接口：fit() 之后可直接 recommend(user_id, k)。"""

    def __init__(self, method: str = "als", factors: int = 32, seed: int = 20261110,
                 alpha: float = 10.0, reg: float = 0.01, iters: int = 15,
                 lr: float = 0.05):
        """
        :param method: "als" 隐式交替最小二乘 / "bpr" 贝叶斯个性化排序
        :param factors: 隐因子维度 F（论文里可解释为潜在的「曲风/城市/价位」口味维度）
        :param alpha: ALS 的隐式置信度系数 c = 1 + α·r
        :param reg: L2 正则；iters 为 ALS 交替轮数 / BPR 的 epoch 数
        """
        self.method = method
        self.f = factors
        self.rng = random.Random(seed)
        self.alpha, self.reg, self.iters, self.lr = alpha, reg, iters, lr
        self.X = self.Y = None
        self.user_ids = self.item_ids = []
        self.u2i = self.i2i = {}
        self.pos_by_user = {}

    def fit(self, interactions: dict):
        """训练隐因子矩阵 X（用户）与 Y（演出）。"""
        (self.user_ids, self.item_ids, self.u2i, self.i2i,
         self.pos_by_user, self.pos_by_item) = _build_index(interactions)
        m, n, f = len(self.user_ids), len(self.item_ids), self.f
        if m == 0 or n == 0:
            return self
        # 固定种子的小随机初始化，保证多次运行评估结果完全一致
        self.X = [[self.rng.uniform(-0.05, 0.05) for _ in range(f)] for _ in range(m)]
        self.Y = [[self.rng.uniform(-0.05, 0.05) for _ in range(f)] for _ in range(n)]
        if self.method == "als":
            self._fit_als()
        else:
            self._fit_bpr()
        return self

    def _fit_als(self):
        """交替更新：固定 Y 解所有 x_u，再固定 X 解所有 y_i，重复 iters 轮。"""
        f, reg, alpha = self.f, self.reg, self.alpha
        for _ in range(self.iters):
            # ------- 用户步：A_u = YᵀC_uY + λI，b_u = YᵀC_up_u -------
            gram_y = _gram(self.Y)
            for ui in range(len(self.user_ids)):
                pos = self.pos_by_user.get(ui, {})
                if not pos:
                    continue
                A = [row[:] for row in gram_y]
                for a in range(f):
                    A[a][a] += reg
                b = [0.0] * f
                for ii, r in pos.items():
                    yi = self.Y[ii]
                    # 交互分值混合了显式评分(1~5)与行为折算(1/3/4)，量纲不一致。
                    # 隐式 ALS 只取「是否交互」这一二值信号，置信度固定 c=1+α，
                    # 避免大分值把 Gram 矩阵放大到病态，训练结果更稳定。
                    extra = alpha                 # c_ui - 1
                    total = 1.0 + extra           # c_ui
                    for a in range(f):
                        if yi[a] == 0.0:
                            continue
                        b[a] += total * yi[a]    # p_ui = 1，仅在正样本上累加
                        row = A[a]
                        for c in range(f):
                            row[c] += extra * yi[a] * yi[c]
                self.X[ui] = _solve_coordinate(A, b, self.X[ui])

            # ------- 演出步：对称地固定 X 解 y_i -------
            gram_x = _gram(self.X)
            for ii in range(len(self.item_ids)):
                pos = self.pos_by_item.get(ii, {})
                if not pos:
                    continue
                A = [row[:] for row in gram_x]
                for a in range(f):
                    A[a][a] += reg
                b = [0.0] * f
                for ui, r in pos.items():
                    xu = self.X[ui]
                    # 同用户步：置信度同样固定为 1+α，避免评分量纲污染
                    extra = alpha
                    total = 1.0 + extra
                    for a in range(f):
                        if xu[a] == 0.0:
                            continue
                        b[a] += total * xu[a]
                        row = A[a]
                        for c in range(f):
                            row[c] += extra * xu[a] * xu[c]
                self.Y[ii] = _solve_coordinate(A, b, self.Y[ii])

    def _fit_bpr(self):
        """BPR 配对排序 SGD：正样本得分应高于随机未交互的负样本。"""
        f, lr, reg = self.f, self.lr, self.reg
        pairs = [(ui, ii) for ui, pos in self.pos_by_user.items() for ii in pos]
        n_items = len(self.item_ids)
        for _ in range(self.iters):
            self.rng.shuffle(pairs)
            for ui, ii in pairs:
                known = self.pos_by_user.get(ui, {})
                # 负采样：最多试 20 次找一个用户确实没交互过的演出
                ji = self.rng.randrange(n_items)
                for _try in range(20):
                    if ji not in known:
                        break
                    ji = self.rng.randrange(n_items)
                if ji in known:
                    continue
                xu, yi, yj = self.X[ui], self.Y[ii], self.Y[ji]
                diff = sum(xu[a] * (yi[a] - yj[a]) for a in range(f))
                # sigmoid(-x̂)，数值稳定写法，避免 exp 溢出
                z = 1.0 / (1.0 + math.exp(min(60.0, max(-60.0, diff))))
                old_x = xu[:]
                for a in range(f):
                    gap = yi[a] - yj[a]
                    yi[a] += lr * (z * old_x[a] - reg * yi[a])
                    yj[a] += lr * (-z * old_x[a] - reg * yj[a])
                    xu[a] += lr * (z * gap - reg * old_x[a])

    def score(self, user_id, item_id) -> float:
        """预测用户 u 对演出 i 的偏好 = x_uᵀ y_i。未收录的用户/演出返回 None。"""
        if self.X is None or self.Y is None:
            return None
        ui, ii = self.u2i.get(user_id), self.i2i.get(item_id)
        if ui is None or ii is None:
            return None
        return sum(a * b for a, b in zip(self.X[ui], self.Y[ii]))

    def recommend(self, user_id, k: int = 10, exclude_known: bool = True) -> list:
        """返回 [(concert_id, score), ...]，仅包含训练集中出现过的演出。"""
        ui = self.u2i.get(user_id)
        if ui is None:
            return []
        known = set(self.pos_by_user.get(ui, {}).keys()) if exclude_known else set()
        scores = {
            self.item_ids[ii]: sum(a * b for a, b in zip(self.X[ui], self.Y[ii]))
            for ii in range(len(self.item_ids))
            if ii not in known
        }
        return top_k(scores, k)


def build_als(interactions: dict, **kw) -> LatentFactorModel:
    """便捷构造：隐式 ALS，参数由 config.MF_* 传入。"""
    return LatentFactorModel(method="als", **kw).fit(interactions)


def build_bpr(interactions: dict, **kw) -> LatentFactorModel:
    """便捷构造：BPR-MF，参数由 config.MF_* 传入。"""
    return LatentFactorModel(method="bpr", **kw).fit(interactions)
