# -*- coding: utf-8 -*-
"""
真实演出数据入库脚本（一次性迁移）

做三件事：
1. 合并两个真实数据源并清洗：
   - real_concerts_dahe.json（大河票务，282 场，含场馆/票价/官方海报页）
   - real_concerts_news.json（各地官方发布类稿件，46 场，含「开售时间」，用于预售态）
   重复时优先保留带开售时间的那条。
2. 替换 concerts 表：清掉此前 238 条由大模型生成的记录。
3. 按新演出重建用户行为/评分（协同过滤需要交互数据）与标签表。

用法：python backend/scripts/import_real_concerts.py [--keep N]
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
import random
from datetime import datetime, timedelta
from collections import Counter, defaultdict
from urllib.parse import quote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
DB = os.path.join(BACKEND, "concert_rec.db")

# 资讯类来源：这类 source_url 是新闻稿，不能当购票链接用
NEWS_HOSTS = {
    "news.qq.com", "new.qq.com", "c.m.163.com", "m.163.com",
    "ent.sina.com.cn", "sina.com.cn", "sohu.com", "ifeng.com",
    "baijiahao.baidu.com", "zhihu.com", "douban.com",
}
DAMAI_SEARCH = "https://search.damai.cn/search.html?keyword="


def _ticket_url_of(r):
    """购票链接：资讯来源退回大麦搜索直达，其余沿用原链接。

    为什么不能直接用 source_url：新闻数据（real_concerts_news.json）的
    source_url 是稿件地址，入库后会变成「平台写着大麦网、点购票却跳到一篇
    新闻」的脏数据。这里按艺人名拼大麦搜索页，source_url 仍单独存一份用于溯源。
    """
    url = r.get("source_url") or ""
    if urlparse(url).netloc in NEWS_HOSTS:
        kw = (r.get("artist") or r.get("title") or "").strip()
        kw = re.sub(r"[【\[（(].*?[】\]）)]", "", kw).strip()
        if " " in kw:
            kw = kw.split(" ")[0]
        return DAMAI_SEARCH + quote(kw) if kw else url
    return url

CITY_PROVINCE = {
    "北京": "北京", "上海": "上海", "广州": "广东", "深圳": "广东", "成都": "四川",
    "杭州": "浙江", "武汉": "湖北", "西安": "陕西", "南京": "江苏", "重庆": "重庆",
    "长沙": "湖南", "郑州": "河南", "苏州": "江苏", "天津": "天津", "厦门": "福建",
    "福州": "福建", "合肥": "安徽", "济南": "山东", "青岛": "山东", "沈阳": "辽宁",
    "大连": "辽宁", "哈尔滨": "黑龙江", "长春": "吉林", "石家庄": "河北", "太原": "山西",
    "南昌": "江西", "南宁": "广西", "昆明": "云南", "贵阳": "贵州", "兰州": "甘肃",
    "银川": "宁夏", "西宁": "青海", "乌鲁木齐": "新疆", "呼和浩特": "内蒙古",
    "无锡": "江苏", "常州": "江苏", "南通": "江苏", "徐州": "江苏", "扬州": "江苏",
    "宁波": "浙江", "温州": "浙江", "绍兴": "浙江", "嘉兴": "浙江", "金华": "浙江",
    "佛山": "广东", "东莞": "广东", "珠海": "广东", "中山": "广东", "惠州": "广东",
    "汕头": "广东", "洛阳": "河南", "驻马店": "河南", "新乡": "河南", "南阳": "河南",
    "临沂": "山东", "菏泽": "山东", "烟台": "山东", "潍坊": "山东", "淄博": "山东",
    "唐山": "河北", "保定": "河北", "廊坊": "河北", "邯郸": "河北",
    "泉州": "福建", "莆田": "福建", "漳州": "福建", "景德镇": "江西", "赣州": "江西",
    "九江": "江西", "上饶": "江西", "盐城": "江西", "株洲": "湖南", "衡阳": "湖南",
    "宜昌": "湖北", "襄阳": "湖北", "柳州": "广西", "桂林": "广西", "宜春": "江西",
    "宿迁": "江苏", "泰州": "江苏", "镇江": "江苏", "淮安": "江苏", "连云港": "江苏",
    "湖州": "浙江", "台州": "浙江", "丽水": "浙江", "衢州": "浙江",
    "香港": "香港", "澳门": "澳门",
}
OVERSEAS = ("奥克兰", "悉尼", "墨尔本", "东京", "首尔", "曼谷", "新加坡", "吉隆坡", "伦敦", "巴黎")
JUNK_PREFIX = re.compile(r"^(演出名称|演出项目|演出名|✅|⭐️|🎫|📆|⏰|📍|\s)+[：:]?\s*")
CUT_WORDS = ("演唱会", "巡回", "巡演", "音乐会", "音乐剧", "话剧", "相声", "脱口秀",
             "戏曲", "音乐节", "巡礼", "专场", "LIVE", "Live", "live")


def clean_title(t):
    t = JUNK_PREFIX.sub("", (t or "").strip())
    t = re.sub(r"^【[^】]{1,8}】", "", t)
    t = re.sub(r"[✅⭐️🎫📆⏰📍]", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -—·|")
    return t[:110]


def parse_artist(title, city):
    """从标题里剥出艺人/演出主体名。"""
    t = clean_title(title)
    t = re.sub(rf"^{city}[·\-—]?", "", t)
    t = re.sub(r"^\d{4}年?", "", t)
    t = re.sub(r"^(国缘\w+——)?", "", t)
    # 截到第一个"品类/巡演"词
    cut = len(t)
    for w in CUT_WORDS:
        i = t.find(w)
        if 0 < i < cut:
            cut = i
    a = t[:cut]
    a = re.split(r"[《【「“]", a)[0]
    a = a.strip(" -—·:：")
    # 太短或明显不是名字的，回退用标题
    if len(a) < 2:
        a = t[:16]
    return a[:40]


def price_tier_of(prices):
    if not prices:
        return "中"
    p = min(prices)
    return "低" if p < 300 else ("中" if p < 800 else "高")


def build_sessions(start_time):
    dt = datetime.strptime(start_time, "%Y-%m-%d %H:%M")
    wd = "周" + "一二三四五六日"[dt.weekday()]
    return json.dumps([{
        "date": dt.strftime("%Y-%m-%d"), "weekday": wd,
        "time": dt.strftime("%H:%M"), "note": ""
    }], ensure_ascii=False)


def build_price_tiers(prices):
    if not prices:
        return "[]"
    mid = prices[len(prices) // 2] if prices else 0
    return json.dumps([{
        "zone": f"票档{i + 1}（{p}元）",
        "area": "看台" if p < mid else "内场",
        "price": p,
        "note": "",
    } for i, p in enumerate(prices)], ensure_ascii=False)


def norm_record(r, source_tag):
    title = clean_title(r.get("title"))
    city = (r.get("city") or "").strip()
    if not title or not city or city not in CITY_PROVINCE:
        return None
    if any(c in city for c in OVERSEAS):
        return None
    venue = (r.get("venue") or "").strip()
    prices = r.get("price_list") or []
    if not venue or not prices:
        return None
    start = (r.get("start_time") or "").strip()
    if not start:
        return None
    if start < datetime.now().strftime("%Y-%m-%d %H:%M"):
        return None  # 已结束的不入库
    artist = r.get("artist") or parse_artist(title, city)
    if not artist or len(artist) < 2:
        artist = parse_artist(title, city)
    return {
        "title": title,
        "artist": artist,
        "city": city,
        "province": CITY_PROVINCE[city],
        "venue": venue,
        "category": r.get("category") or "演唱会",
        "start_time": start,
        "sale_start_time": r.get("sale_start_time"),
        "price_list": prices,
        "price_tier": price_tier_of(prices),
        "source_url": r.get("source_url", ""),
        "source": source_tag,
        "platform": "大河票务" if source_tag == "real_dahe" else "大麦网",
    }


def load():
    news = json.load(open(os.path.join(HERE, "real_concerts_news.json"), encoding="utf-8"))
    dahe = json.load(open(os.path.join(HERE, "real_concerts_dahe.json"), encoding="utf-8"))

    merged = {}
    for r in dahe:
        n = norm_record(r, "real_dahe")
        if n:
            merged[(n["city"], re.sub(r"\W", "", n["title"])[:12], n["start_time"][:10])] = n
    # 新闻源优先覆盖（它带开售时间，能体现「预售」状态）
    for r in news:
        n = norm_record(r, "real_news")
        if n:
            merged[(n["city"], re.sub(r"\W", "", n["title"])[:12], n["start_time"][:10])] = n
    return list(merged.values())


def select(rows, keep=200):
    """按「重点城市 + 品类均衡 + 时间分布」挑出 keep 场。"""
    major = ["北京", "上海", "广州", "深圳", "成都", "杭州", "武汉", "西安",
             "南京", "重庆", "长沙", "郑州", "苏州", "天津", "厦门", "青岛", "合肥"]
    rows.sort(key=lambda x: (
        0 if x["city"] in major else 1,
        0 if x.get("sale_start_time") else 1,
        x["start_time"],
    ))
    picked, seen_cat = [], Counter()
    # 第一轮：重点城市，每城最多 16 场，品类不限
    for r in rows:
        if len(picked) >= keep:
            break
        if r["city"] not in major:
            continue
        if seen_cat[("city", r["city"])] >= 16:
            continue
        picked.append(r)
        seen_cat[("city", r["city"])] += 1
    # 第二轮：补齐品类（话剧院线类通常在小城市，按品类抓）
    for cat in ["话剧", "音乐剧", "芭蕾舞剧", "戏曲", "音乐节", "Livehouse"]:
        need = 12 - sum(1 for x in picked if x["category"] == cat)
        if need <= 0:
            continue
        for r in rows:
            if len(picked) >= keep or need <= 0:
                break
            if r["category"] == cat and r not in picked:
                picked.append(r)
                need -= 1
    # 第三轮：还不够就按时间顺序补
    for r in rows:
        if len(picked) >= keep:
            break
        if r not in picked:
            picked.append(r)
    return picked


def migrate_schema(con):
    cur = con.cursor()
    cols = {r[1] for r in cur.execute("PRAGMA table_info(concerts)").fetchall()}
    adds = {
        "sale_start_time": "DATETIME",
        "source_url": "VARCHAR(512) DEFAULT ''",
        "verified": "INTEGER DEFAULT 0",
        "sale_platform": "VARCHAR(64) DEFAULT ''",
    }
    for c, t in adds.items():
        if c not in cols:
            cur.execute(f"ALTER TABLE concerts ADD COLUMN {c} {t}")
            print(f"  + 新增字段 {c}")
    con.commit()


def main():
    keep = 200
    if "--keep" in sys.argv:
        keep = int(sys.argv[sys.argv.index("--keep") + 1])

    rows = load()
    print(f"合并去重后可入库：{len(rows)} 场")
    picked = select(rows, keep)
    print(f"按重点城市/品类均衡选出：{len(picked)} 场")

    con = sqlite3.connect(DB)
    migrate_schema(con)
    cur = con.cursor()

    old = cur.execute("select count(*) from concerts").fetchone()[0]
    cur.execute("delete from behaviors")
    cur.execute("delete from ratings")
    cur.execute("delete from concert_tags")
    cur.execute("delete from concerts")
    # 该表主键是 INTEGER 主键（非 AUTOINCREMENT），没有 sqlite_sequence，无需重置自增
    print(f"已清空旧数据：{old} 场演出 + 全部行为/评分")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    inserted = []
    for r in picked:
        sid = "real_" + hashlib.md5(f"{r['city']}{r['title']}{r['start_time']}".encode()).hexdigest()[:12]
        platform = r["platform"]
        ticket_url = _ticket_url_of(r)
        cur.execute("""
            insert into concerts
            (title, artist, province, city, venue, category, price_tier, start_time,
             description, poster_url, platform, ticket_url, duration, language,
             status, source, source_id, sessions, price_tiers,
             sale_start_time, source_url, verified, sale_platform)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            r["title"], r["artist"], r["province"], r["city"], r["venue"],
            r["category"], r["price_tier"], r["start_time"] + ":00",
            "", "", platform, ticket_url, "", "",
            "active", r["source"], sid,
            build_sessions(r["start_time"]), build_price_tiers(r["price_list"]),
            r.get("sale_start_time"), r["source_url"], 1, platform,
        ))
        inserted.append((cur.lastrowid, r))

    # ---- 重建标签 ----
    for cid, r in inserted:
        for tt, tv in (("artist", r["artist"]), ("city", r["city"]),
                       ("category", r["category"]), ("price_tier", r["price_tier"])):
            if tv:
                cur.execute("insert into concert_tags (concert_id, tag_type, tag_value) values (?,?,?)",
                            (cid, tt, tv))

    # ---- 重建用户行为/评分（协同过滤需要交互）----
    users = cur.execute("select id, city from users").fetchall()
    ids = [c[0] for c in inserted]
    by_city = defaultdict(list)
    by_cat = defaultdict(list)
    for cid, r in inserted:
        by_city[r["city"]].append(cid)
        by_cat[r["category"]].append(cid)

    random.seed(42)
    n_beh = n_rate = 0
    for uid, ucity in users:
        n_act = random.randint(8, 22)
        pool = []
        if ucity in by_city:
            pool += by_city[ucity] * 3            # 偏好同城
        pool += by_cat["演唱会"] * 2
        pool += ids
        picks = random.sample(pool, min(n_act, len(pool)))
        uniq = sorted(set(picks))
        picks = random.sample(uniq, min(len(uniq), n_act))
        for cid in picks:
            bt = random.choices(["click", "favorite", "buy"], weights=[0.72, 0.2, 0.08])[0]
            cur.execute("insert into behaviors (user_id, concert_id, behavior_type, created_at) values (?,?,?,?)",
                        (uid, cid, bt, now))
            n_beh += 1
            if bt in ("favorite", "buy") and random.random() < 0.5:
                cur.execute("insert into ratings (user_id, concert_id, score, created_at) values (?,?,?,?)",
                            (uid, cid, round(random.uniform(3.5, 5.0), 1), now))
                n_rate += 1
    con.commit()

    print(f"已入库 {len(inserted)} 场；重建行为 {n_beh} 条、评分 {n_rate} 条")
    print("城市分布:", dict(Counter(r["city"] for _, r in inserted).most_common(12)))
    print("品类分布:", dict(Counter(r["category"] for _, r in inserted).most_common()))
    print("预售态（有开售时间且未到）:", sum(
        1 for _, r in inserted if r.get("sale_start_time") and r["sale_start_time"] > now[:16]))
    con.close()


if __name__ == "__main__":
    main()
