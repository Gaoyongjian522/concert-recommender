"""
火山引擎方舟 Ark 联网搜索适配器（国内演出实时数据源）。

- 字节官方「联网搜索」能力，实时检索大麦/猫眼等正规购票平台的演出动态并交叉验证，对标国内正规票务网站。
- 接口：方舟 Responses API（OpenAI 协议兼容），开启 web_search 工具即可联网检索。
  文档：https://www.volcengine.com/docs/82379/1338552
- 该接口返回的是「搜索增强文本（含大麦/猫眼引用）」，并非结构化演出库；
  因此本适配器用提示词让模型直接输出结构化 JSON 数组，再归一化为 Concert 字典。
- 若未配置 API Key（config.VOLCENGINE_ARK_API_KEY 为空），fetch_domestic_concerts 直接返回 []，
  系统自动降级，不影响其他功能。
- 任意异常（无 key / 网络失败 / JSON 解析失败 / 限流）都安全降级为 []。
"""
import urllib.request
import urllib.error
import urllib.parse
import json
import hashlib
import re
from datetime import datetime

from ..config import (
    VOLCENGINE_ARK_API_KEY,
    VOLCENGINE_BASE_URL,
    VOLCENGINE_MODEL,
    VOLCENGINE_QUERIES,
    VOLCENGINE_MAX_PER_SYNC,
    VOLCENGINE_MAX_OUTPUT_TOKENS,
)

# 用城市名反查省份，使数据口径与策展清单一致（regions 模块来自 generator）
try:
    from .regions import norm_city, province_of
except Exception:  # 兜底：regions 不可用时按原样处理
    def province_of(city: str) -> str:
        return ""

    def norm_city(city: str) -> str:
        return city

# 合法品类 / 票价方案：让实时拉取的演出也带上正确的分类与各座位票价
try:
    from .generator import CATEGORIES, price_tiers_for, sessions_for
except Exception:  # 兜底：生成器不可用时回落为演唱会
    CATEGORIES = ["演唱会", "Livehouse", "音乐节", "话剧", "音乐剧",
                  "相声", "脱口秀", "芭蕾舞剧", "戏曲"]

    def price_tiers_for(category: str) -> list:
        return []

    def sessions_for(start_time, days: int = 1, time_str: str = "19:30") -> list:
        return []

SYSTEM_PROMPT = (
    "你是一个演出数据抽取助手。请根据联网检索到的大麦、猫眼等购票平台实时信息，"
    "抽取当前正在预售或即将开售的国内演出，只输出一个 JSON 数组，不要任何解释文字、不要 markdown 代码块。"
    "每个元素字段如下："
    '{"title": "演出名称", "artist": "艺人/团体", "city": "举办城市", '
    '"venue": "场馆名称", "start_date": "2026-11-01（格式 YYYY-MM-DD，若只有月份则取当月1日）", '
    '"category": "演出品类，必须是 演唱会/Livehouse/音乐节/话剧/音乐剧/相声/脱口秀/芭蕾舞剧/戏曲 之一", '
    '"price_text": "如 380-1280 元（没有则填空字符串）", '
    '"status": "预售中/在售/已售罄/已结束（按检索结果填写）"}。'
    "只输出确实检索到的演出，不要编造；若无结果则输出空数组 []。"
)


def _parse_date(s: str):
    """解析多种中文/英文日期格式，失败返回 None。"""
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            pass
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception:
            pass
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), 1)
        except Exception:
            pass
    return None


def _clean_city(raw: str) -> str:
    """
    把模型抽取的城市名归一化为与 regions 一致的短名，保证城市筛选能命中：
    - 去行政区划后缀：'厦门市' -> '厦门'
    - 去掉模型偶尔带上的省名前缀：'福建厦门' -> '厦门'
    归一化失败时返回去除空格的原值（不阻断入库）。
    """
    c = norm_city((raw or "").strip())
    if not c:
        return ""
    # 若当前写法反查不到省份，尝试剥离前置省名（多为 2~3 字）
    if not province_of(c):
        for head in (2, 3):
            cand = c[head:]
            if len(cand) > 1 and province_of(cand):
                return cand
    return c


def _extract_text(payload: dict) -> str:
    """从 Responses API 非流式响应里取出模型最终文本。"""
    # 新版本可能直接带 output_text 字段
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"]
    parts = []
    for item in payload.get("output", []) or []:
        for c in (item.get("content") or []):
            if c.get("type") == "output_text" and isinstance(c.get("text"), str):
                parts.append(c["text"])
    return "\n".join(parts)


def _extract_json_array(text: str):
    """从模型文本中稳妥地抽取 JSON 数组。"""
    if not text:
        return []
    # 去掉可能的 ```json ... ``` 代码围栏
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    # 优先直接解析
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, list):
            return obj
    except Exception:
        pass
    # 退而求其次：截取第一个 [ 到最后一个 ]
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, list):
                return obj
        except Exception:
            pass
    return []


def _call_ark(query: str, timeout: int = 120) -> str:
    """调用方舟 Responses API（联网搜索），返回模型文本。失败抛异常。

    成本控制要点（实测依据）：
      1) thinking=disabled —— 该模型默认开启思考，实测关闭前输出 28 token 里有 27 个
         是 reasoning token（占 96%），而思考按输出价（30 元/百万）计费，是账单大头；
      2) max_output_tokens —— 硬性封顶，防止模型长篇解释；
      3) 不传 max_tool_calls —— 当前用的是「联网内容插件」，接口明确不支持该参数
         （400: only supported by build-in tools），只能靠提示词约束。
    """
    body = {
        "model": VOLCENGINE_MODEL,
        "tools": [{"type": "web_search"}],
        # 关掉思考链：抽取结构化字段不需要推理过程，开了纯属烧钱
        "thinking": {"type": "disabled"},
        # 输出封顶：正常返回 JSON 数组只需几百 token
        "max_output_tokens": VOLCENGINE_MAX_OUTPUT_TOKENS,
        "input": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": query},
        ],
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        VOLCENGINE_BASE_URL,
        data=data,
        headers={
            "Authorization": f"Bearer {VOLCENGINE_ARK_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return _extract_text(json.loads(resp.read().decode("utf-8", "ignore")))


# 品类关键词（按检测优先级排列；「音乐剧」「话剧」要优先于泛化的「剧」）
_CATEGORY_HINTS = [
    ("话剧", ["话剧", "舞台剧"]),
    ("音乐剧", ["音乐剧"]),
    ("芭蕾舞剧", ["芭蕾", "舞剧"]),
    ("戏曲", ["戏曲", "京剧", "昆曲", "越剧", "黄梅戏", "豫剧", "评剧", "川剧", "折子戏"]),
    ("相声", ["相声", "德云社"]),
    ("脱口秀", ["脱口秀", "开放麦", "单口喜剧"]),
    ("音乐节", ["音乐节", "草莓", "迷笛", "嘉年华"]),
    ("Livehouse", ["livehouse", "live house"]),
    ("演唱会", ["演唱会", "巡回", "巡演", "tour"]),
]


def _infer_category(title: str, artist: str, venue: str = "") -> str:
    """按标题 / 艺人 / 场馆里的关键词推断品类，推断不出回落「演唱会」。"""
    text = f"{title} {artist} {venue}".lower()
    for cat, keywords in _CATEGORY_HINTS:
        for k in keywords:
            if k.lower() in text:
                return cat
    return "演唱会"


def _normalize(item: dict) -> dict | None:
    """把单条模型抽取结果归一化为 Concert 字典；无效则返回 None。"""
    try:
        artist = (item.get("artist") or "").strip()
        title = (item.get("title") or item.get("name") or "").strip()
        if not title and not artist:
            return None
        if not title:
            title = artist
        city_raw = (item.get("city") or "").strip()
        city = _clean_city(city_raw)  # 归一化为短名，与前端筛选下拉口径一致
        venue = (item.get("venue") or "").strip()
        start_time = _parse_date(item.get("start_date") or "")
        if not start_time:
            return None  # 没有可解析日期的演出无法入库（状态/排序依赖日期）

        price_text = (item.get("price_text") or "").strip()
        status_raw = (item.get("status") or "").strip()
        # 状态最终由 upsert_concert 按日期统一计算；这里先给个初值
        today = datetime.now().date()
        status = "ended" if start_time.date() < today else "active"

        # 购票链接：跳大麦搜索（与策展清单一致），用艺人/演出名作为关键词
        kw = artist or title
        ticket_url = (
            "https://search.damai.cn/search.html?keyword="
            + urllib.parse.quote(kw)
        )

        desc_parts = [f"{title} 登陆 {city}{(' · ' + venue) if venue else ''}。"]
        if price_text:
            desc_parts.append(f"票价参考：{price_text} 元。")
        desc_parts.append("购票链接跳转大麦搜索（对标正规购票平台实时检索）。")
        description = "".join(desc_parts)

        # 去重键用「原始」城市拼接：避免归一化改写 city 后 source_id 变化导致重复插入
        raw = f"{title}|{city_raw}|{artist}"
        source_id = "ve_" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]

        # 品类：优先用模型返回的，其次按标题/艺人关键词推断。
        # 早期版本把这里写死成「演唱会」，导致无论检索什么品类，入库后都变成演唱会，
        # 系统的九大品类（话剧/音乐剧/相声…）永远只会显示随机数据。这里按关键词纠正。
        cat_raw = (item.get("category") or "").strip()
        if cat_raw in CATEGORIES:
            category = cat_raw
        else:
            category = _infer_category(title, artist, venue)
        if category not in CATEGORIES:
            category = "演唱会"

        return {
            "title": title,
            "artist": artist,
            "province": province_of(city) if city else "",
            "city": city,
            "venue": venue,
            "category": category,
            "price_tier": "",  # 国内源价格字段不固定，留空由前端显示「以官方为准」
            "start_time": start_time,
            "description": description,
            "poster_url": "",
            "platform": "火山引擎·对标大麦/猫眼",
            "ticket_url": ticket_url,
            "duration": "",
            "language": "中文",
            "status": status,
            "source": "volcengine",
            "source_id": source_id,
            # 场次与票价明细：与生成器一致，进入详情页即可看到日期与各座位票价
            "sessions": json.dumps(sessions_for(start_time), ensure_ascii=False),
            "price_tiers": json.dumps(price_tiers_for(category), ensure_ascii=False),
        }
    except Exception:
        return None


def fetch_domestic_concerts() -> list[dict]:
    """
    通过火山引擎联网搜索拉取国内实时演出，返回归一化后的 Concert 字典列表。
    任意异常（无 key / 网络失败 / 限流 / 解析失败）都安全降级为 []。
    """
    if not VOLCENGINE_ARK_API_KEY:
        return []
    results = []
    seen_ids = set()
    try:
        for q in VOLCENGINE_QUERIES:
            if len(results) >= VOLCENGINE_MAX_PER_SYNC:
                break
            text = _call_ark(q)
            for item in _extract_json_array(text):
                if not isinstance(item, dict):
                    continue
                norm = _normalize(item)
                if not norm:
                    continue
                if norm["source_id"] in seen_ids:
                    continue
                seen_ids.add(norm["source_id"])
                results.append(norm)
                if len(results) >= VOLCENGINE_MAX_PER_SYNC:
                    break
    except Exception as e:
        # 任何意外（限流 429、网络、JSON 异常）都返回已拿到的结果或空列表
        print(f"[domestic] 火山引擎同步异常（已降级）：{e}")
    return results
