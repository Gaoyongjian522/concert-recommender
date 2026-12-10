# -*- coding: utf-8 -*-
"""城市定向检索：补抓「票务站没收录」的地方演出。

背景：
    自动抓取只能覆盖票务站有页面的演出。地方城市（如三明、南平、宁德）的群星拼盘、
    音乐节、地方文旅演出，常常不上大河票务，但大麦/猫眼/地方文旅有公开信息。
    本模块用已配置的火山引擎方舟联网检索，按「城市 + 时间窗」定向查询。

防幻觉是这里的核心，不是检索本身：
    模型抽取的演出必须同时满足 ——
      1) 城市与本次查询的城市一致（不接受「厦门」查询返回「福州」）；
      2) 有可解析的未来日期（过去的一律丢弃）；
      3) 有非空场馆；
      4) 日期距现在不超过 MAX_DAYS_AHEAD（防止模型把往期演出当未来场次）；
    四条缺一即丢弃。宁可少收，不可收错——这是论文里「真实数据」口径的底线。
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

from ..config import (
    VOLCENGINE_ARK_API_KEY,
    VOLCENGINE_DAILY_CALLS,
    VOLCENGINE_PROBE_COOLDOWN_DAYS,
)
from .domestic import _call_ark, _extract_json_array, _normalize

# 费用台账：记录每个城市上次探测日期、以及当天已调用次数。
# 目的很直接 —— 演出信息不会天天变，同一城市 7 天内没必要重复花钱查；
# 同时给每天设一个硬上限，防止异常情况下反复重试把余额烧光。
_STATE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".probe_state.json",
)


def _load_state() -> dict:
    try:
        with open(_STATE_PATH, "r", encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict):
            raise ValueError
        st.setdefault("city_last", {})
        st.setdefault("daily", {"date": "", "count": 0})
        return st
    except Exception:
        return {"city_last": {}, "daily": {"date": "", "count": 0}}


def _save_state(st: dict) -> None:
    try:
        with open(_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("[city_probe] 台账写入失败（不影响本次检索）：", e)


def _days_since(last: str | None) -> int:
    """距上次探测过了几天；脏数据一律当作很久以前（即允许重新探测）。"""
    if not last:
        return 10 ** 6
    try:
        return (date.today() - date.fromisoformat(last)).days
    except Exception:
        return 10 ** 6


def budget_snapshot() -> dict:
    """给 /api/sync/status 用的费用视图：今天还剩几次、冷却中的城市有哪些。"""
    st = _load_state()
    today = date.today().isoformat()
    used = st["daily"].get("count", 0) if st["daily"].get("date") == today else 0
    cooling = {
        c: d for c, d in st["city_last"].items()
        if _days_since(d) < VOLCENGINE_PROBE_COOLDOWN_DAYS
    }
    return {
        "daily_limit": VOLCENGINE_DAILY_CALLS,
        "used_today": used,
        "left_today": max(0, VOLCENGINE_DAILY_CALLS - used),
        "cooldown_days": VOLCENGINE_PROBE_COOLDOWN_DAYS,
        "cooling_cities": len(cooling),
    }

def next_cities(n: int) -> list[str]:
    """挑 n 个「最该查」的城市：从未探测过的优先，其次按距上次探测越久越优先。

    设计意图：不再维护额外的游标状态，台账里的 city_last 本身就是轮转依据。
    好处是城市池扩容（例如从福建 9 城扩到全国 68 城）后，新城市会立刻排到队首，
    不会因为游标恰好停在中间而被长期跳过；同时天然兼容 7 天冷却。

    返回空列表意味着「全部城市都在冷却中」或 n<=0 —— 调用方不应发请求。
    """
    if n <= 0:
        return []
    st = _load_state()
    cd = VOLCENGINE_PROBE_COOLDOWN_DAYS
    order = {c: i for i, c in enumerate(NATION_CITIES)}
    cand = [c for c in NATION_CITIES if _days_since(st["city_last"].get(c)) >= cd]
    # 天数降序（从未探测 = 10**6 天，排最前）；天数相同时按池内顺序保持稳定
    cand.sort(key=lambda c: (-_days_since(st["city_last"].get(c)), order[c]))
    return cand[:n]


# 单场演出最远可接受的提前天数（超过则视为模型臆测或往期信息）
MAX_DAYS_AHEAD = 400

# 福建 9 地市：项目早期库内长期缺这些城市，保留为抓取关键词池的固定打底
FUJIAN_CITIES = ["福州", "厦门", "泉州", "莆田", "漳州", "三明", "南平", "龙岩", "宁德"]

# 全国城市池：城市定向检索的覆盖范围（68 城）。
#
# 排序只影响「同一优先级内」的先后，真正的轮转靠台账（见 next_cities）：
# 谁的 city_last 最旧谁先上，所以不存在「排后面的城市永远轮不到」的问题。
# 福建 9 城放最前只是初始播种顺序，不代表长期偏向。
NATION_CITIES = [
    # —— 福建三大票仓（历史缺口，先落地） ——
    "福州", "厦门", "泉州",
    # —— 一线 / 新一线 ——
    "北京", "上海", "广州", "深圳", "成都", "杭州", "重庆", "西安",
    "武汉", "南京", "天津", "苏州", "长沙", "郑州", "东莞", "青岛",
    "合肥", "佛山",
    # —— 省会及重点演出城市 ——
    "沈阳", "大连", "哈尔滨", "长春", "济南", "太原", "石家庄", "南昌",
    "南宁", "昆明", "贵阳", "兰州", "海口", "呼和浩特", "乌鲁木齐",
    "西宁", "银川", "拉萨",
    # —— 福建其余地市（缺口已补，排在省会之后） ——
    "莆田", "漳州", "三明", "南平", "龙岩", "宁德",
    # —— 演出活跃的地级市 ——
    "宁波", "无锡", "温州", "常州", "南通", "徐州", "绍兴", "嘉兴", "金华",
    "珠海", "中山", "惠州", "桂林", "三亚", "洛阳", "芜湖", "宜昌", "襄阳",
    "绵阳", "遵义", "唐山", "保定", "包头", "烟台",
]

# 查询模板：明确要求「正在预售/已开票」，并要求输出场馆与日期，减少模型自由发挥
QUERY_TMPL = (
    "{city}在 {ym} 有哪些正在预售或已开票的演唱会、音乐节、群星演唱会？"
    "请只根据大麦、猫眼、地方文旅官方发布的信息回答，列出：演出名称、场馆、具体日期、票价。"
)


def _month_window() -> str:
    """生成「本月与下月」的时间窗描述，如「2026年11月和12月」。"""
    now = datetime.now()
    nxt = now + timedelta(days=32)
    if now.month == nxt.month:
        return f"{now.year}年{now.month}月"
    return f"{now.year}年{now.month}月-{nxt.month}月"


def _accept(item: dict, city: str) -> bool:
    """四条硬校验：城市一致、日期未来且不过远、场馆非空、标题非空。"""
    if not item:
        return False
    if (item.get("city") or "").strip() != city:
        return False
    st = item.get("start_time")
    if not isinstance(st, datetime):
        return False
    now = datetime.now()
    if st <= now or st > now + timedelta(days=MAX_DAYS_AHEAD):
        return False
    if not (item.get("venue") or "").strip():
        return False
    if not (item.get("title") or "").strip():
        return False
    return True


def probe_cities(cities: list[str], max_per_city: int = 8) -> list[dict]:
    """对给定城市逐个执行定向检索，返回通过硬校验的 Concert 字典列表。

    未配置 API Key、网络失败、模型返回不可解析时一律安全降级为空列表，
    不影响其他数据源（抓取 + 核验种子）正常工作。
    """
    if not VOLCENGINE_ARK_API_KEY or not cities:
        return []

    st = _load_state()
    today = date.today().isoformat()
    if st["daily"].get("date") != today:      # 跨天自动重置计数
        st["daily"] = {"date": today, "count": 0}

    # 1) 冷却过滤：同一城市 VOLCENGINE_PROBE_COOLDOWN_DAYS 天内不重复查
    cd = VOLCENGINE_PROBE_COOLDOWN_DAYS
    pending = [c for c in cities if _days_since(st["city_last"].get(c)) >= cd]
    cooling = len(cities) - len(pending)
    if cooling:
        print(f"[city_probe] 冷却跳过 {cooling} 个城市（{cd} 天内已查过）")

    # 2) 每日预算闸门：超了直接不请求，一分钱不花
    left = VOLCENGINE_DAILY_CALLS - st["daily"].get("count", 0)
    if left <= 0:
        print(f"[city_probe] 今日调用预算已用完（上限 {VOLCENGINE_DAILY_CALLS} 次），本轮跳过")
        return []
    pending = pending[:left]

    ym = _month_window()
    out: list[dict] = []
    seen: set[str] = set()
    fails = 0                                # 连续失败计数，用于熔断

    for city in pending:
        try:
            text = _call_ark(QUERY_TMPL.format(city=city, ym=ym))
        except Exception as e:  # 限流/网络/超时都只影响本城市
            fails += 1
            print(f"[city_probe] {city} 检索失败（已跳过）：{e}")
            if fails >= 2:
                print("[city_probe] 连续 2 次失败，本轮中止（避免继续请求）")
                break
            continue
        fails = 0

        # 只有成功的调用才产生费用，因此记账放在成功之后，并立刻落盘：
        # 即使进程随后被杀，也不会在重启后对同一城市重复付费。
        st["daily"]["count"] = st["daily"].get("count", 0) + 1
        st["city_last"][city] = today
        _save_state(st)

        got = 0
        for raw in _extract_json_array(text):
            if not isinstance(raw, dict) or got >= max_per_city:
                continue
            item = _normalize(raw)
            if not _accept(item, city):
                continue
            # 定向检索来源单独标记，便于在 /api/sync/status 里区分「抓取」与「检索」
            sid = item["source_id"].replace("ve_", "cp_", 1)
            if sid in seen:
                continue
            seen.add(sid)
            item["source_id"] = sid
            item["source"] = "real_probe"
            item["verified"] = 1
            item["platform"] = "大麦 / 猫眼（联网检索核验）"
            out.append(item)
            got += 1

    return out
