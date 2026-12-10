# -*- coding: utf-8 -*-
"""
本地宝移动端演出采集器（一次性工具脚本）

为什么用移动端：PC 站（xx.bendibao.com）已对脚本访问做了拦截，移动端
（m.bendibao.com/show{id}.html）仍可正常访问，且每页正好是一场演出的详情页，
字段齐全（演出项目/演出时间/演出地点/开票时间/票价/购票平台）。

采集方式：从少量种子页出发广度优先（每页底部有 10+ 条「相关演出」链接），
只跟进标题含演出关键词的页面，抓取到指定数量后停止。

产出：backend/scripts/real_concerts_mobile.json
"""
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collect_real_concerts import extract, PROVINCE  # noqa: E402

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
SEEDS = ["1015445", "1015447"]
KW = ("演唱会", "音乐剧", "话剧", "相声", "脱口秀", "音乐节", "戏曲", "舞剧", "巡回")
BAD = ("交通", "攻略", "美食", "门票多少钱", "酒店", "天气", "景点", "考试", "社保")
MAX_PAGES = int(os.environ.get("MAX_PAGES", "600"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real_concerts_mobile.json")


def get(url, timeout=15):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
        r = urllib.request.urlopen(req, timeout=timeout)
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        return b.decode("utf-8", "ignore")
    except Exception:
        return ""


def plain(html):
    h = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    h = re.sub(r"<style[\s\S]*?</style>", " ", h, flags=re.I)
    h = re.sub(r"<br\s*/?>", "\n", h, flags=re.I)
    h = re.sub(r"</(p|div|li|h\d|tr|td)>", "\n", h, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", h)
    t = t.replace("\u3000", " ").replace("&nbsp;", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t


def city_of(title):
    m = re.search(r"-\s*([\u4e00-\u9fa5]{2,4})本地宝", title)
    if not m:
        return "", ""
    c = m.group(1)
    return c, PROVINCE.get(c, "")


def main():
    seen = set(SEEDS)
    queue = deque(SEEDS)
    records, fetched = [], 0
    t0 = time.time()

    while queue and fetched < MAX_PAGES:
        batch = []
        while queue and len(batch) < 8:
            sid = queue.popleft()
            batch.append(sid)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(get, f"https://m.bendibao.com/show{sid}.html"): sid for sid in batch}
            for f in as_completed(futs):
                sid = futs[f]
                h = f.result()
                fetched += 1
                if not h:
                    continue
                tm = re.search(r"<title>([^<]+)</title>", h)
                title = tm.group(1).strip() if tm else ""
                if not any(k in title for k in KW) or any(b in title for b in BAD):
                    continue
                city, prov = city_of(title)
                if city:
                    rows = extract(plain(h), city, f"https://m.bendibao.com/show{sid}.html", title)
                    for r in rows:
                        r["province"] = prov
                    records.extend(rows)
                # 入队相关演出页
                for nid in re.findall(r'/show(\d{5,})\.html', h):
                    if nid not in seen:
                        seen.add(nid)
                        queue.append(nid)

        if fetched % 40 == 0:
            print(f"  已抓 {fetched} 页，累计 {len(records)} 条，待抓 {len(queue)}，{time.time()-t0:.0f}s")

    # 去重：城市 + 标题前 14 字 + 日期
    seenk, uniq = set(), []
    for r in sorted(records, key=lambda x: x["start_time"]):
        k = (r["city"], re.sub(r"\W", "", r["title"])[:14], r["start_time"][:10])
        if k in seenk:
            continue
        seenk.add(k)
        uniq.append(r)

    json.dump(uniq, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n抓取 {fetched} 页 → 解析 {len(records)} 条 → 去重 {len(uniq)} 条 → {OUT}")
    import collections
    print("城市:", dict(collections.Counter(r["city"] for r in uniq).most_common()))
    print("品类:", dict(collections.Counter(r["category"] for r in uniq).most_common()))
    print("有票价:", sum(1 for r in uniq if r["price_list"]), " 有开售时间:", sum(1 for r in uniq if r["sale_start_time"]))


if __name__ == "__main__":
    main()
