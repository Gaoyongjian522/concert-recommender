# -*- coding: utf-8 -*-
"""城市定向检索 —— 开通后的一次性验收脚本（会产生真实费用，慎跑）。

与 app/data/city_probe.py 的区别：
    city_probe 只返回文本，拿不到 token 用量；本脚本为了核对「到底花多少钱」，
    自己构造同样的请求体（参数与 city_probe 完全一致），额外把 usage 打出来。

    ⚠ 不写台账、不写数据库，纯只读验收，跑完不会污染 .probe_state.json。

用法：
    python scripts/probe_check.py                 # 默认福州/厦门/泉州
    python scripts/probe_check.py 宁德 三明        # 指定城市
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime

# 允许以 `python scripts/probe_check.py` 方式直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import (  # noqa: E402
    VOLCENGINE_ARK_API_KEY,
    VOLCENGINE_BASE_URL,
    VOLCENGINE_MAX_OUTPUT_TOKENS,
    VOLCENGINE_MODEL,
)
from app.data.domestic import (  # noqa: E402
    SYSTEM_PROMPT,
    _extract_json_array,
    _extract_text,
    _normalize,
)
from app.data.city_probe import QUERY_TMPL, _accept, _month_window  # noqa: E402


def _call(query: str, timeout: int = 180):
    """发一次请求，返回（文本, usage 字典, 耗时秒）。请求体与 _call_ark 保持一致。"""
    body = {
        "model": VOLCENGINE_MODEL,
        "tools": [{"type": "web_search"}],
        "thinking": {"type": "disabled"},
        "max_output_tokens": VOLCENGINE_MAX_OUTPUT_TOKENS,
        "input": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": query},
        ],
    }
    req = urllib.request.Request(
        VOLCENGINE_BASE_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {VOLCENGINE_ARK_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", "ignore"))
    return _extract_text(payload), payload.get("usage") or {}, time.time() - t0


def main() -> int:
    cities = sys.argv[1:] or ["福州", "厦门", "泉州"]
    ym = _month_window()
    print(f"模型 {VOLCENGINE_MODEL} / 时间窗 {ym} / 城市 {cities}\n")

    total_in = total_out = total_search = 0
    total_ok = 0

    for city in cities:
        try:
            text, usage, cost_s = _call(QUERY_TMPL.format(city=city, ym=ym))
        except Exception as e:
            print(f"[{city}] 调用失败：{e}\n")
            continue

        tin = int(usage.get("input_tokens") or 0)
        tout = int(usage.get("output_tokens") or 0)
        # 插件模式下联网检索次数出现在 usage.details / tool_usage 里，字段名不稳定，兜底为 1
        tsearch = int(usage.get("web_search_calls") or 0)
        total_in, total_out, total_search = total_in + tin, total_out + tout, total_search + tsearch

        rows, titles = 0, []
        for raw in _extract_json_array(text):
            if not isinstance(raw, dict):
                continue
            item = _normalize(raw)
            if not _accept(item, city):
                continue
            rows += 1
            st = item.get("start_time")
            titles.append(
                f"    · {item.get('title', '')[:28]} | {item.get('venue', '')[:16]} | "
                f"{st.strftime('%Y-%m-%d') if isinstance(st, datetime) else '?'}"
            )
        total_ok += rows

        print(f"[{city}] 耗时 {cost_s:.1f}s | tokens in={tin} out={tout} | 通过校验 {rows} 场")
        for t in titles[:5]:
            print(t)
        if rows > 5:
            print(f"    … 另有 {rows - 5} 场")
        print()

    print("─" * 56)
    print(f"合计：{len(cities)} 次调用 / in {total_in} + out {total_out} tokens / 收录 {total_ok} 场")
    print(f"联网检索：{total_search or len(cities)} 次（月免费额度 2 万次内为 0 元）")
    print("注：金额请以火山控制台账单为准；本脚本不写台账、不入库。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
