"""
交互式偏好引导的业务层（登录弹窗 → 推荐结果之间的那一层）。

定位（对论文很重要）：
    偏好引导 **不是** 另一套推荐算法，而是加在协同过滤结果之上的
    「约束召回 + 重排序」层：
      硬约束（预算 / 城市 / 时间）——决定哪些候选有资格进入 Top-K；
      软偏好（歌手 / 风格 / 歌名）——只做小幅加权，改变先后顺序；
    最终排序的底分仍然是 ItemCF + UserCF + 内容过滤的融合分，
    三路权重、相似度矩阵、离线评估结论一概不动。

    这样既让用户在登录那一刻就能「告诉系统自己想要什么」，
    又保证系统主线依旧是协同过滤（而不是退化成条件筛选）。

偏好 JSON 结构（六项，每项都可独立 skipped）：
{
  "budget":  {"skipped": false, "max": 600, "min": 0, "label": "¥600 以内"},
  "cities":  {"skipped": false, "values": ["北京"]},
  "time":    {"skipped": false, "window": "this_month", "label": "本月"},
  "artists": {"skipped": false, "values": ["周杰伦"]},
  "styles":  {"skipped": false, "values": ["摇滚"]},
  "song":    {"skipped": false, "query": "晴天", "song": "晴天",
              "styles": ["华语流行"], "related_artists": [...], "concert_ids": [...]},
  "skipped_all": false
}
"""
import json
from datetime import datetime, timedelta

from . import models
from .data.regions import PROVINCE_CITIES, norm_city

PREF_KEYS = ("budget", "cities", "time", "artists", "styles", "song")

# 城市 → 省份反查表（供「选了城市时的地理黏性放宽」用）。
# 数据源与前端省市区联动共用 regions.py，避免两处维护不一致。
CITY_PROVINCE = {}
for _province, _cities in PROVINCE_CITIES.items():
    for _city in _cities:
        CITY_PROVINCE[norm_city(_city)] = _province

# 预算档位：真实票档 price_tiers 里的最低价会拿来和 max 比较
BUDGET_TIERS = [
    {"key": "b300", "label": "¥300 以内", "min": 0, "max": 300},
    {"key": "b600", "label": "¥300 - 600", "min": 300, "max": 600},
    {"key": "b1000", "label": "¥600 - 1000", "min": 600, "max": 1000},
    {"key": "b2000", "label": "¥1000 - 2000", "min": 1000, "max": 2000},
    {"key": "b2000p", "label": "¥2000 以上", "min": 2000, "max": 99999},
]

# 时间窗选项：全部按「当前时间」实时计算，不依赖缓存
TIME_WINDOWS = [
    {"key": "weekend", "label": "本周末", "desc": "最近的一个周六、周日"},
    {"key": "this_month", "label": "本月", "desc": "当月 1 日到月底"},
    {"key": "next_3_months", "label": "未来三个月", "desc": "从今天起 90 天内"},
    {"key": "any", "label": "不限时间", "desc": "所有尚未开演的场次"},
]

# price_tier 是粗粒度字段；仅在演出没有真实票档明细时作为兜底参考价
PRICE_TIER_FALLBACK = {"低": 280.0, "中": 680.0, "高": 1280.0}


# ---------------- 偏好读写 ----------------
def empty_pref() -> dict:
    """一份「六项全部跳过」的空偏好，用作解析失败/首次登录的默认值。"""
    return {
        "budget": {"skipped": True}, "cities": {"skipped": True},
        "time": {"skipped": True}, "artists": {"skipped": True},
        "styles": {"skipped": True}, "song": {"skipped": True},
        "skipped_all": True,
    }


def load_pref(user) -> dict:
    """从 User.pref_json 读取偏好；旧库空值或坏 JSON 都安全退化为空偏好。"""
    raw = (getattr(user, "pref_json", "") or "").strip()
    if not raw:
        return empty_pref()
    try:
        return normalize_pref(json.loads(raw))
    except Exception:
        return empty_pref()


def normalize_pref(raw: dict) -> dict:
    """
    规范化前端传来的偏好：
    - 补齐六个小项，缺的项一律记为 skipped；
    - 去掉空字符串、截断超长数组，防止脏数据把推荐过滤成空列表；
    - skipped_all=True 时直接返回全跳过。
    """
    raw = raw if isinstance(raw, dict) else {}
    if raw.get("skipped_all"):
        return empty_pref()

    out = {"skipped_all": False}
    for key in PREF_KEYS:
        item = raw.get(key) if isinstance(raw.get(key), dict) else {}
        skipped = bool(item.get("skipped", True))

        if key == "budget":
            clean = {"skipped": skipped}
            try:
                if item.get("max") is not None:
                    clean["max"] = max(0, float(item["max"]))
                if item.get("min") is not None:
                    clean["min"] = max(0, float(item["min"]))
            except (TypeError, ValueError):
                clean = {"skipped": True}
            if not skipped and "max" not in clean and "min" not in clean:
                clean["skipped"] = True  # 只点了「不跳过」却没选档位 → 视为跳过
            if item.get("label"):
                clean["label"] = str(item["label"])[:24]
            out[key] = clean

        elif key == "time":
            clean = {"skipped": skipped, "window": str(item.get("window") or "any")[:24]}
            if item.get("label"):
                clean["label"] = str(item["label"])[:24]
            if item.get("from"):
                clean["from"] = str(item["from"])[:24]
            if item.get("to"):
                clean["to"] = str(item["to"])[:24]
            if not skipped and clean["window"] == "any" and not clean.get("from"):
                clean["skipped"] = True  # 选了「不限时间」等价于跳过时间约束
            out[key] = clean

        else:  # cities / artists / styles / song 都是「数组」项
            vals = item.get("values") if isinstance(item.get("values"), list) else []
            clean = {"skipped": skipped, "values": [str(v)[:32] for v in vals if v][:12]}
            if key == "song":
                # 歌名项额外保存解析结果，供推荐接口做软偏好加权
                clean["query"] = str(item.get("query") or "")[:48]
                clean["song"] = str(item.get("song") or "")[:48]
                clean["styles"] = [str(s)[:24] for s in (item.get("styles") or []) if s][:6]
                clean["related_artists"] = [
                    str(a)[:24] for a in (item.get("related_artists") or []) if a
                ][:12]
                clean["concert_ids"] = [
                    int(x) for x in (item.get("concert_ids") or []) if str(x).isdigit()
                ][:20]
                # 歌名项是否有效看「解析出的信号」而不是 values：
                # 输入了歌名且匹配到风格/同类演出才参与推荐；未收录且无结果则自动跳过。
                has_signal = bool(clean["query"] and (
                    clean["styles"] or clean["concert_ids"] or clean["related_artists"]))
                if not skipped and not has_signal:
                    clean["skipped"] = True
            elif not skipped and not clean["values"]:
                clean["skipped"] = True
            out[key] = clean

    # 六项全跳过 = 整体跳过，推荐退回原始协同过滤结果
    if all(out[k].get("skipped", True) for k in PREF_KEYS):
        return empty_pref()
    return out


def save_pref(db, user_id: int, raw: dict) -> dict:
    """把偏好写回 users.pref_json（轻量 UPDATE，不动其他字段）。"""
    user = db.get(models.User, user_id)
    if not user:
        return {}
    pref = normalize_pref(raw)
    user.pref_json = json.dumps(pref, ensure_ascii=False)
    user.pref_updated_at = datetime.now()
    db.commit()
    return pref


def pref_summary(pref: dict) -> str:
    """给用户看的一句话摘要，展示在首页推荐区上方。"""
    if not pref or pref.get("skipped_all"):
        return ""
    parts = []
    b = pref.get("budget") or {}
    if not b.get("skipped"):
        parts.append(b.get("label") or (f"¥{int(b.get('max', 0))} 以内" if b.get("max") else "预算"))
    t = pref.get("time") or {}
    if not t.get("skipped"):
        parts.append(t.get("label") or dict((w["key"], w["label"]) for w in TIME_WINDOWS).get(t.get("window"), "指定时间"))
    c = pref.get("cities") or {}
    if not c.get("skipped") and c.get("values"):
        parts.append(" / ".join(c["values"][:2]) + ("等" if len(c["values"]) > 2 else ""))
    a = pref.get("artists") or {}
    if not a.get("skipped") and a.get("values"):
        parts.append(" / ".join(a["values"][:2]) + ("等" if len(a["values"]) > 2 else ""))
    s = pref.get("styles") or {}
    if not s.get("skipped") and s.get("values"):
        parts.append(" / ".join(s["values"][:2]) + ("等" if len(s["values"]) > 2 else ""))
    sg = pref.get("song") or {}
    if not sg.get("skipped"):
        parts.append(f"《{sg.get('song') or sg.get('query') or '这首歌'}》同类")
    return " · ".join(parts)


# ---------------- 硬约束 ----------------
def window_bounds(key: str, now: datetime = None, custom_from: str = "", custom_to: str = ""):
    """把时间窗选项换算成 (start, end)；返回 (None, None) 表示不限制。"""
    now = now or datetime.now()
    if key == "weekend":
        # 最近的一个周六 00:00 起，到周日 23:59 止
        days = (5 - now.weekday()) % 7
        sat = (now + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
        return sat, sat + timedelta(days=2)
    if key == "this_month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = (start + timedelta(days=32)).replace(day=1)
        return start, end
    if key == "next_3_months":
        return now, now + timedelta(days=90)
    if key == "custom":
        try:
            start = datetime.fromisoformat(custom_from[:10]).replace(hour=0, minute=0)
            end = datetime.fromisoformat(custom_to[:10]).replace(hour=23, minute=59)
            return start, end
        except (ValueError, TypeError):
            return None, None
    return None, None  # any


def price_range(concert) -> tuple:
    """
    取一场演出的真实票价区间 (最低价, 最高价)。
    price_tiers 是 JSON 字符串；没有明细时退回 price_tier 粗粒度参考价。
    """
    try:
        tiers = json.loads(concert.price_tiers or "[]")
        prices = [float(t["price"]) for t in tiers if isinstance(t, dict) and t.get("price")]
        if prices:
            return min(prices), max(prices)
    except (ValueError, TypeError, KeyError):
        pass
    p = PRICE_TIER_FALLBACK.get(concert.price_tier or "", 680.0)
    return p, p


def _hard_checks(pref: dict):
    """抽取出当前生效的三类硬约束，返回可被逐项「放宽」的检查函数列表。"""
    checks = []

    b = pref.get("budget") or {}
    if not b.get("skipped") and (b.get("max") or b.get("min")):
        lo, hi = float(b.get("min") or 0), float(b.get("max") or 99999)

        def budget_ok(c):
            pmin, pmax = price_range(c)
            return pmin <= hi and pmax >= lo
        checks.append(("budget", "票价预算", budget_ok))

    t = pref.get("time") or {}
    if not t.get("skipped"):
        start, end = window_bounds(t.get("window", "any"), custom_from=t.get("from", ""),
                                   custom_to=t.get("to", ""))
        if start and end:
            def time_ok(c):
                return bool(c.start_time) and start <= c.start_time < end
            checks.append(("time", "演出时间", time_ok))

    c = pref.get("cities") or {}
    if not c.get("skipped") and c.get("values"):
        wanted = {norm_city(v) for v in c["values"]}

        def city_ok(concert):
            return norm_city(concert.city or "") in wanted
        checks.append(("cities", "演出城市", city_ok))

    return checks


# ---------------- 软偏好（重排序加权） ----------------
def _soft_boosts(pref: dict, style_map: dict):
    """
    返回 (boost_fn, hit_fn)：
      boost_fn(concert) -> 0~1 的加成系数，乘在融合分上（只改顺序，不改数量级）
      hit_fn(concert)   -> 用户可读的命中说明，写进推荐理由
    """
    artists = [a for a in (pref.get("artists") or {}).get("values", [])
               if not (pref.get("artists") or {}).get("skipped")]
    styles = [s for s in (pref.get("styles") or {}).get("values", [])
              if not (pref.get("styles") or {}).get("skipped")]
    song = pref.get("song") or {}
    song_on = not song.get("skipped")
    song_styles = song.get("styles", []) if song_on else []
    song_artists = song.get("related_artists", []) if song_on else []
    song_ids = set(song.get("concert_ids", [])) if song_on else set()

    def boost(c) -> tuple:
        """返回 (加成系数, 命中说明列表)。"""
        b, hits = 0.0, []
        ca = c.artist or ""
        song_name = song.get("song") or song.get("query") or "这首歌"
        if artists and ca and any(a in ca or ca in a for a in artists):
            b += 0.60
            hits.append("你选的歌手")
        cstyles = style_map.get(c.id, [])
        matched_styles = [s for s in styles if s in cstyles]
        if matched_styles:
            b += min(0.60, 0.30 * len(matched_styles))
            hits.append("你喜欢的「" + " / ".join(matched_styles[:2]) + "」风格")
        if song_ids and c.id in song_ids:
            b += 0.40
            hits.append(f"和《{song_name}》同类")
        if song_styles and set(song_styles) & set(cstyles):
            b += 0.30
            hits.append(f"和《{song_name}》同曲风")
        if song_artists and ca and any(a in ca for a in song_artists):
            b += 0.20
            hits.append(f"《{song_name}》的相近歌手")
        return min(b, 1.0), hits

    return boost


def _relax_with_homing(db, ranked, concerts, checks, city_check, k: int):
    """
    选了城市时的「地理黏性优先」放宽（同城 → 同省，绝不跨省）。

    设计动机（对应演示里的问题）：
      用户选了厦门 + ¥300 以内 + 本月，若严格按三项筛会凑不够 K 条。
      旧逻辑把「城市」一刀切删掉，结果青岛/杭州/广州的演出全涌进来，
      用户感觉「太跳脱」。这里改成先同城内放宽价位/时间，仍不够再扩到
      同省其它城市；福建都凑不齐就宁可少推几场，也不跨省。

    阶梯顺序（对每个地理层，都优先保住预算/时间，再逐步放开）：
      层1 同城：全约束 → 放宽时间 → 放宽预算 → 只留同城
      层2 同省：预算+时间 → 放宽时间 → 放宽预算 → 只留本省
    取第一个凑够 K 条的档位；都不够则取「只留本省」的全部候选。

    返回 (结果, 放宽提示)；提示会明确告诉用户放到了哪一层。
    """
    # 目标城市集合：直接用城市 check 判定命中的候选，无需知道城市名本身
    # （city_check 内部已用 norm_city 做过归一化，'厦门市' 与 '厦门' 等价）
    home_cities = {cid for cid, c in concerts.items() if city_check[2](c)}
    # 目标城市 → 目标省份：用反查表（兼容库里 province 缺失/不一致）
    home_provinces = set()
    for cid in home_cities:
        c = concerts[cid]
        if c.province:
            home_provinces.add(c.province)

    # 若库里这些城市都没写 province，用城市名反查补一份（如厦门 → 福建）
    from .data.regions import norm_city as _nc
    # home_cities 的 city 名可从任一命中 concert 取；这里用 CITY_PROVINCE 的键匹配
    all_city_names = {_nc(c.city or "") for c in concerts.values()}
    for name in all_city_names:
        if any(_nc(concerts[cid].city or "") == name for cid in home_cities):
            p = CITY_PROVINCE.get(name)
            if p:
                home_provinces.add(p)

    # 其它约束（预算 / 时间），按名字取判定函数
    budget_fn = next((fn for key, _label, fn in checks if key == "budget"), None)
    time_fn = next((fn for key, _label, fn in checks if key == "time"), None)

    def money_ok(c): return budget_fn is None or budget_fn(c)
    def date_ok(c): return time_fn is None or time_fn(c)
    def in_home_city(c): return city_check[2](c)
    def in_home_province(c):
        return bool(c.province) and c.province in home_provinces

    # 每档：(地理判定, 是否查预算, 是否查时间, 提示语)
    tiers = [
        (in_home_city, True,  True,  ""),                      # 同城全约束：不提示
        (in_home_city, True,  False, "演出时间"),               # 同城 + 放宽时间
        (in_home_city, False, True,  "票价预算"),               # 同城 + 放宽预算
        (in_home_city, False, False, "票价预算与演出时间"),      # 同城兜底
        (in_home_province, True,  True,  "演出城市"),           # 同省全约束
        (in_home_province, True,  False, "演出城市、演出时间"),
        (in_home_province, False, True,  "演出城市、票价预算"),
        (in_home_province, False, False, "演出城市、票价预算与演出时间"),
    ]

    result, note, relaxed_note = ranked, "", ""
    for idx, (geo_ok, use_money, use_time, label) in enumerate(tiers):
        kept = [
            (cid, s) for cid, s in ranked
            if geo_ok(concerts[cid])
            and (not use_money or money_ok(concerts[cid]))
            and (not use_time or date_ok(concerts[cid]))
        ]
        if len(kept) >= k:
            result = kept
            note = label
            break
        # 走到最后一档（本省全放宽）还不够：宁可少推几场也不跨省
        if idx == len(tiers) - 1:
            result = kept
            note = label
            break

    if note:
        scope = "本省其它城市" if note.startswith("演出城市") else "所选城市"
        relaxed_note = (
            f"{scope}符合条件的场次较少，已放宽{note}为你推荐（不跨省，可能少于设定数量）"
        )
    return result, relaxed_note


def apply_pref_to_recs(db, recs: list, pref: dict, k: int = 10):
    """
    在协同过滤候选上施加偏好引导，返回 (重排后的完整候选, 放宽提示, 命中说明表)。

    流程：
      1. 软偏好加权重排（score × (1 + boost)）；
      2. 按硬约束逐轮筛选，条件过严时自动放宽——但**地理约束永不跨省**：
         - 未选城市：沿用原顺序「时间 → 预算」，全部放宽仍不足则保底返回全部候选；
         - 已选城市（如厦门）：先同城内放宽（时间 → 预算 → 都不限），
           再扩到同省其它城市（预算/时间重新收紧着来），**绝不跳到外省**。
           福建凑不够就宁可少推几场，也不把青岛/广州的演出混进来。
      3. 返回全部合格候选，由调用方再做同巡演去重并截断 Top-K。
    """
    if not recs or not pref or pref.get("skipped_all"):
        return recs, "", {}

    # ── 地理黏性召回（关键）──────────────────────────────
    # 只靠「过滤 CF 候选」是不够的：CF 往往没召回用户所在城市的演出
    # （实测 user 1 的 80 条候选里福建仅 1 条），滤完就空了。
    # 选了城市时，主动把该城市 + 同省的未来演出补进候选池（作为保底分数），
    # 再由下面的分层筛选挑出同城/同省的结果，确保「不跨省」且不会返回空。
    city_pref = pref.get("cities") or {}
    if not city_pref.get("skipped") and city_pref.get("values"):
        wanted = {norm_city(v) for v in city_pref["values"]}
        # 目标城市 → 省份：优先库里的 province，缺失则用地区表反查
        home_provinces = set()
        for c in db.query(models.Concert).all():
            if norm_city(c.city or "") in wanted and c.province:
                home_provinces.add(c.province)
        for w in wanted:
            p = CITY_PROVINCE.get(w)
            if p:
                home_provinces.add(p)
        if home_provinces:
            existing = {cid for cid, _ in recs}
            # 补进来的演出给一个中低分，不扰乱原有 CF 头部顺序
            base = 0.0
            if recs:
                scores = sorted(s for _cid, s in recs)
                base = scores[len(scores) // 2] * 0.5
            for c in (db.query(models.Concert)
                      .filter(models.Concert.province.in_(home_provinces),
                              models.Concert.start_time > datetime.now()).all()):
                if c.id not in existing:
                    recs = list(recs) + [(c.id, base)]
                    existing.add(c.id)

    ids = [cid for cid, _ in recs]
    concerts = {
        c.id: c for c in db.query(models.Concert)
        .filter(models.Concert.id.in_(ids)).all()
    } if ids else {}
    style_map = {}
    for cid, val in (
        db.query(models.ConcertTag.concert_id, models.ConcertTag.tag_value)
        .filter(models.ConcertTag.tag_type == "style",
                models.ConcertTag.concert_id.in_(ids)).all()
    ):
        style_map.setdefault(cid, []).append(val)

    boost = _soft_boosts(pref, style_map)
    hits_map = {}
    ranked = []
    for cid, score in recs:
        c = concerts.get(cid)
        if not c:
            continue
        b, hits = boost(c)
        ranked.append((cid, float(score) * (1.0 + b)))
        if hits:
            hits_map[cid] = list(dict.fromkeys(hits))
    ranked.sort(key=lambda x: (-x[1], x[0]))

    checks = _hard_checks(pref)
    result, relaxed_note = ranked, ""

    # 用户选了城市 → 走「地理黏性优先」的分层放宽；否则沿用原逻辑。
    city_check = next((c for c in checks if c[0] == "cities"), None)
    if city_check:
        try:
            result, relaxed_note = _relax_with_homing(db, ranked, concerts, checks, city_check, k)
        except Exception:
            # 兜底：地理放宽逻辑若意外出错，退回原始 CF 排序，绝不让接口 500
            # （前端拿到 500 会清空整个「为你推荐」，体验远差于少一条约束）。
            result, relaxed_note = ranked, ""
    elif checks:
        # 未选城市：原「时间 → 预算」逐项放宽，全部不足则保底返回全部候选。
        relax_order = ["time", "budget"]
        active = list(checks)
        relaxed_names = []
        for _ in range(len(checks) + 1):
            kept = [
                (cid, s) for cid, s in ranked
                if all(fn(concerts[cid]) for _key, _label, fn in active)
            ]
            if len(kept) >= k:
                result = kept
                if relaxed_names:
                    relaxed_note = "、".join(relaxed_names) + " 条件过严，已自动放宽（其余条件仍生效）"
                break
            if not active:
                result = ranked
                relaxed_note = "可选场次较少，已放宽全部筛选条件"
                break
            drop = next((key for key in relax_order if key in [c[0] for c in active]),
                        active[0][0])
            label = next(label for key, label, _fn in active if key == drop)
            relaxed_names.append(label)
            active = [c for c in active if c[0] != drop]

    # 软偏好命中保底。
    # ① 用户明确选了音乐风格时，保证 Top-K 里至少有一场命中该风格；
    # ② 若 Top-K 一条软偏好都没命中，则把命中偏好且融合分最高的一场提到首位。
    # 两种情况各自最多只提一场，不改写整体 CF 排序，也不改变候选集合。
    def lift(predicate):
        nonlocal result
        if any(predicate(cid) for cid, _s in result[:k]):
            return
        for i, (cid, _s) in enumerate(result):
            if predicate(cid):
                result = list(result)
                result.insert(0, result.pop(i))
                return

    chosen_styles = [
        s for s in (pref.get("styles") or {}).get("values", [])
        if not (pref.get("styles") or {}).get("skipped")
    ]
    if chosen_styles:
        lift(lambda cid: bool(set(chosen_styles) & set(style_map.get(cid, []))))
    if hits_map:
        lift(lambda cid: bool(hits_map.get(cid)))
    return result, relaxed_note, hits_map
