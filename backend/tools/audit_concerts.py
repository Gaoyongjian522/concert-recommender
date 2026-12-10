# -*- coding: utf-8 -*-
"""演出真实性自检：确认库里每一场都来自真实数据源，而不是随机生成的假数据。

为什么要做这件事
----------------
这个项目早期用生成器造过种子数据（source=seed/generator），后来全部换成真实
抓取源。但「数据库里曾经有过假数据」这件事无法靠肉眼保证现在没有残留，所以
留一个可重复运行的审计脚本，随时能回答三个问题：

    1. 库里的演出分别来自哪些数据源？有没有不该出现的假数据源？
    2. 每场演出的字段是否完整、有没有明显可疑（时间没解析出来、场馆只有城市名、
       没有来源链接）？
    3. 抽样打开来源详情页，链接是否可达、页面标题是否和库里的标题对得上？

判定口径
--------
· 真实来源白名单：real_dahe / real_probe / real_news / real_cn / manual。
  其中 manual 是人工录入的演出，其余是各真实票务/资讯站点抓取。任何不在此
  列表的 source（如 seed / generator / fake / mock）都会被标记为「假数据」，
  审计直接判失败并列出 id。
· 来源链接抽检：只抽查「未来演出 + 有 source_url」的一小部分（默认 20 条，可用
  --sample 调）。并发发出 HEAD/GET 请求，检查 HTTP 状态、页面是否含演出相关信息、
  标题里的核心词是否能在页面正文里找到。网络请求失败只算「待复核」，不直接
  判定为假——站点反爬、临时下线都是正常现象。

用法
----
    python tools/audit_concerts.py                # 全量审计 + 抽 20 条链接
    python tools/audit_concerts.py --sample 0     # 只做本地审计，不发网络请求
    python tools/audit_concerts.py --sample 50    # 抽检 50 条
    python tools/audit_concerts.py --json out.json  # 同时把结果写成 JSON
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_DB = os.path.join(ROOT, "concert_rec.db")

# 允许出现在库里的数据源。任何白名单之外的 source 一律视为可疑/假数据。
REAL_SOURCES = {
    "real_dahe": "大河票务抓取",
    "real_probe": "全国定向探测抓取",
    "real_news": "演出资讯抓取",
    "real_cn": "中文票务聚合抓取",
    "manual": "人工录入（需人工核对来源）",
}

# 场馆过短（如只有「大剧院」「体育馆」）说明抓取时没拿到完整场馆名。
WEAK_VENUE_WORDS = {"大剧院", "体育馆", "音乐厅", "剧院", "场馆", "文化中心", "体育场"}

# 测试/占位数据：管理端 CRUD 冒烟测试容易把假演出留在库里，必须能被自检发现。
TEST_DATA_RE = re.compile(r"(冒烟|测试演出|test[_\s-]?show|占位|可删除|demo[_\s-]?show)", re.I)


def load_rows(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM concerts")]
    conn.close()
    return rows


def core_terms(title):
    """提取「艺人名 + 作品名」作为正文匹配词。

    早期版本机械地按 4 字切片，会把「汪苏泷明日世界」切成
    「汪苏泷明」「日世界世」这种跨词边界的碎片——正文里根本不存在，
    导致真实演出被误报成「标题不匹配」。这里只取自然语言里真实存在的词：
      · 作品名：《》「」“” 里的内容（如「房间里的大象」「属于我们的…」）；
      · 艺人名：去掉前导年份后，标题开头到第一个数字/括号/引号前的主体。
    """
    raw = title or ""
    terms = []
    # 作品名：书名号 / 引号中的内容
    for m in re.findall(r"[《「\"“]([^》」”\"]{2,12})[》」”\"]", raw):
        terms.append(m)
    # 艺人名：去前导年份，取开头到第一个数字/括号/引号/连字符前的主体
    head = re.sub(r"^\s*(?:20\d{2}|\d{1,2}[.月])", "", raw)
    head = re.split(r"[「《\"“'（(\-—·|\d]", head)[0].strip(" 　:：·-—")
    if len(head) >= 2:
        terms.append(head)
    # 兜底：连续中文 >= 2 字的第一段
    if not terms:
        m = re.search(r"[\u4e00-\u9fff]{2,}", raw)
        if m:
            terms.append(m.group(0))
    out = []
    for t in terms:
        t = t.strip()
        if 2 <= len(t) <= 12 and t not in out:
            out.append(t)
    return out


def check_link(row, timeout=12):
    """打开一条来源链接，返回可达性与标题匹配情况。"""
    url = (row.get("source_url") or "").strip()
    result = {
        "id": row.get("id"),
        "title": row.get("title", "")[:40],
        "url": url[:90],
        "status": "no_url",
        "http": None,
        "title_match": None,
        "note": "",
    }
    if not url:
        return result
    try:
        host = urlparse(url).netloc
        req = Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read(20000).decode("utf-8", "ignore")
            result["http"] = resp.status
        # 页面 <title> 是演出名最集中的地方，单独提取出来一起匹配，
        # 避免正文被导航/JS 占位淹没了关键词。
        page_title = re.search(r"<title[^>]*>([^<]*)", body, re.I)
        hay = (page_title.group(1) if page_title else "") + " " + body
        terms = core_terms(row.get("title", ""))
        hit = sum(1 for t in terms if t and t in hay)
        result["title_match"] = bool(terms) and hit >= 1
        result["status"] = "ok" if result["title_match"] else "title_mismatch"
        if not result["title_match"]:
            result["note"] = f"页面可达但正文未命中核心词 {terms[:3]}"
    except Exception as e:  # noqa: BLE001
        result["status"] = "unreachable"
        result["note"] = f"{type(e).__name__}: {str(e)[:60]}"
    return result


def audit(rows, sample_n=20):
    rep = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "total": len(rows)}

    # 1) 来源分布与假数据检测
    src = Counter(r.get("source") or "(空)" for r in rows)
    rep["sources"] = dict(src)
    fake = [r["id"] for r in rows if (r.get("source") or "") not in REAL_SOURCES]
    # 即便来源在白名单里，标题含「测试/占位/可删除」的也视为假数据
    test_rows = [r["id"] for r in rows if TEST_DATA_RE.search(r.get("title") or "")]
    fake = sorted(set(fake) | set(test_rows))
    rep["fake_data_ids"] = fake

    # 2) 字段完整度与可疑记录
    now = datetime.now()
    no_url, bad_time, weak_venue, no_price, no_poster = [], [], [], [], []
    for r in rows:
        rid = r["id"]
        if not (r.get("source_url") or "").strip():
            no_url.append(rid)
        st = r.get("start_time")
        if st is None or (hasattr(st, "hour") and st.hour == 0 and st.minute == 0):
            bad_time.append(rid)
        v = (r.get("venue") or "").strip()
        if not v or v in WEAK_VENUE_WORDS:
            weak_venue.append(rid)
        if not (r.get("price_tier") or "").strip() and not (r.get("price_tiers") or "").strip():
            no_price.append(rid)
        if not (r.get("poster_url") or "").strip():
            no_poster.append(rid)
    rep["completeness"] = {
        "no_source_url": len(no_url),
        "time_not_parsed": len(bad_time),
        "weak_venue": len(weak_venue),
        "no_price": len(no_price),
        "no_poster": len(no_poster),
    }
    rep["suspect_ids"] = {
        "no_source_url": no_url[:60],
        "time_not_parsed": bad_time[:60],
        "weak_venue": weak_venue[:60],
    }

    # 3) 来源链接抽检（只查未来、有链接的演出）
    candidates = [r for r in rows
                  if (r.get("source_url") or "").strip()
                  and (r.get("start_time") is None or str(r["start_time"]) > str(now))]
    sample = candidates[:sample_n] if sample_n else []
    links = []
    if sample:
        with cf.ThreadPoolExecutor(max_workers=8) as ex:
            links = list(ex.map(check_link, sample))
    rep["link_sample"] = {
        "checked": len(links),
        "ok": sum(1 for x in links if x["status"] == "ok"),
        "title_mismatch": sum(1 for x in links if x["status"] == "title_mismatch"),
        "unreachable": sum(1 for x in links if x["status"] == "unreachable"),
        "details": links,
    }

    # 4) 总体结论
    hard_fail = bool(fake)
    rep["verdict"] = {
        "pass": not hard_fail,
        "reason": ("发现假数据来源：" + str(fake[:20])) if hard_fail
                  else "全部演出均来自真实数据源白名单",
        "note": ("链接抽检中 unreachable 属于待复核（反爬/站点临时下线），"
                 "不等同于假数据；本地字段缺失仅影响展示完整度。"),
    }
    return rep


def print_report(rep):
    print("=" * 68)
    print("演出真实性自检报告", rep["generated_at"])
    print("=" * 68)
    print(f"演出总数：{rep['total']}")
    print("\n[1] 数据来源分布")
    for s, n in sorted(rep["sources"].items(), key=lambda x: -x[1]):
        flag = "OK" if s in REAL_SOURCES else "!! 假数据"
        print(f"  {flag:8s} {s:12s} {n}")
    print(f"  假数据记录：{len(rep['fake_data_ids'])} 条 "
          f"{rep['fake_data_ids'][:10]}")

    print("\n[2] 字段完整度 / 可疑记录")
    for k, v in rep["completeness"].items():
        print(f"  {k:18s} {v}")
    print("  可疑 id 示例：")
    for k, v in rep["suspect_ids"].items():
        print(f"    {k:18s} {v[:8]}")

    ls = rep["link_sample"]
    print(f"\n[3] 来源链接抽检（{ls['checked']} 条）")
    print(f"  标题匹配 {ls['ok']} / 不匹配 {ls['title_mismatch']} / 不可达 {ls['unreachable']}")
    for d in ls["details"]:
        if d["status"] != "ok":
            print(f"    id={d['id']} [{d['status']}] {d['title']} — {d['note']}")

    v = rep["verdict"]
    print("\n" + "=" * 68)
    print(f"结论：{'通过' if v['pass'] else '未通过'} — {v['reason']}")
    print(f"说明：{v['note']}")
    print("=" * 68)


def main():
    ap = argparse.ArgumentParser(description="演出真实性自检")
    ap.add_argument("--db", default=DEFAULT_DB, help="SQLite 数据库路径")
    ap.add_argument("--sample", type=int, default=20, help="抽检来源链接条数，0 表示不查网络")
    ap.add_argument("--json", help="把完整结果写成 JSON 文件")
    args = ap.parse_args()

    rows = load_rows(args.db)
    rep = audit(rows, args.sample)
    print_report(rep)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print(f"\nJSON 已写入 {args.json}")
    return 0 if rep["verdict"]["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
