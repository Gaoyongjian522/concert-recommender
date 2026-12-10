# -*- coding: utf-8 -*-
"""
真实演出采集器（一次性工具脚本）

数据来源：各地「本地宝」演出资讯栏目（bj/cd/sh/gz/sz/hz/wh/xa/nj/cq/cs/zz/su/tj .bendibao.com）
这些页面由各地编辑整理自大麦/猫眼等票务平台的公开开票信息，字段固定：
    演出日期：2026年12月31日19:00周四
    演出地点：国家体育馆
    门票信息：380-780元
    抢票时间：11月13日11:00

采集策略：
  1. 枚举各城市 /xiuxian/ 列表页（含分页），挑出演出相关文章
  2. 抓正文，按「演出日期/演出时间」分段，逐段抽取标题、场馆、票价、开售时间
  3. 归一化城市/省份/品类，推断开售年份，输出 JSON（含 source_url 原文链接）

产出：backend/scripts/real_concerts.json
"""
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

CITIES = {
    "北京": "bj", "上海": "sh", "广州": "gz", "深圳": "sz", "成都": "cd",
    "杭州": "hz", "武汉": "wh", "西安": "xa", "南京": "nj", "重庆": "cq",
    "长沙": "cs", "郑州": "zz", "苏州": "su", "天津": "tj",
}
PROVINCE = {
    "北京": "北京", "上海": "上海", "广州": "广东", "深圳": "广东", "成都": "四川",
    "杭州": "浙江", "武汉": "湖北", "西安": "陕西", "南京": "江苏", "重庆": "重庆",
    "长沙": "湖南", "郑州": "河南", "苏州": "江苏", "天津": "天津",
}
KEYWORD = ("演唱会", "开票", "音乐剧", "话剧", "相声", "脱口秀", "音乐节", "戏曲", "芭蕾", "演出")
SKIP = ("审批", "通过", "座位图", "歌单", "交通", "攻略", "退票", "抢票攻略", "怎么去", "酒店")

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real_concerts.json")


def get(url, timeout=18):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9", "Accept-Encoding": "gzip"})
        r = urllib.request.urlopen(req, timeout=timeout)
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        return b.decode("utf-8", "ignore")
    except Exception:
        return ""


def list_articles(city, sub):
    """枚举某城市演出资讯文章 (url, title)。"""
    out, seen = [], set()
    for page in range(1, 4):  # 最多 3 页
        url = f"https://{sub}.bendibao.com/xiuxian/" if page == 1 else f"https://{sub}.bendibao.com/xiuxian/index_{page}.html"
        h = get(url)
        if not h:
            continue
        for m in re.finditer(r'<a[^>]+href="(https?://[a-z]+\.bendibao\.com/[^"]*?/\d{5,}\.shtm?)"[^>]*>([\s\S]{0,600}?)</a>', h):
            u, raw = m.group(1), m.group(2)
            title = re.sub(r"<[^>]+>", " ", raw)
            title = re.sub(r"\s+", " ", title).strip()
            if not title or u in seen:
                continue
            if not any(k in title for k in KEYWORD):
                continue
            seen.add(u)
            out.append((u, title))
    return out


def article_text(url):
    h = get(url)
    if not h:
        return ""
    h = re.sub(r"<script[\s\S]*?</script>", " ", h, flags=re.I)
    h = re.sub(r"<style[\s\S]*?</style>", " ", h, flags=re.I)
    h = re.sub(r"<br\s*/?>", "\n", h, flags=re.I)
    h = re.sub(r"</(p|div|li|h\d|tr)>", "\n", h, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", h)
    t = t.replace("\u3000", " ").replace("&nbsp;", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t


# ---------- 字段解析 ----------
CAT_RULES = [
    ("音乐剧", "音乐剧"), ("话剧", "话剧"), ("相声", "相声"), ("脱口秀", "脱口秀"),
    ("音乐节", "音乐节"), ("戏曲", "戏曲"), ("京剧", "戏曲"), ("越剧", "戏曲"),
    ("昆曲", "戏曲"), ("芭蕾", "芭蕾舞剧"), ("舞剧", "芭蕾舞剧"),
]


def parse_date(s):
    """支持两种写法：
    '2026年12月31日19:00周四' / '11月27日至11月29日' -> 中文式（本地宝）
    '2026-12-05 周六 19:00' -> ISO 式（票务站）
    """
    s = s.replace(" ", "")
    # 先试 ISO：2026-12-05
    m0 = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m0:
        y, mo, d = int(m0.group(1)), int(m0.group(2)), int(m0.group(3))
        hm = re.search(r"(\d{1,2})[:：](\d{2})", s)
        hh, mm = (int(hm.group(1)), int(hm.group(2))) if hm else (19, 30)
        try:
            import datetime
            return datetime.datetime(y, mo, d, hh, mm).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return None
    m = re.search(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:[至\-—~](\d{1,2})月?(\d{1,2})日)?", s)
    if not m:
        return None
    y = int(m.group(1)) if m.group(1) else 2026
    mo, d = int(m.group(2)), int(m.group(3))
    hm = re.search(r"(\d{1,2})[:：](\d{2})", s)
    hh, mm = (int(hm.group(1)), int(hm.group(2))) if hm else (19, 30)
    try:
        import datetime
        return datetime.datetime(y, mo, d, hh, mm).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None


def parse_sale_time(s, now_year=2026):
    """'11月13日11:00' -> '2026-11-13 11:00'（月小于当前月则视为明年）"""
    s = s.replace(" ", "")
    m = re.search(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日?(\d{1,2})?[:：]?(\d{2})?", s)
    if not m:
        return None
    y = int(m.group(1)) if m.group(1) else now_year
    mo, d = int(m.group(2)), int(m.group(3))
    hh = int(m.group(4)) if m.group(4) else 12
    mm = int(m.group(5)) if m.group(5) else 0
    if not m.group(1) and mo < 11:  # 未写年份且月份已过 -> 下一年
        y += 1
    try:
        import datetime
        return datetime.datetime(y, mo, d, hh, mm).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None


def parse_prices(s):
    nums = [int(x) for x in re.findall(r"(\d{2,5})", s or "") if 50 <= int(x) <= 20000]
    return sorted(set(nums))


JUNK = re.compile(r"^(来源|购票|入口|或微信|在对话框|直接获取|和座位图|获取查看|↓↓↓|END|▌|声明|转发|问AI|MUSIC|📍|💴|🤳|👑|📆|⏰|🎫|关注|回复)")
MARK = re.compile(r"(📆|⏰|演出(?:日期|时间|场地|地点|票价|价格|信息)|开售|抢票|开票|门票)")


def clean_title(raw):
    """从一行文本里剥出演出名：去序号、emoji、上一条残留的「艺人 · 🎵城市·」前缀。"""
    t = raw.strip()
    t = re.sub(r"^[\d\s\.、]+", "", t)
    t = re.sub(r"^[·•\.\s🎵🎤📍⏰📆]+", "", t)
    t = re.sub(r"(图源|摄图网|来源)[：:].*$", "", t)
    t = MARK.split(t)[0]
    # 形如 "门尼 · 🎵北京·门尼【印·IN】..." 里，取 🎵 之后的部分
    if "🎵" in t:
        t = t.split("🎵")[-1]
    # 去掉 "北京·" 这类城市前缀
    t = re.sub(r"^(%s)[·\-—]" % "|".join(CITIES.keys()), "", t)
    t = re.sub(r"^[·•\s]+", "", t)
    t = re.sub(r"[\s\xa0]+", " ", t).strip(" ·-—:：|")
    return t[:90]


def pick_title(lines, idx, prefix):
    """优先用同一行的前缀；为空则往前回溯几行找最像标题的一句。"""
    t = clean_title(prefix)
    if len(t) >= 4:
        return t
    for j in range(idx - 1, max(-1, idx - 6), -1):
        cand = lines[j].strip()
        if not cand or len(cand) < 3 or JUNK.match(cand):
            continue
        if re.fullmatch(r"[\W\d_]+", cand):
            continue
        if re.search(r"演出|巡演|演唱会|音乐剧|话剧|相声|脱口秀|戏曲|音乐节|站$", cand):
            return clean_title(cand)
    return ""


def guess_category(title, venue):
    blob = (title or "") + (venue or "")
    for k, v in CAT_RULES:
        if k in blob:
            return v
    if re.search(r"livehouse|Livehouse|LIVEHOUSE|音乐空间|7LIVEHOUSE|Space|空间", venue or "", re.I):
        return "Livehouse"
    return "演唱会"


def load_vocab():
    """复用生成器里的真实艺人/剧目词表，用于从标题中精准识别演出主体。"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from app.data.generator import (MUSIC_ARTISTS, BANDS, CROSS_TALKERS,
                                        TALKERS, DRAMA_WORKS, MUSICAL_WORKS)
        names = set(MUSIC_ARTISTS) | set(BANDS) | set(CROSS_TALKERS) | set(TALKERS)
        return sorted(names, key=len, reverse=True)
    except Exception:
        return []


VOCAB = load_vocab()


def guess_artist(title, city):
    """优先用词表匹配（精准）；匹配不到再按标题前缀剥离。"""
    for name in VOCAB:
        if name and name in title:
            return name
    t = title
    t = re.sub(rf"^{city}[·\-—]?", "", t)
    t = re.sub(r"^\d{4}年?", "", t)
    t = re.sub(r"^[\d\s\.、]+", "", t)
    t = re.split(r"(《|【|“|「|\d{4}|演唱会|巡回|巡演|音乐会|音乐剧|话剧|相声|脱口秀|戏曲|音乐节)", t)[0]
    t = t.strip(" ·-—:：")
    return t[:24]


def extract(text, city, url, art_title):
    """按行解析：定位「演出时间/日期」行，向前取标题，向邻近行取场馆/票价/开售时间。

    说明：不同公众号稿件字段写法有差异（冒号两侧可能带空格、字段名有 场地/地点、
    票价/门票价格 等变体），这里统一用宽松正则匹配。
    """
    lines = [l.strip(" \t\xa0") for l in text.split("\n")]
    rows = []
    date_kw = re.compile(r"演出(?:日期|时间)\s*[：:]?\s*(.*)$")
    for i, line in enumerate(lines):
        m = date_kw.search(line)
        if not m:
            continue
        date_raw = (m.group(1) or "").strip()
        if len(re.sub(r"\D", "", date_raw)) < 4 and i + 1 < len(lines):
            date_raw += " " + lines[i + 1]      # 日期换行到下一行
        start = parse_date(date_raw)
        if not start or start < "2026-10-01":
            continue

        title = pick_title(lines, i, line[:m.start()])
        if len(title) < 4:
            continue
        # 稿件常见写法：上一行单独写艺人名，下一行才是「巡演名-城市站」，这里补回来
        lead_name = ""
        for j in range(i - 1, max(-1, i - 5), -1):
            cand = lines[j].strip()
            if not (2 <= len(cand) <= 10):
                continue
            if JUNK.match(cand):
                continue
            if re.search(r"演出|演唱会|巡演|时间|地点|场地|票价|来源|购票|中心|馆|场|剧院|看看|期待|攻略|等$", cand):
                continue
            if not re.fullmatch(r"[\u4e00-\u9fa5A-Za-z·\s]{2,12}", cand):
                continue
            lead_name = cand
            break
        if lead_name and lead_name not in title:
            title = f"{lead_name} {title}"

        window = "\n".join(lines[i:i + 12])
        # 艺人优先取「回复【艺人】」提示（本地宝类稿件必带，准确率最高）
        artist = lead_name or ""
        am = re.search(r"回复\s*【\s*([^】]{2,14})\s*】", window)
        if am:
            artist = re.sub(r"[\s\xa0]+", "", am.group(1))
        if not artist:
            artist = guess_artist(title, city)
        venue = ""
        vm = re.search(r"演出(?:地点|场地|场馆)\s*[：:]\s*([^\n]{2,50})", window)
        if not vm:
            vm = re.search(r"演出(?:地点|场地|场馆)\s*[：:]?\s*\n\s*([^\n]{2,50})", window)
        if vm:
            venue = re.sub(r"[\s\xa0]+", "", vm.group(1))[:60]
        price_s = ""
        pm = re.search(r"(?:门票(?:信息|价格)|演出票价|票价)\s*[：:]\s*([^\n]{2,60})", window)
        if pm:
            price_s = pm.group(1)
        sale_s = ""
        sm = re.search(r"(?:开售时间|抢票时间|开票时间)\s*[：:]\s*([^\n]{2,40})", window)
        if sm:
            sale_s = sm.group(1)
        else:
            mm = re.search(r"(?:开售时间|抢票时间|开票时间)\s*[：:]\s*\n\s*([^\n]{2,40})", window)
            if mm:
                sale_s = mm.group(1)

        rows.append({
            "title": title[:110],
            "artist": guess_artist(title, city),
            "city": city,
            "province": PROVINCE.get(city, ""),
            "venue": venue,
            "category": guess_category(title, venue),
            "start_time": start,
            "sale_start_time": parse_sale_time(sale_s) if sale_s else None,
            "price_list": parse_prices(price_s),
            "price_text": re.sub(r"[\s\xa0]+", "", price_s.strip()),
            "source_url": url,
            "article": art_title[:60],
        })
    return rows


def main():
    arts = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(list_articles, c, s): c for c, s in CITIES.items()}
        for f in as_completed(futs):
            city = futs[f]
            got = f.result()
            print(f"  {city}: {len(got)} 篇候选")
            arts.extend([(city, u, t) for u, t in got])

    print(f"\n候选文章共 {len(arts)} 篇，开始抓正文…")
    rows = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(article_text, u): (c, u, t) for c, u, t in arts}
        done = 0
        for f in as_completed(futs):
            city, u, t = futs[f]
            txt = f.result()
            done += 1
            if txt:
                rows.extend(extract(txt, city, u, t))
            if done % 20 == 0:
                print(f"  {done}/{len(arts)} 篇，累计解析 {len(rows)} 条")

    # 去重：同城 + 同标题前 16 字 + 同日期
    seen, uniq = set(), []
    for r in sorted(rows, key=lambda x: x["start_time"]):
        k = (r["city"], re.sub(r"\W", "", r["title"])[:16], r["start_time"][:10])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    json.dump(uniq, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n完成：解析 {len(rows)} 条 → 去重后 {len(uniq)} 条 → {OUT}")
    import collections
    print("城市分布:", dict(collections.Counter(r["city"] for r in uniq).most_common()))
    print("品类分布:", dict(collections.Counter(r["category"] for r in uniq).most_common()))
    print("有场馆:", sum(1 for r in uniq if r["venue"]), " 有开售时间:", sum(1 for r in uniq if r["sale_start_time"]))
    print("\n样例 5 条:")
    for r in uniq[:5]:
        print("  ", r["start_time"], "|", r["city"], "|", r["title"][:38], "|", r["venue"][:20], "|", r["price_text"][:20], "| 开售", r["sale_start_time"])


if __name__ == "__main__":
    main()
