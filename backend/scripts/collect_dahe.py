# -*- coding: utf-8 -*-
"""
大河票务网真实演出采集器（一次性工具脚本）

数据源：https://www.dahepiao.com/yanchupiaowu1/{分类}/?page=N
  - 列表页每页 15 场，标题形如「【武汉】2026黄龄巡回音乐会·武汉站」，城市直接可得
  - 详情页含固定表格：演出时间 / 演出场馆 / 演出票价，均为票务站真实在售/预售信息

产出：backend/scripts/real_concerts_dahe.json
"""
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collect_real_concerts import PROVINCE, guess_category, parse_date  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
BASE = "https://www.dahepiao.com"
# 分类路径 -> 默认品类（用于标题里没有品类关键词时兜底）
CATS = {
    "ych": None,        # 演唱会（按标题再细分）
    "hj": "话剧",
    "yyj": "音乐剧",
    "yyh": "演唱会",
    "xs": "相声",
    "wudao": "芭蕾舞剧",
    "xiqu": "戏曲",
}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real_concerts_dahe.json")
CITY_HINT = None  # 任意【城市】都收，后续按数据分布筛选


def get(url, timeout=18):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
        r = urllib.request.urlopen(req, timeout=timeout)
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        return b.decode("utf-8", "ignore")
    except Exception:
        return ""


def text_of(html):
    h = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    h = re.sub(r"<style[\s\S]*?</style>", " ", h, flags=re.I)
    h = re.sub(r"<br\s*/?>", "\n", h, flags=re.I)
    h = re.sub(r"</(p|div|li|h\d|tr|td)>", "\n", h, flags=re.I)
    t = re.sub(r"<[^>]+>", "|", h)
    t = t.replace("\u3000", " ").replace("&nbsp;", " ")
    t = re.sub(r"[ \t]+", " ", t)
    return t


def collect_list(cat):
    """枚举某分类下所有演出 (url, list_title)。"""
    out, page = [], 1
    while page <= 12:
        url = f"{BASE}/yanchupiaowu1/{cat}/" if page == 1 else f"{BASE}/yanchupiaowu1/{cat}/?page={page}"
        h = get(url)
        if not h:
            break
        items = re.findall(r'<a[^>]+href="(https://www\.dahepiao\.com/yanchupiaowu1/[a-z]+/\d+\.html)"[^>]*>([^<]{6,80})</a>', h)
        items = [(u, re.sub(r"\s+", " ", t).strip()) for u, t in items if t.strip() != "立即预订"]
        if not items:
            break
        out.extend(items)
        page += 1
        time.sleep(0.6)
    # 去重
    seen, uniq = set(), []
    for u, t in out:
        if u in seen:
            continue
        seen.add(u)
        uniq.append((u, t))
    return uniq


def parse_detail(url, list_title, default_cat):
    h = get(url)
    if not h:
        return None
    t = text_of(h)
    m = re.search(r"演出时间[：:|]*\s*(\d{4}-\d{2}-\d{2}[^|]{0,24})", t)
    if not m:
        return None
    start = parse_date(m.group(1))
    if not start or start < "2026-10-01":
        return None
    # 城市先从列表标题里取（【武汉】…），场馆清洗要用到
    city = ""
    cm = re.match(r"【([^】]{2,6})】", list_title)
    if cm:
        city = cm.group(1)
    venue = ""
    vm = re.search(r"演出场馆[：:|]*([\s\S]{0,60}?)(?:演出时长|演出票价|选择票价)", t)
    if vm:
        raw = re.sub(r"[|\s\xa0]+", "", vm.group(1))
        # 表格里常带城市前缀，如「武汉汉秀剧场」-> 去掉城市后更干净
        if city and raw.startswith(city):
            raw = raw[len(city):]
        venue = raw[:60]
    price_s = ""
    pm = re.search(r"演出票价[：:|]*\s*([^|\n]{2,60})", t)
    if pm:
        price_s = pm.group(1)
    prices = sorted({int(x) for x in re.findall(r"(\d{2,5})", price_s) if 50 <= int(x) <= 20000})

    title = re.sub(r"^【[^】]+】", "", list_title).strip()
    cat = default_cat or guess_category(title, venue)
    return {
        "title": title[:110],
        "artist": "",
        "city": city,
        "province": PROVINCE.get(city, ""),
        "venue": venue,
        "category": cat,
        "start_time": start,
        "sale_start_time": None,
        "price_list": prices,
        "price_text": re.sub(r"\s+", "", price_s)[:40],
        "source_url": url,
        "article": "大河票务",
    }


def main():
    all_items = []
    for cat, dcat in CATS.items():
        items = collect_list(cat)
        print(f"  分类 {cat}: {len(items)} 条")
        all_items.extend([(u, t, dcat) for u, t in items])

    print(f"\n待解析详情 {len(all_items)} 场…")
    rows = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = {pool.submit(parse_detail, u, t, dc): (u, t) for u, t, dc in all_items}
        done = 0
        for f in as_completed(futs):
            r = f.result()
            done += 1
            if r:
                rows.append(r)
            if done % 50 == 0:
                print(f"  {done}/{len(all_items)}，成功 {len(rows)}")

    # 去重：城市 + 标题前 14 字 + 日期
    seen, uniq = set(), []
    for r in sorted(rows, key=lambda x: x["start_time"]):
        k = (r["city"], re.sub(r"\W", "", r["title"])[:14], r["start_time"][:10])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    json.dump(uniq, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n成功 {len(rows)} → 去重 {len(uniq)} → {OUT}")
    import collections
    print("城市 Top15:", dict(collections.Counter(r["city"] for r in uniq).most_common(15)))
    print("品类:", dict(collections.Counter(r["category"] for r in uniq).most_common()))
    print("有场馆:", sum(1 for r in uniq if r["venue"]), "有票价:", sum(1 for r in uniq if r["price_list"]))


if __name__ == "__main__":
    main()
