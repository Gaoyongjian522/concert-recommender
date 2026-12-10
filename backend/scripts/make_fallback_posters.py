# -*- coding: utf-8 -*-
"""
专属海报生成：为「没有官方海报」以及「与同巡演其它场次共用一张官方图」的场次
生成信息排版海报（SVG），并重建 frontend/src/concert-posters.js。

为什么要做这件事：
  1) 新闻稿来源的场次（腾讯/网易演出汇总）页面里没有该场演出的官方海报，
     页内图片多为编辑配图甚至无关图，抓下来会配错；
  2) 同一轮巡演的各城市场次，官方往往共用一张主视觉，列表里看起来「配图一样」。

生成规则（保证一场一图、且缩略图尺寸下也能看出不同）：
  - 艺人名作为视觉主体（大字号，卡片缩略后仍可辨认）；
  - 品类配色 × 4 种版式 × 渐变角度，按演出 id 轮换，同组场次外观互不相同；
  - 图内文字全部来自数据库（艺人/城市/场馆/日期），不引入任何外部图片。
"""
import html
import math
import os
import re
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
FRONTEND = os.path.join(os.path.dirname(BACKEND), "frontend")
DB = os.path.join(BACKEND, "concert_rec.db")
OUT_DIR = os.path.join(FRONTEND, "public", "posters", "concerts")
JS_OUT = os.path.join(FRONTEND, "src", "concert-posters.js")

# 配色：主色 / 辅色 / 底色（底色统一压暗，保证白色文字始终可读）
PALETTES = [
    ("#ff3b5c", "#ff8a5c", "#1a0d12"),   # 红
    ("#7b61ff", "#4facfe", "#12102b"),   # 紫蓝
    ("#12b886", "#63e6be", "#08201b"),   # 森绿
    ("#f08c00", "#ffd43b", "#241704"),   # 暖金
    ("#1c7ed6", "#66d9e8", "#07182a"),   # 海蓝
    ("#e64980", "#ffa8c5", "#250d18"),   # 玫粉
]

CAT_PALETTE = {
    "演唱会": 0, "音乐节": 0, "Livehouse": 1,
    "音乐剧": 2, "话剧": 3, "芭蕾舞剧": 4, "舞剧": 4, "戏曲": 3,
}

# 城市词表：用于从标题里剔除「-北京站」「·杭州」这类城市后缀，
# 让「同一巡演的不同城市场次」归到同一个系列键上。
CITIES = (
    "北京 上海 广州 深圳 杭州 成都 武汉 西安 南京 重庆 天津 长沙 郑州 苏州 厦门 福州 "
    "合肥 济南 青岛 大连 沈阳 昆明 南宁 贵阳 太原 石家庄 哈尔滨 长春 南昌 兰州 银川 西宁 "
    "乌鲁木齐 呼和浩特 海口 三亚 无锡 宁波 温州 常州 佛山 东莞 珠海 中山 惠州 汕头 泉州 "
    "烟台 潍坊 临沂 徐州 扬州 绍兴 嘉兴 金华 台州 保定 唐山 洛阳 襄阳 宜昌 株洲 柳州 桂林 "
    "遵义 绵阳 南充 泸州 宜宾 大理 丽江 拉萨 包头 鄂尔多斯 大庆 齐齐哈尔 吉林 鞍山 抚顺 "
    "本溪 丹东 锦州 营口 阜新 辽阳 盘锦 铁岭 朝阳 葫芦岛 上饶 柳州 嘉兴"
).split()
CITY_RE = re.compile(r"[-—·\s]*[\[\(（【]?(?:" + "|".join(CITIES) + r")(?:站|市)?[\]\)）】]?")


# ---------------------------------------------------------------- 文本清洗
JUNK_KEYS = ("演出项目", "演出名称", "演出名", "✅")


def guess_from_title(title: str) -> str:
    """从标题里猜艺人/剧目名（标题通常以主体起头）。"""
    t = re.sub(r"^\[[^\]]*\]\s*", "", title or "")   # 去掉「[杭州]」
    t = re.sub(r"^\d{4}\s*", "", t)                  # 去掉「2026」
    m = re.match(r"^【([^】]{2,14})】", t)             # 【钱塘戏社】越剧《…》
    if m:
        return m.group(1)
    m = re.match(r"^《([^》]{2,20})》", t)             # 《海上钢琴师》…
    if m:
        return m.group(1)
    m = re.match(r"^([^《【「（(“\"\-—·:：\s]{2,14})", t)
    return m.group(1).strip() if m else ""


def short_name(a: str) -> str:
    """
    长串精简：海报上的「艺人名」要一眼能读，超过 12 字的多半是「演出名」而非艺人，
    优先取书名号/引号里的核心词，其次取「·」「•」分隔的第一段。
    """
    if len(a) <= 12:
        return a
    m = re.search(r"[《“\"]([^》”\"]{2,12})[》”\"]", a)
    if m:
        return m.group(1)
    for sep in ("·", "•", "|", "｜"):
        for p in (x.strip() for x in a.split(sep)):
            if 2 <= len(p) <= 12 and re.search(r"[\u4e00-\u9fa5]", p):
                return p
    return a


def clean_artist(artist: str, title: str) -> str:
    """清洗采集时残留的字段标记，得到可展示的艺人名。"""
    a = (artist or "").strip()
    # 去掉「✅ 演出项目 ：」「演出名称 ：」这类解析残留
    a = re.sub(r"^(?:✅\s*)?(?:演出项目|演出名称|演出名)\s*[:：]\s*", "", a)
    a = re.sub(r"^✅\s*", "", a)
    a = re.sub(r"^\[[^\]]*\]\s*", "", a)       # 「[杭州]」这种只有城市的
    a = re.sub(r"^(?:" + "|".join(CITIES) + r")[·\s]+", "", a)  # 「深圳·尤长靖」
    a = a.strip(" ·—-：:")

    # 清洗后仍为空、过短，或还残留字段标记 → 从标题里猜
    if len(a) < 2 or any(k in a for k in JUNK_KEYS):
        a = guess_from_title(title)

    # 采集时按 16 字硬截过一批「英文名+中文名」混合字段（如「刘宪华ENJOY THE SHO」），
    # 这里做一次修剪：中英混排时取可读的那一半，避免海报上出现半截英文。
    m = re.match(r"^([\u4e00-\u9fa5·]{2,12})[A-Za-z]", a)
    if m and len(a) >= 8:
        a = m.group(1)
    else:
        m = re.match(r"^[A-Za-z0-9\s✦&'\.\-]+([\u4e00-\u9fa5].*)$", a)
        if m and len(m.group(1)) >= 2:
            a = m.group(1)
    # 「维也纳施特劳斯乐团2027新年」这类把年份混进艺人名的情况，截到年份之前
    a = re.split(r"\d{4}", a)[0].strip(" ·—-：:") or a

    # 纯英文长串（如「EvolutionNicLive」）基本是「英文巡演名+中文艺人」被截断后的残片，
    # 从标题里取第一个非城市的中文段作为艺人名。
    if re.fullmatch(r"[A-Za-z0-9\s✦&'\.\-]{10,}", a):
        for seg in re.findall(r"[\u4e00-\u9fa5]{2,6}", title or ""):
            if seg not in CITIES:
                a = seg
                break
    return short_name(a.strip(" ·—-：:")[:24])


def series_key(title: str, artist: str) -> str:
    """
    同一巡演的不同城市场次 → 同一个键。
    用于推荐去重与「同巡演只保留一张官方图」的判断。
    """
    t = title or ""
    t = CITY_RE.sub("", t)                       # 去掉城市站
    t = re.sub(r"[·\-—\s（）()【】\[\]“”\"'《》]", "", t)
    return t or (artist or "")


def wrap_cn(text: str, per_line: int, max_lines: int = 3) -> list:
    """中文按字数折行（SVG 无自动换行），优先在标点/空格处断开。"""
    text = re.sub(r"\s+", " ", (text or "").strip())
    tokens = re.split(r"(?<=[ ·\-—/、，,。：:!！?？》）】」』])", text)
    lines, cur = [], ""
    for tk in tokens:
        if not tk:
            continue
        if len(cur) + len(tk) <= per_line:
            cur += tk
        else:
            if cur:
                lines.append(cur)
            while len(tk) > per_line:            # 单段本身超长，硬切
                lines.append(tk[:per_line])
                tk = tk[per_line:]
            cur = tk
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def esc(s) -> str:
    return html.escape(str(s or ""))


# ---------------------------------------------------------------- 海报模板
def svg_poster(cid, title, artist, city, venue, day, category):
    """生成 600×800 的专属排版海报。艺人名做主体，缩略到 150px 宽仍可辨认。"""
    pi = CAT_PALETTE.get(category, cid % len(PALETTES))
    main, sub, bg = PALETTES[(pi + cid) % len(PALETTES)]

    artist = clean_artist(artist, title)
    # 副标题：标题去掉年份、城市站、艺人名后的部分（如「2027新年音乐会」）
    sub_title = re.sub(r"^\d{4}\s*", "", title or "")
    sub_title = CITY_RE.sub("", sub_title)
    sub_title = sub_title.replace(artist, "")
    sub_title = re.sub(r"^[\[\(（【][^\]\)）】]*[\]\)）】]\s*", "", sub_title)
    sub_title = sub_title.strip(" -—·：:【】《》「」")
    # 去掉「演唱会 / 音乐会 / 巡回」这类通用词，只留有信息量的部分
    sub_title = re.sub(r"(世界巡回|全国巡回|巡回|个人|专场)?(演唱会|音乐会|巡演)", "", sub_title)
    sub_title = sub_title.strip(" -—·：:【】《》「」")
    # 只剩纯数字（年份）或太短时就不显示了，避免和艺人名重复占位
    if len(sub_title) < 2 or re.fullmatch(r"[\d\s.\-—·]*", sub_title):
        sub_title = ""

    # 艺人名：每行最多 5 字；行数多时自动缩小字号，保证不溢出
    a_lines = wrap_cn(artist or "现场演出", 5, max_lines=3)
    a_size = 92 if len(a_lines) <= 1 else (86 if len(a_lines) == 2 else 70)
    a_lh = a_size * 1.16

    s_lines = wrap_cn(sub_title, 15, max_lines=2) if len(sub_title) >= 2 else []
    s_size = 34
    s_lh = 44

    block_h = len(a_lines) * a_lh + (16 + len(s_lines) * s_lh if s_lines else 0)

    # 4 种版式：文字块在画面中的落点不同，同组场次也不会像同一张图
    layout = cid % 4
    top = {0: 210, 1: 320, 2: 400, 3: 262}[layout]
    top = max(180, min(top, 780 - block_h - 150))

    a_tspans = "".join(
        f'<tspan x="56" dy="{0 if k == 0 else a_lh:.1f}">{esc(t)}</tspan>'
        for k, t in enumerate(a_lines)
    )
    a_end_y = top + (len(a_lines) - 1) * a_lh
    rule_y = top + block_h - (len(s_lines) * s_lh if s_lines else 0) + (6 if s_lines else 0)

    s_block = ""
    if s_lines:
        s_y = rule_y + 40
        s_tspans = "".join(
            f'<tspan x="58" dy="{0 if k == 0 else s_lh}">{esc(t)}</tspan>'
            for k, t in enumerate(s_lines)
        )
        s_block = (
            f'<text x="58" y="{s_y:.1f}" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="{s_size}" fill="#ffffff" opacity="0.82">{s_tspans}</text>'
        )

    # 日期拆成「月.日」，做底部大号信息
    mmdd = ""
    if day and re.match(r"\d{4}-\d{2}-\d{2}", str(day)):
        mm, dd = str(day)[5:7], str(day)[8:10]
        mmdd = f"{int(mm)}.{int(dd)}"

    # 品类角标宽度按单字 17px 估算，避免文字顶出边框
    badge_w = 28 + len(category or "演出") * 17

    # 装饰：渐变角度、大圆位置、斜带角度都随 id 变化
    ang = (cid * 37) % 360
    tilt = 10 + (cid % 5) * 5
    circle_cx = 420 + (cid % 3) * 70
    circle_cy = 120 + (cid % 4) * 40
    band_y = 520 + (cid % 3) * 40

    # 布局 3 额外在右侧加一道竖条，和另外三种区分更明显
    extra = ""
    if layout == 3:
        extra = (
            f'<rect x="508" y="0" width="92" height="800" fill="{main}" opacity="0.16"/>'
            f'<text x="548" y="300" font-family="Arial Black,Arial,sans-serif" font-size="34" '
            f'fill="#ffffff" opacity="0.30" transform="rotate(90 548 300)">LIVE</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800" viewBox="0 0 600 800">
  <defs>
    <linearGradient id="g{cid}" x1="0" y1="0" x2="{math.cos(math.radians(ang)):.3f}" y2="{math.sin(math.radians(ang)):.3f}">
      <stop offset="0%" stop-color="{bg}"/>
      <stop offset="55%" stop-color="{main}" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="{main}" stop-opacity="0.58"/>
    </linearGradient>
  </defs>
  <rect width="600" height="800" fill="url(#g{cid})"/>

  <!-- 装饰层 -->
  <circle cx="{circle_cx}" cy="{circle_cy}" r="210" fill="{sub}" opacity="0.14"/>
  <circle cx="{circle_cx - 40}" cy="{circle_cy + 40}" r="120" fill="none" stroke="#ffffff" stroke-opacity="0.16" stroke-width="2"/>
  <g transform="rotate({tilt} 300 400)" opacity="0.20">
    <rect x="-160" y="{band_y}" width="920" height="54" fill="{sub}"/>
    <rect x="-160" y="{band_y + 76}" width="920" height="10" fill="#ffffff"/>
  </g>
  {extra}

  <!-- 压暗层：保证白色文字在任何配色上都够对比度 -->
  <rect width="600" height="800" fill="#000000" opacity="0.18"/>

  <!-- 顶部 -->
  <rect x="56" y="60" width="{badge_w}" height="34" rx="5" fill="{main}"/>
  <text x="70" y="84" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="16"
        fill="#ffffff" font-weight="700">{esc(category or "演出")}</text>
  <text x="544" y="84" text-anchor="end" font-family="Arial,sans-serif" font-size="15"
        fill="#ffffff" opacity="0.55" letter-spacing="3">LIVE</text>

  <!-- 主体：艺人名 -->
  <text x="56" y="{top:.1f}" font-family="Microsoft YaHei,PingFang SC,sans-serif"
        font-size="{a_size}" font-weight="800" fill="#ffffff">{a_tspans}</text>
  {"<rect x='56' y='%.1f' width='72' height='4' fill='%s'/>" % (rule_y, main) if not s_lines else "<rect x='56' y='%.1f' width='72' height='4' fill='%s'/>" % (rule_y, main)}
  {s_block}

  <!-- 底部：日期 + 城市/场馆 -->
  <rect x="56" y="656" width="488" height="1.5" fill="#ffffff" opacity="0.28"/>
  <text x="56" y="722" font-family="Arial Black,Arial,sans-serif" font-size="58"
        fill="#ffffff" font-weight="900" letter-spacing="1">{esc(mmdd or day)}</text>
  <text x="56" y="762" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="24"
        fill="#ffffff" opacity="0.80">{esc((city or "") + (" · " + venue if venue else ""))[:26]}</text>
</svg>'''


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "select id,title,artist,city,venue,date(start_time) as day,category from concerts order by id"
    )]

    # ---- 1. 清洗艺人字段并写回数据库（推荐理由/标签也依赖它） ----
    fixed = 0
    for r in rows:
        a = clean_artist(r["artist"], r["title"])
        if a and a != r["artist"]:
            con.execute("update concerts set artist=? where id=?", (a, r["id"]))
            r["artist"] = a
            fixed += 1
    con.commit()

    # ---- 2. 找出「同一巡演」分组，组内只保留一张官方图 ----
    groups = {}
    for r in rows:
        groups.setdefault(series_key(r["title"], r["artist"]), []).append(r["id"])
    # 每组取 id 最小的那场保留官方海报，其余改用它专属的排版海报
    keep_official = {min(ids) for ids in groups.values()}

    made = 0
    for r in rows:
        cid = r["id"]
        bitmap = None
        for e in ("jpg", "jpeg", "png", "webp"):
            p = os.path.join(OUT_DIR, f"{cid}.{e}")
            if os.path.exists(p):
                bitmap = p
                break

        # 有官方图，且它是本巡演组里选中的那一场 → 保留位图，删掉可能存在的旧 svg
        if bitmap and cid in keep_official:
            svg_old = os.path.join(OUT_DIR, f"{cid}.svg")
            if os.path.exists(svg_old):
                os.remove(svg_old)
            continue

        # 其余情况一律生成排版海报，并清掉位图（避免映射指到旧图）
        if bitmap:
            os.remove(bitmap)
        svg = svg_poster(cid, r["title"], r["artist"], r["city"], r["venue"], r["day"], r["category"])
        with open(os.path.join(OUT_DIR, f"{cid}.svg"), "w", encoding="utf-8") as fp:
            fp.write(svg)
        made += 1

    # ---- 3. 重建映射：只收录库里仍存在的演出，顺手清掉已下架场次遗留的图片 ----
    ids = {r["id"] for r in rows}
    poster_map = {}
    for fn in os.listdir(OUT_DIR):
        m = re.match(r"(\d+)\.(jpg|jpeg|png|webp|svg)$", fn, re.I)
        if not m:
            continue
        cid = int(m.group(1))
        if cid not in ids:                      # 孤儿文件：对应演出已删除/下架
            os.remove(os.path.join(OUT_DIR, fn))
            continue
        poster_map[cid] = f"/posters/concerts/{fn}"

    lines = [
        "// 本文件由 backend/scripts/make_fallback_posters.py 自动生成，请勿手改。",
        "// 演出 id -> 该场演出的专属海报（一场一图，互不重复）",
        "// 多数为演出官方海报；无官方图、或与同巡演其它场次共用主视觉的场次，",
        "// 使用脚本生成的专属排版海报（.svg），保证列表里每张封面都不同。",
        "export const CONCERT_POSTERS = {",
    ]
    for cid in sorted(poster_map):
        lines.append(f'  "{cid}": "{poster_map[cid]}",')
    lines.append("}")
    with open(JS_OUT, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")

    print(f"清洗艺人字段 {fixed} 条")
    print(f"巡演分组 {len(groups)} 组，其中多场次组 {sum(1 for v in groups.values() if len(v) > 1)} 个")
    print(f"生成/更新排版海报 {made} 张")
    print(f"映射总数 {len(poster_map)} 条 → {JS_OUT}")


if __name__ == "__main__":
    main()
