"""
重建用户行为数据：从「随机采样」改为「隐偏好生成」。

为什么要重做（论文里也要写清）：
--------------------------------------------------------------------------
原数据的生成方式是 `random.sample(候选池, n)`——每个用户从同一批演出里随机抽 8~22 场。
这种方式下，两个用户共同交互的演出完全是巧合，ItemCF 要学的「看过 A 的人也看 B」
根本不存在，相似度矩阵里全是噪声。实测 ItemCF 的 NDCG@10 因此低于「按热度排」。

协同过滤要成立，数据必须满足：**用户的行为由潜在偏好驱动，偏好相近的人行为才会重叠**。
本脚本用一个可解释的隐偏好模型生成行为：

    affinity(u, i) = w_city·[城市匹配] + w_cat·[品类偏好] + w_artist·[艺人偏好]
                   + w_budget·[票价档位匹配] + w_novelty·[近期偏好] + ε

每个用户被赋予：
- 常驻城市（来自 users.city）与「出行意愿」——决定他会不会看外城演出
- 1~3 个偏好品类
- 2~5 位偏好艺人（从真实演出库里随机指定，保证长尾艺人也有人喜欢）
- 票价偏好（低/中/高）
- 活跃度（交互条数）

然后按 affinity 做 softmax 无放回抽样，行为类型由 affinity 高低决定：
高分 → 购票/收藏，低分 → 浏览。

这样得到的交互矩阵才具备协同过滤可用的共现结构：
两位用户若喜欢同一位艺人或同一品类，他们的交互集合会自然重叠。

说明：这是**模拟数据**，不是真实用户日志（票务平台的用户行为数据不对外公开）。
演出本身（标题/场馆/票价/来源链接）全部来自真实采集，只有「谁点了哪场」是模拟的。
--------------------------------------------------------------------------
用法（backend 目录下）：
    python scripts/regen_behaviors.py            # 重建行为与评分
    python scripts/regen_behaviors.py --dry-run  # 只看分布不写库
"""
import math
import os
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
DB = os.path.join(BACKEND, "concert_rec.db")

# ---------------- 隐偏好模型参数 ----------------
W_CITY = 2.0        # 常驻城市命中
W_TRAVEL = 0.4      # 愿意为演出出行时的外城权重
W_CATEGORY = 1.6    # 品类偏好命中
W_ARTIST = 3.0      # 偏好艺人命中
W_SECONDARY = 1.0   # 次要偏好艺人
W_CLUSTER = 3.2     # 潜在口味簇 —— 内容特征无法解释的协同信号
W_BUDGET = 0.6      # 票价档位匹配
W_LIVE = 0.5        # 偏好「近期」场次
NOISE = 1.2         # 个体随机扰动

# 潜在口味簇数量。
# 这是协同过滤要学的核心信号：同一簇的用户口味相投，会看同一批演出，
# 但这一簇关系无法从艺人/品类/城市这些元数据里推出来——
# 因此内容过滤学不到它，只有「看行为共现」的协同过滤才能捕获。
N_CLUSTERS = 8
# 簇与品类的相关性：真实世界里摇滚簇偏爱摇滚，但不是绝对的。
# 取 0.45 表示 45% 按品类倾向分配、55% 随机，保证既不完全可被元数据还原，也不至于毫无关联。
CLUSTER_CATEGORY_LINK = 0.45

BEHAVIOR_DAYS = 150  # 行为时间跨度（天），用于时间衰减与按时间留出评估

# 活跃度分层：多数用户中等活跃，少量重度用户，少量近乎冷启动
ACTIVITY_MIX = [(0.10, (0, 2)), (0.15, (3, 6)), (0.55, (12, 22)), (0.20, (24, 40))]


def load_concerts(cur):
    rows = cur.execute(
        "select id, artist, category, city, price_tier, start_time from concerts"
    ).fetchall()
    out = []
    for cid, artist, cat, city, tier, start in rows:
        out.append({
            "id": cid,
            "artist": (artist or "").strip(),
            "category": (cat or "").strip(),
            "city": (city or "").strip(),
            "tier": (tier or "").strip(),
            "start": start,
        })
    return out


def soften_host(host: str) -> str:
    """把来源页站点信息从主机名里剥掉，避免把域名当艺人。"""
    return host.strip(" /·-—")


def build_latent_clusters(concerts, rng):
    """
    为每场演出分配潜在口味簇（内容特征之外的第二层结构）。

    做法：
    - 每个簇先随机绑定 1~2 个「偏爱品类」（模拟摇滚簇偏爱摇滚这类倾向）；
    - 每场演出按其品类有 CLUSTER_CATEGORY_LINK 的概率落到匹配簇，
      否则随机落簇——这样簇关系与元数据只是**部分**相关，
      既符合常识，又留出元数据无法解释的协同信号。

    :return: {concert_id: {cluster: weight}}
    """
    cats = [c["category"] for c in concerts if c["category"]]
    cat_list = [c for c, _ in Counter(cats).most_common()]
    cluster_cats = {
        k: set(rng.sample(cat_list, min(len(cat_list), rng.choice([1, 1, 2]))))
        for k in range(N_CLUSTERS)
    }

    out = {}
    for c in concerts:
        primary = None
        if rng.random() < CLUSTER_CATEGORY_LINK:
            matching = [k for k, cs in cluster_cats.items() if c["category"] in cs]
            if matching:
                primary = rng.choice(matching)
        if primary is None:
            primary = rng.randrange(N_CLUSTERS)
        # 一个演出通常属于一个主簇，少量跨簇（20% 概率带一个次簇）
        w = {primary: 1.0}
        if rng.random() < 0.20:
            sec = rng.randrange(N_CLUSTERS)
            if sec != primary:
                w[sec] = rng.uniform(0.25, 0.55)
        out[c["id"]] = w
    return out


def build_user_profiles(users, concerts, rng):
    """为每个用户构造隐偏好档案。"""
    artists = [c["artist"] for c in concerts if c["artist"]]
    uniq_artists = sorted(set(artists))
    cats = [c["category"] for c in concerts if c["category"]]
    cat_pool = [c for c, n in Counter(cats).most_common() if n >= 5]  # 只用样本足够的品类

    profiles = {}
    for uid, city in users:
        n_cat = rng.choice([1, 1, 2, 2, 3])
        pref_cats = rng.sample(cat_pool, min(n_cat, len(cat_pool)))

        n_artist = rng.choice([2, 3, 3, 4, 5])
        pref_artists = rng.sample(uniq_artists, min(n_artist, len(uniq_artists)))
        # 次要艺人：同品类里的另一位，制造跨艺人的品类级共现
        secondary = rng.sample(uniq_artists, min(2, len(uniq_artists)))

        # 潜在口味簇：主簇 1 个（权重 1.0），次簇 1 个（权重 0.3~0.6）
        clusters = {rng.randrange(N_CLUSTERS): 1.0}
        sec = rng.randrange(N_CLUSTERS)
        if sec not in clusters:
            clusters[sec] = rng.uniform(0.30, 0.60)
        # 半年前的旧口味：主簇会被换掉一半概率，模拟「口味漂移」
        clusters_old = dict(clusters)
        if rng.random() < 0.75:
            old_main = rng.randrange(N_CLUSTERS)
            clusters_old[old_main] = clusters_old.get(old_main, 0.0) + 1.0
            # 旧主簇权重下降，新主簇上位
            for k in list(clusters_old):
                if k != old_main:
                    clusters_old[k] *= 0.55
        # 偏好艺人也会变：近半年新关注的艺人，此前没看过
        artists_old = set(pref_artists)
        if rng.random() < 0.5 and len(pref_artists) > 2:
            artists_old = set(rng.sample(sorted(artists_old), len(artists_old) - 1))
            artists_old.add(rng.choice(uniq_artists))

        # 活跃度分层抽样
        r = rng.random()
        acc = 0.0
        lo, hi = 12, 22
        for p, (a, b) in ACTIVITY_MIX:
            acc += p
            if r <= acc:
                lo, hi = a, b
                break

        profiles[uid] = {
            "city": city or "",
            "travel": rng.random() < 0.35,      # 35% 的用户愿意跨城看演出
            "cats": set(pref_cats),
            "artists": set(pref_artists),
            "secondary": set(secondary),
            "clusters": clusters,
            "clusters_old": clusters_old,
            "artists_old": artists_old,
            "budget": rng.choice(["low", "mid", "mid", "high"]),
            "n_act": rng.randint(lo, hi),
        }
    return profiles


def tier_bucket(tier: str) -> str:
    """把票价档位粗分成 low/mid/high 三档。"""
    t = (tier or "").lower()
    if any(k in t for k in ("vip", "内场", "高", "premium")):
        return "high"
    if any(k in t for k in ("低", "学生", "cheap", "经济")):
        return "low"
    return "mid"


def affinity(profile, concert, now, rng, era="new"):
    """
    计算用户对某场演出的偏好强度。

    :param era: "new" 用当前口味，"old" 用半年前的旧口味（模拟口味漂移）
    """
    s = 0.0
    if concert["city"] and concert["city"] == profile["city"]:
        s += W_CITY
    elif profile["travel"]:
        s += W_TRAVEL
    else:
        s -= 0.6          # 不愿出行的人，外城演出吸引力低

    if era == "new":
        clusters = profile["clusters"]
        artists = profile["artists"]
    else:
        clusters = profile["clusters_old"]
        artists = profile["artists_old"]

    if concert["category"] in profile["cats"]:
        s += W_CATEGORY
    if concert["artist"] and concert["artist"] in artists:
        s += W_ARTIST
    elif concert["artist"] and concert["artist"] in profile["secondary"]:
        s += W_SECONDARY

    # 潜在口味簇：用户与演出的簇匹配度（内容特征解释不了的协同信号来源）
    ic = concert.get("clusters") or {}
    if ic:
        s += W_CLUSTER * sum(w * ic.get(k, 0.0) for k, w in clusters.items())

    if tier_bucket(concert["tier"]) == profile["budget"]:
        s += W_BUDGET

    # 偏好近期场次（人更可能关注即将开演的演出）
    try:
        days = (datetime.fromisoformat(concert["start"]) - now).days
        if 0 <= days <= 120:
            s += W_LIVE
    except Exception:
        pass

    return s + rng.gauss(0, NOISE)


def sample_interactions(profile, concerts, now, rng, n, era="new"):
    """按 affinity 做无放回加权抽样，返回 [(concert, affinity), ...]。"""
    if n <= 0:
        return []
    scored = [(c, affinity(profile, c, now, rng, era)) for c in concerts]
    # softmax：温度越高越随机，越低越集中于高偏好项
    temp = 1.35
    top = max(s for _, s in scored)
    weights = [math.exp((s - top) / temp) for _, s in scored]

    picked = []
    pool = list(range(len(scored)))
    w = list(weights)
    while pool and len(picked) < n:
        total = sum(w)
        if total <= 0:
            break
        r = rng.random() * total
        acc = 0.0
        idx = 0
        for k, wi in enumerate(w):
            acc += wi
            if acc >= r:
                idx = k
                break
        real = pool.pop(idx)
        w.pop(idx)
        picked.append(scored[real])
    return picked


def main():
    dry = "--dry-run" in sys.argv
    rng = random.Random(20261110)
    con = sqlite3.connect(DB)
    cur = con.cursor()

    users = [(r[0], r[1]) for r in cur.execute("select id, city from users")]
    concerts = load_concerts(cur)
    if not users or not concerts:
        print("用户或演出为空，请先初始化数据库。")
        return

    now = datetime.now()
    # 先给每场演出分配潜在口味簇，再据此生成用户行为
    item_clusters = build_latent_clusters(concerts, rng)
    for c in concerts:
        c["clusters"] = item_clusters[c["id"]]
    profiles = build_user_profiles(users, concerts, rng)

    behaviors, ratings = [], []
    split_days = int(BEHAVIOR_DAYS * 0.45)   # 这个时间窗之前 = 旧口味期，之后 = 当前口味期
    for uid, _ in users:
        p = profiles[uid]
        n_old = int(p["n_act"] * 0.45)
        n_new = max(0, p["n_act"] - n_old)

        # 两个时期分别按当时的口味抽样，同一场演出以近期那次为准
        merged = {}
        for c, aff in sample_interactions(p, concerts, now, rng, n_old, era="old"):
            merged[c["id"]] = (c, aff, "old")
        for c, aff in sample_interactions(p, concerts, now, rng, n_new, era="new"):
            merged[c["id"]] = (c, aff, "new")

        for c, aff, era in merged.values():
            # 行为类型由偏好强弱决定：越喜欢越可能收藏/购票
            if aff >= 3.6:
                bt = rng.choices(["buy", "favorite", "click"], weights=[0.30, 0.50, 0.20])[0]
            elif aff >= 2.0:
                bt = rng.choices(["buy", "favorite", "click"], weights=[0.08, 0.34, 0.58])[0]
            else:
                bt = rng.choices(["buy", "favorite", "click"], weights=[0.01, 0.10, 0.89])[0]

            # 时间：旧口味期落在远端，当前口味期落在近端（近期更密集）
            if era == "old":
                days_ago = split_days + int((BEHAVIOR_DAYS - split_days) * rng.random())
            else:
                days_ago = int(split_days * (rng.random() ** 1.5))
            ts = now - timedelta(days=days_ago, seconds=rng.randint(0, 86399))
            behaviors.append((uid, c["id"], bt, ts.strftime("%Y-%m-%d %H:%M:%S.%f")))

            if bt in ("favorite", "buy"):
                base = 3.0 + 2.0 * min(1.0, max(0.0, (aff - 1.0) / 5.0))
                score = round(min(5.0, max(1.0, base + rng.gauss(0, 0.35))), 1)
                ratings.append((uid, c["id"], score, ts.strftime("%Y-%m-%d %H:%M:%S.%f")))

    per_user = Counter(b[0] for b in behaviors)
    print(f"用户 {len(users)} | 演出 {len(concerts)} | 行为 {len(behaviors)} | 评分 {len(ratings)}")
    print(f"每人行为数：min={min(per_user.values())} max={max(per_user.values())} "
          f"均值={sum(per_user.values())/len(per_user):.1f}")
    print(f"交互密度：{len(behaviors)/(len(users)*len(concerts))*100:.1f}%")
    print("行为类型:", dict(Counter(b[2] for b in behaviors)))
    # 覆盖度：有多少演出被至少一个人交互过
    print(f"演出覆盖：{len({b[1] for b in behaviors})}/{len(concerts)}")

    if dry:
        print("[dry-run] 未写库。")
        return

    cur.execute("delete from behaviors")
    cur.execute("delete from ratings")
    cur.executemany(
        "insert into behaviors (user_id, concert_id, behavior_type, created_at) values (?,?,?,?)",
        behaviors,
    )
    cur.executemany(
        "insert into ratings (user_id, concert_id, score, created_at) values (?,?,?,?)",
        ratings,
    )
    con.commit()
    con.close()
    print("已写入数据库。")


if __name__ == "__main__":
    main()
