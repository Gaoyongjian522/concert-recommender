# -*- coding: utf-8 -*-
"""
专属海报生成（底图合成版）。

背景与目的
----------
系统里 431 场演出，只有约 200 场能找到官方海报；剩下的是爬虫新增场次，
早期实现会统一退回到同一张"品类图"，列表里就出现多张一模一样的封面；
另有部分场次用的是纯排版 SVG，缩略图看上去只是"印了个名字"。

本模块的做法
------------
1. 预先准备 13 张 AI 生成的「演唱会风格底图」（frontend/public/posters/plates/pNN.png，
   画面里不含任何文字）；
2. 每场演出按 id 做确定性变换：换底图、缩放裁切、左右翻转、调色（色相/饱和/明度/对比）、
   叠加品类色调，因此每张图都不同，但整体属于同一视觉家族；
3. 在图上按数据库字段排版：品类角标、艺人名（自适应字号与折行）、巡演副标题、
   开演日期、城市·场馆。文字全部来自演出本身，不编造内容；
4. 输出 600×800 JPEG 到 frontend/public/posters/concerts/{id}.jpg，
   并重建 frontend/src/concert-posters.js 的 id → 图片映射。

工程约束
--------
- 已有官方海报（.jpg/.webp/.png）的场次一律不动，避免"有真图却用合成图"；
- 新增演出入库后由 sync 调用 generate_missing()，只为缺图的场次补图，幂等、可重复执行；
- 未安装 Pillow 或底图缺失时静默降级（返回 0），不影响同步与接口；
- 视觉参数全部由 id 派生，同样的数据重复执行结果一致（便于复现与排查）。
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))          # backend/app
BACKEND = os.path.dirname(HERE)                            # backend
ROOT = os.path.dirname(BACKEND)                            # 项目根
FRONTEND = os.path.join(ROOT, "frontend")
DB_PATH = os.path.join(BACKEND, "concert_rec.db")
# 合成图单独放 gen/ 目录：与官方海报（concerts/）物理隔离，
# 这样「有没有官方图」永远可判定，不会因为生成了 jpg 就把合成图误认成官方图。
OUT_DIR = os.path.join(FRONTEND, "public", "posters", "gen")
# 官方海报目录：既有历史官方图，也有 poster_source.py 从详情页抓下来的真图。
# 判定「有没有官方图」以这里实际存在的文件为准，比只读映射文件更可靠。
OFFICIAL_DIR = os.path.join(FRONTEND, "public", "posters", "concerts")
OFFICIAL_URL_PREFIX = "/posters/concerts/"
# 同一 id 可能存在多种扩展名，按质量优先级取第一个
OFFICIAL_EXTS = ("jpg", "jpeg", "png", "webp")
# 底图只在后端生成时用得到，放 backend/assets 而不是 frontend/public，
# 避免 26MB 素材被打包进网页产物、也不需要对外暴露。
PLATE_DIR = os.path.join(BACKEND, "assets", "plates")
JS_OUT = os.path.join(FRONTEND, "src", "concert-posters.js")
GEN_URL_PREFIX = "/posters/gen/"
# 合成图版本号：改过 poster_styles 的绘制逻辑就改这里，前端才会换新 URL、
# 绕过浏览器缓存（图片文件名不变，只改内容时浏览器不会重新下载）。
POSTER_VER = "20261123"

# 画布尺寸：与列表卡片 3:4 比例一致，缩略后仍然清晰
W, H = 600, 800

# 会真正把照片铺满画面的版式：noir / slash 全幅，split 上半幅（480/800）。
# 复用真实海报时必须用它们——swiss/pop/grain/mesh 根本不读底图，等于没配图；
# window 只嵌一个 380px 的小方窗，照片缩在里面像一块污渍，实测被否掉。
PHOTO_STYLES = ("noir", "slash", "split")

# 底图裁掉的底部高度：生成图右下角带平台水印（"AI生成"），裁掉即可
PLATE_TRIM_BOTTOM = 96

# 品类 → 候选底图（同一品类内按 id 轮换，保证不撞图）
CAT_PLATES = {
    # 演唱会数量最多（359 场），候选底图给到 8 张，配合「同品类按 id 顺序轮换」，
    # 相邻卡片不会撞同一张底图。
    # 只收"流行演唱会"气质的底图：钢琴/黑胶/戏台/剧场这些留给对应品类，
    # 避免出现"流行歌手配钢琴独奏图"的错配。
    "演唱会": ["p01", "p02", "p03", "p04", "p06", "p08",
             "p11", "p14", "p15", "p16", "p17"],
    "音乐节": ["p03", "p08", "p14"],
    "Livehouse": ["p04", "p06", "p17"],
    "话剧": ["p09"],
    "音乐剧": ["p09", "p05"],
    "芭蕾舞剧": ["p09", "p05"],
    "舞剧": ["p09", "p05"],
    "戏曲": ["p07"],
    "相声": ["p13"],
    "脱口秀": ["p13"],
}
DEFAULT_PLATES = ["p01", "p02"]

# 双色调配方：(暗部色, 亮部色)。None 表示保留原色。
# 同一底图配不同配方，观感差异远大于单纯调亮度/饱和度。
DUOTONES = [
    None,
    ((12, 8, 26), (255, 206, 158)),      # 暖金
    ((4, 16, 28), (168, 238, 255)),      # 青蓝
    ((28, 4, 22), (255, 176, 210)),      # 品红
    ((8, 10, 32), (188, 202, 255)),      # 冷蓝
    ((10, 10, 12), (232, 232, 236)),     # 冷灰
]

# 品类主色：用于角标、分隔线与色调叠加
CAT_COLOR = {
    "演唱会": (255, 72, 96),
    "音乐节": (255, 138, 61),
    "Livehouse": (124, 92, 255),
    "话剧": (86, 148, 255),
    "音乐剧": (236, 92, 160),
    "芭蕾舞剧": (150, 120, 255),
    "舞剧": (150, 120, 255),
    "戏曲": (214, 158, 62),
    "相声": (240, 170, 60),
    "脱口秀": (240, 170, 60),
}

# 文案清洗用的城市词表（与采集口径一致，用于剔除标题里的「-杭州站」等后缀）
CITIES = (
    "北京 上海 广州 深圳 杭州 成都 武汉 西安 南京 重庆 天津 长沙 郑州 苏州 厦门 福州 "
    "合肥 济南 青岛 大连 沈阳 昆明 南宁 贵阳 太原 石家庄 哈尔滨 长春 南昌 兰州 银川 西宁 "
    "乌鲁木齐 呼和浩特 海口 三亚 无锡 宁波 温州 常州 佛山 东莞 珠海 中山 惠州 汕头 泉州 "
    "烟台 潍坊 临沂 徐州 扬州 绍兴 嘉兴 金华 台州 保定 唐山 洛阳 襄阳 宜昌 株洲 柳州 桂林 "
    "遵义 绵阳 南充 泸州 宜宾 大理 丽江 拉萨 包头 鄂尔多斯 大庆 齐齐哈尔 吉林 鞍山 抚顺 "
    "本溪 丹东 锦州 营口 阜新 辽阳 盘锦 铁岭 朝阳 葫芦岛 上饶 三明 莆田 龙岩 南平 宁德 "
    "威海 衢州 湖州 舟山 丽水 泰安 济宁 淄博 枣庄 东营 日照 德州 聊城 滨州 菏泽 开封 新乡 "
    "许昌 平顶山 安阳 焦作 信阳 南阳 商丘 周口 驻马店 三门峡 湘潭 衡阳 岳阳 常德 郴州 邵阳 "
    "益阳 永州 怀化 娄底 张家界 九江 赣州 上饶 宜春 吉安 抚州 景德镇 萍乡 新余 鹰潭 香港 "
    "澳门 台北 高雄 台中 台南 新竹"
).split()
CITY_RE = re.compile(r"[-—·\s]*[\[\(（【]?(?:" + "|".join(CITIES) + r")(?:站|市)?[\]\)）】]?")
WEEKDAY = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"     # 微软雅黑 Bold
FONT_NUM = r"C:\Windows\Fonts\ariblk.ttf"      # Arial Black，数字更硬朗
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"


# ---------------------------------------------------------------- 文案清洗
def _guess_from_title(title: str) -> str:
    """标题通常以主体起头，取出可用于展示的艺人/剧目名。"""
    t = re.sub(r"^\[[^\]]*\]\s*", "", title or "")
    t = re.sub(r"^\d{4}\s*", "", t)
    for pat in (r"^【([^】]{2,14})】", r"^《([^》]{2,20})》"):
        m = re.match(pat, t)
        if m:
            return m.group(1)
    m = re.match(r"^([^《【「（(“\"\-—·:：\s]{2,14})", t)
    return m.group(1).strip() if m else ""


def clean_artist(artist: str, title: str) -> str:
    """清洗采集残留（字段标记、城市前缀、被截断的英文串），得到可上图的艺人名。"""
    a = (artist or "").strip()
    a = re.sub(r"^(?:✅\s*)?(?:演出项目|演出名称|演出名)\s*[:：]\s*", "", a)
    a = re.sub(r"^✅\s*", "", a)
    a = re.sub(r"^\[[^\]]*\]\s*", "", a)
    a = re.sub(r"^(?:" + "|".join(CITIES) + r")[·\s]+", "", a)
    a = a.strip(" ·—-：:")

    if len(a) < 2 or any(k in a for k in ("演出项目", "演出名称", "✅")):
        a = _guess_from_title(title)

    # 采集把日期/场次写进了艺人名字段（「12月5日」「2026」「12.05」），
    # 这种没有信息量，直接回退到标题里取
    if re.fullmatch(r"[\d\s年月日\-—/\.:：]{2,14}", a):
        a = _guess_from_title(title)

    # 整条演出标题被塞进艺人名（「《漂洋过海来看你》致敬经典老歌演」）：
    # 书名号里的词才是这场演出的核心标识
    m = re.match(r"^《([^》]{2,14})》", a)
    if m:
        a = m.group(1)

    # 采集时把城市拼进了艺人名（如「金润吉宁波」）：去掉结尾的城市词，
    # 但要求剩余长度 ≥2，避免把本身就叫「北京」的演出名清空。
    m = re.search(r"(" + "|".join(CITIES) + r")$", a)
    if m and len(a) - len(m.group(1)) >= 2:
        a = a[: -len(m.group(1))].strip(" ·—-：:")

    # 「刘宪华ENJOY THE SHO」「王嘉尔 JACKSON WANG MAGICMAN...」这类中英混排、
    # 且英文部分是巡演名而非艺人名的，只保留前面的中文段。
    m = re.match(r"^([\u4e00-\u9fa5·]{2,12})\s*[A-Za-z]", a)
    if m and len(a) >= 8:
        a = m.group(1)
    # 纯英文过长的（多为「英文巡演名 + 中文名」被截断后的残片），取前两个词
    elif re.fullmatch(r"[A-Za-z0-9\s'&\-\.]+", a) and len(a) > 18:
        words = a.split()
        a = " ".join(words[:2]) if words else a
    # 年份混进艺人名（「维也纳施特劳斯乐团2027新年」）
    a = re.split(r"\d{4}", a)[0].strip(" ·—-：:") or a
    # 纯英文长串基本是残片，从标题里找第一个非城市中文段
    if re.fullmatch(r"[A-Za-z0-9\s✦&'\.\-]{10,}", a):
        for seg in re.findall(r"[\u4e00-\u9fa5]{2,6}", title or ""):
            if seg not in CITIES:
                a = seg
                break

    # 过长则优先取书名号/引号里的核心词
    if len(a) > 14:
        mm = re.search(r"[《“\"]([^》”\"]{2,12})[》”\"]", a)
        if mm:
            a = mm.group(1)
        else:
            for sep in ("·", "•", "|", "｜"):
                parts = [x.strip() for x in a.split(sep)]
                hit = next((p for p in parts if 2 <= len(p) <= 12), None)
                if hit:
                    a = hit
                    break
    return a.strip(" ·—-：:")[:20]


def subtitle_of(title: str, artist: str) -> str:
    """副标题 = 标题去掉年份、城市站、艺人名、通用词之后剩下的信息（如「玩家」巡演名）。"""
    s = re.sub(r"^\d{4}\s*", "", title or "")
    s = CITY_RE.sub("", s)
    # 城市词表没覆盖到的地级市（威海、衢州…）也会以「-XX站」结尾，统一去掉
    s = re.sub(r"[-—·]\s*[\u4e00-\u9fa5]{2,5}站\s*$", "", s)
    s = s.replace(artist, "")
    s = re.sub(r"^[\[\(（【][^\]\)）】]*[\]\)）】]\s*", "", s)
    # 采集来的标题常把「阵容、主办、票价说明」塞在括号里，括号本身还常残缺，
    # 统一去掉（含内容），只留演出的正题
    s = re.sub(r"[（(【\[][^）)】\]]{0,40}[）)】\]]?", "", s)
    # 标题里的引号/书名号常常只配对了一半（「宇宙无敌号2.0」、《茶花女），全部去掉
    s = re.sub(r"[《》「」『』“”\"]", "", s)
    s = re.sub(r"(世界巡回|全国巡回|巡回|个人|专场)?(演唱会|音乐会|巡演|演出)", "", s)
    s = s.strip(" -—·：:【】")
    # 正题只保留第一个竖线/分隔符之前的部分，过长再截断（海报上只放一行副标题的信息量）
    s = re.split(r"[｜|]", s)[0].strip(" -—·：:")
    if len(s) > 20:
        s = s[:18].rstrip(" -—·：:") + "…"
    s = s.strip(" -—·：:【】《》「」\"“”")
    # 纯数字/纯符号没有信息量，不占版面
    if len(s) < 2 or re.fullmatch(r"[\d\s.\-—·/]*", s):
        return ""
    return s


# ---------------------------------------------------------------- 图片变换
def _seed(cid: int, title: str) -> int:
    """由 id + 标题派生稳定的伪随机种子，保证同一场演出每次生成结果一致。"""
    h = hashlib.md5(f"{cid}|{title}".encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def _plate_for(cid: int, category: str, seed: int) -> str:
    """单张生成时的兜底取图（按种子），批量生成走 _plate_rotation。"""
    pool = CAT_PLATES.get(category or "", DEFAULT_PLATES)
    return pool[seed % len(pool)]


def _plate_rotation(rows) -> dict:
    """
    同品类内按 id 顺序轮换底图：第 1 场用 pool[0]、第 2 场用 pool[1]……

    比"按种子取模"更稳：相邻卡片必然不同，且整体分布均匀，
    不会出现某一页里连续三张都是同一底图的情况。
    """
    idx, out = {}, {}
    for r in sorted(rows, key=lambda x: int(x["id"])):
        cat = r.get("category") or ""
        pool = CAT_PLATES.get(cat, DEFAULT_PLATES)
        k = idx.get(cat, 0)
        out[int(r["id"])] = pool[k % len(pool)]
        idx[cat] = k + 1
    return out


def _grade(img, seed: int, accent):
    """调色：轻微色相偏移 + 饱和/对比/明度调整 + 品类色叠加 + 双色调映射。"""
    from PIL import Image, ImageEnhance, ImageOps

    # 色相整体旋转 ±14°，同底图换一层气质
    shift = ((seed >> 5) % 29) - 14
    if shift:
        hsv = img.convert("HSV")
        h, s, v = hsv.split()
        h = h.point(lambda x: (x + int(shift * 255 / 360)) % 256)
        img = Image.merge("HSV", (h, s, v)).convert("RGB")

    img = ImageEnhance.Color(img).enhance(0.78 + ((seed >> 8) % 6) * 0.07)   # 0.78~1.13
    img = ImageEnhance.Contrast(img).enhance(1.02 + ((seed >> 11) % 4) * 0.05)
    img = ImageEnhance.Brightness(img).enhance(0.80 + ((seed >> 13) % 4) * 0.05)

    # 品类色以 8%~15% 叠一层，形成统一的色系归属
    tint = Image.new("RGB", img.size, accent)
    img = Image.blend(img, tint, 0.08 + ((seed >> 16) % 4) * 0.022)

    # 双色调映射：同一张底图在暖金 / 青橙 / 品红 / 冷蓝 / 灰调之间切换，
    # 这是让"撞了同一张底图"的两场演出看起来完全不同的关键一步。
    duo = DUOTONES[(seed >> 7) % len(DUOTONES)]
    if duo:
        gray = img.convert("L")
        mapped = ImageOps.colorize(gray, black=duo[0], white=duo[1]).convert("RGB")
        img = Image.blend(img, mapped, 0.32 + ((seed >> 19) % 4) * 0.05)
    return img


def _crop_zoom(img, seed: int):
    """缩放 + 取景偏移 + 随机左右翻转：同底图也能取到不同构图。"""
    from PIL import Image

    zw = 1.02 + ((seed >> 3) % 7) * 0.035          # 1.02 ~ 1.23
    nw, nh = int(W * zw), int(H * zw)
    img = img.resize((nw, nh), Image.LANCZOS)
    max_dx, max_dy = nw - W, nh - H
    dx = int(max_dx * (((seed >> 6) % 5) / 4))     # 5 档横向取景
    dy = int(max_dy * (((seed >> 9) % 5) / 4))     # 5 档纵向取景
    img = img.crop((dx, dy, dx + W, dy + H))
    if seed & 1:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    return img


def _shade(img):
    """压暗与暗角：底部形成干净的排版区，顶部保证角标可读。"""
    from PIL import Image, ImageDraw

    # 底部由透明渐入黑，越往下越暗
    grad = Image.new("L", (1, H), 0)
    for y in range(H):
        if y < 300:
            grad.putpixel((0, y), 0)
        else:
            k = (y - 300) / (H - 300)
            grad.putpixel((0, y), int(215 * (k ** 1.35)))
    black = Image.new("RGB", (W, H), (8, 8, 12))
    img = Image.composite(black, img, grad.resize((W, H)))

    # 顶部轻压，避免亮底图上白色角标看不清
    top = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(top)
    for y in range(0, 180):
        d.line([(0, y), (W, y)], fill=int(95 * (1 - y / 180)))
    img = Image.composite(Image.new("RGB", (W, H), (6, 6, 10)), img, top)

    # 暗角
    vig = Image.new("L", (W, H), 0)
    dv = ImageDraw.Draw(vig)
    for i in range(60):
        dv.ellipse([-i * 3, -i * 3, W + i * 3, H + i * 3], outline=int(6 + i * 1.4))
    return img


# ---------------------------------------------------------------- 文字排版
def _wrap_px(draw, text: str, font, max_w: int, max_lines: int = 3):
    """按像素宽度折行。

    含空格（多为英文）时按单词折行，避免把 "JACKSON" 切成 "JACKSO/N"；
    纯中文没有空格，退回逐字累加。
    """
    text = re.sub(r"\s+", " ", (text or "").strip())
    if " " in text:
        lines, cur = [], ""
        for word in text.split(" "):
            cand = word if not cur else cur + " " + word
            if draw.textlength(cand, font=font) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                # 单个单词本身就超宽，只能按字符硬切
                while draw.textlength(word, font=font) > max_w:
                    cut = len(word)
                    while cut > 1 and draw.textlength(word[:cut], font=font) > max_w:
                        cut -= 1
                    lines.append(word[:cut])
                    word = word[cut:]
                cur = word
        if cur:
            lines.append(cur)
        return lines[:max_lines]

    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=font) <= max_w:
            cur += ch
        else:
            if cur:
                lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _fit_artist(draw, artist: str, max_w: int, max_h: int):
    """艺人名自适应：先按大字尝试，折行超过 3 行或高度超出就缩字号。"""
    from PIL import ImageFont

    for size in (66, 58, 50, 44, 38):
        font = ImageFont.truetype(FONT_BOLD, size, index=0)
        lines = _wrap_px(draw, artist, font, max_w, max_lines=3)
        lh = int(size * 1.16)
        if len(lines) * lh <= max_h and lines and len(lines[-1]) <= len(lines[0]):
            return font, lines, lh
    font = ImageFont.truetype(FONT_BOLD, 38, index=0)
    lines = _wrap_px(draw, artist, font, max_w, max_lines=3)
    return font, lines, 44


def _draw_text(img, row: dict, accent):
    """在底图上排版：品类角标 / 艺人名 / 副标题 / 日期 / 城市场馆。"""
    from PIL import Image, ImageDraw, ImageFont

    d = ImageDraw.Draw(img, "RGBA")
    artist = clean_artist(row.get("artist"), row.get("title"))
    sub = subtitle_of(row.get("title"), artist)
    city = row.get("city") or ""
    venue = row.get("venue") or ""
    category = row.get("category") or "演出"

    # ---- 顶部：品类角标（左）+ LIVE（右）
    f_badge = ImageFont.truetype(FONT_BOLD, 17, index=0)
    bw = int(d.textlength(category, font=f_badge)) + 26
    d.rounded_rectangle([40, 40, 40 + bw, 40 + 32], radius=4, fill=accent + (235,))
    d.text((40 + 13, 40 + 8), category, font=f_badge, fill=(255, 255, 255, 255))

    f_live = ImageFont.truetype(FONT_NUM, 15, index=0)
    d.text((W - 44, 46), "LIVE", font=f_live, fill=(255, 255, 255, 150), anchor="ra")

    # ---- 日期（底部锚定）
    day = str(row.get("start_time") or "")[:10]
    mmdd, wd = "", ""
    if re.match(r"\d{4}-\d{2}-\d{2}", day):
        try:
            dt = datetime.strptime(day, "%Y-%m-%d")
            mmdd = f"{dt.month}.{dt.day:02d}"
            wd = WEEKDAY[dt.weekday()]
        except Exception:
            mmdd = day[5:].replace("-", ".")
    else:
        mmdd = day or ""

    f_date = ImageFont.truetype(FONT_NUM, 58, index=0)
    f_city = ImageFont.truetype(FONT_REG, 21, index=0)

    # ---- 艺人名 + 副标题（自下而上排版，避免与日期区碰撞）
    max_w = W - 80
    top_limit = 150                      # 文字块最多顶到这里
    bottom_anchor = 596                  # 艺人名最后一行基线
    font_a, lines_a, lh_a = _fit_artist(d, artist or "现场演出", max_w, bottom_anchor - top_limit)

    sub_lines = []
    if sub:
        f_sub = ImageFont.truetype(FONT_REG, 25, index=0)
        sub_lines = _wrap_px(d, sub, f_sub, max_w, max_lines=2)
    else:
        f_sub = None

    # 副标题整体基线（与艺人名之间留出呼吸，避免两行挤在一起）
    sub_last_y = bottom_anchor + 52
    sub_top_y = sub_last_y - (len(sub_lines) - 1) * 32 if sub_lines else sub_last_y

    # 艺人名最后一行基线，要落在副标题上方（无副标题时留 44px 呼吸）
    a_last_y = (sub_top_y - 34) if sub_lines else (bottom_anchor + 4)
    if a_last_y - (len(lines_a) - 1) * lh_a < top_limit:
        a_last_y = top_limit + (len(lines_a) - 1) * lh_a

    # 文字统一加一层柔和阴影，亮底图上也不会糊
    shadow = (0, 0, 0, 130)
    for i, ln in enumerate(lines_a):
        y = a_last_y - (len(lines_a) - 1 - i) * lh_a
        d.text((42, y + 3), ln, font=font_a, fill=shadow, anchor="ls")
        d.text((40, y), ln, font=font_a, fill=(255, 255, 255, 255), anchor="ls")

    if sub_lines:
        for i, ln in enumerate(sub_lines):
            y = sub_top_y + i * 32
            d.text((42, y + 2), ln, font=f_sub, fill=(0, 0, 0, 120), anchor="ls")
            d.text((40, y), ln, font=f_sub, fill=(255, 255, 255, 215), anchor="ls")

    # ---- 分隔线 + 品类色短线
    rule_y = 664
    d.line([(40, rule_y), (W - 40, rule_y)], fill=(255, 255, 255, 60), width=1)
    d.line([(40, rule_y), (40 + 64, rule_y)], fill=accent + (255,), width=3)

    # ---- 日期 + 星期
    d.text((38, 730), mmdd, font=f_date, fill=(255, 255, 255, 255), anchor="ls")
    if wd:
        d.text((40 + d.textlength(mmdd, font=f_date) + 14, 728), wd,
               font=ImageFont.truetype(FONT_REG, 20, index=0),
               fill=(255, 255, 255, 170), anchor="ls")

    # ---- 城市 · 场馆
    loc = city + (" · " + venue if venue else "")
    loc = loc if d.textlength(loc, font=f_city) <= max_w else (
        loc[:max(6, int(len(loc) * max_w / max(1, d.textlength(loc, font=f_city))))] + "…")
    d.text((40, 770), loc, font=f_city, fill=(255, 255, 255, 200), anchor="ls")


def compose(row: dict, out_path: str, plate: str | None = None,
            style: str | None = None) -> bool:
    """为一条演出记录合成海报，成功返回 True。

    plate 是轮换出来的底图编号（部分流派用不到照片，但仍需传入以决定裁剪）；
    style 是版式流派（noir/pop/swiss/window/split/grain/slash/mesh），
    由 generate_missing 按 id 顺序轮换，保证相邻卡片版式不同。
    """
    try:
        from . import poster_styles as ps

        cid = int(row["id"])
        seed = _seed(cid, row.get("title") or "")
        pname = plate or _plate_for(cid, row.get("category") or "", seed)
        # 底图有两种来源：AI 无字底图 plates/pNN.png，或真实官方海报 concerts/{id}.jpg
        # （真实海报以 "r{id}" 形式传入，见 generate_missing 的底图池）
        if pname.startswith("r") and pname[1:].isdigit():
            # 官方图可能是 jpg，也可能早期存成了 png/webp，按优先级找存在的那个
            src = ""
            for ext in OFFICIAL_EXTS:
                cand = os.path.join(OFFICIAL_DIR, f"{pname[1:]}.{ext}")
                if os.path.exists(cand):
                    src = cand
                    break
        else:
            src = os.path.join(PLATE_DIR, pname + ".png")
        if not src or not os.path.exists(src):
            return False

        accent = CAT_COLOR.get(row.get("category") or "", (255, 90, 110))
        # 文案清洗只做一次，交给渲染器直接用，避免两边规则不一致
        data = dict(row)
        data["_artist"] = clean_artist(row.get("artist"), row.get("title"))
        data["_sub"] = subtitle_of(row.get("title"), data["_artist"])
        data["_accent"] = accent
        data["_style"] = style or ps.style_for(seed)
        return ps.render(data, src, out_path, seed=seed, style=data["_style"])
    except Exception as e:                      # 单张失败不影响整批
        print(f"[posters] 生成失败 id={row.get('id')}: {e}")
        return False


# ---------------------------------------------------------------- 批量与映射
def _official_map() -> dict:
    """哪些场次用的是「官方海报」，这些不动。

    先扫 concerts/ 目录（真实存在的官方图，含 poster_source.py 现抓的），
    再读映射文件里指向非 gen/ 的条目，两者合并 —— 目录优先，
    这样即便映射文件还没重建，也不会把刚抓到的真图覆盖成合成图。
    """
    out = {}
    # 1) 目录扫描：{id}.jpg / png / webp ...
    if os.path.isdir(OFFICIAL_DIR):
        found = {}
        for name in os.listdir(OFFICIAL_DIR):
            stem, dot, ext = name.rpartition(".")
            if not dot or not stem.isdigit() or ext.lower() not in OFFICIAL_EXTS:
                continue
            cid = int(stem)
            # 同 id 多扩展名时按 OFFICIAL_EXTS 顺序优先（jpg 最通用）
            if cid in found and OFFICIAL_EXTS.index(found[cid][0]) <= OFFICIAL_EXTS.index(ext.lower()):
                continue
            found[cid] = (ext.lower(), f"{OFFICIAL_URL_PREFIX}{name}")
        out.update({cid: url for cid, (_, url) in found.items()})

    # 2) 映射文件里其它非 gen/ 的官方图（例如 artists/、works/ 下的素材）
    if os.path.exists(JS_OUT):
        txt = open(JS_OUT, encoding="utf-8").read()
        for cid, path in re.findall(r'"(\d+)"\s*:\s*"([^"]+)"', txt):
            if path.startswith(GEN_URL_PREFIX) or int(cid) in out:
                continue
            if path.lower().endswith((".jpg", ".jpeg", ".webp", ".png")):
                if os.path.exists(os.path.join(FRONTEND, "public", path.lstrip("/"))):
                    out[int(cid)] = path
    return out


def _rows(db=None, ids=None):
    """取演出数据；优先用 ORM 会话，脚本场景直接用 sqlite。"""
    base = ("select id,title,artist,city,venue,category,"
            "substr(start_time,1,19) as start_time from concerts")
    ids = [int(i) for i in ids] if ids else []

    if db is not None:                      # ORM 会话（同步流程里调用）
        from sqlalchemy import text

        if ids:
            ph = ",".join(f":i{k}" for k in range(len(ids)))
            sql = f"{base} where id in ({ph}) order by id"
            params = {f"i{k}": v for k, v in enumerate(ids)}
        else:
            sql, params = f"{base} order by id", {}
        return [dict(r._mapping) for r in db.execute(text(sql), params)]

    con = sqlite3.connect(DB_PATH)          # 脚本场景直接读库
    con.row_factory = sqlite3.Row
    if ids:
        ph = ",".join("?" * len(ids))
        return [dict(r) for r in con.execute(f"{base} where id in ({ph}) order by id", ids)]
    return [dict(r) for r in con.execute(f"{base} order by id")]


def _title_overlap(a: str, b: str) -> int:
    """两个标题的二元字组重合数，用来判断是不是同一个巡演。

    不追求精确：只要「明日世界」这类巡演名对得上，就会明显高于其他场次。
    """
    def grams(s: str) -> set:
        s = re.sub(r"[^\w\u4e00-\u9fa5]+", "", s or "")
        return {s[i:i + 2] for i in range(len(s) - 1)}

    return len(grams(a) & grams(b))


def _style_index(cid: int, n: int) -> int:
    """把 id 映射成版式流派下标。

    用 cid + cid//n 而不是 cid%n：相邻 id 的流派必然不同，
    且相差 n 的 id（列表里隔一张的场景）也会错开，不会撞成同一版式；
    同时它是 id 的纯函数，新增演出不会让已有场次的风格整体漂移。
    """
    return (cid + cid // n) % n


def generate_missing(db=None, ids=None, force: bool = False) -> int:
    """
    为缺图（或需要重做）的场次生成海报。

    ids=None 表示全库；force=True 时连已存在的合成图也重做。
    返回实际生成的数量。没有 Pillow / 没有底图时返回 0，不抛异常。
    """
    try:
        import PIL  # noqa: F401
        from . import poster_styles as ps
    except Exception:
        return 0
    if not os.path.isdir(PLATE_DIR):
        return 0

    official = _official_map()
    all_rows = _rows(db, None)
    rotation = _plate_rotation(all_rows)        # 按 id 顺序在品类内轮换底图
    wanted = {int(i) for i in ids} if ids else None
    n_style = len(ps.STYLE_ORDER)

    # 真实海报底图池：只按「艺人」索引库里已抓到官方海报的场次。
    # 同一位艺人的往年海报，艺人名和巡演名本来就是对的，可以原样接着用；
    # 跨艺人借图会在卡片上露出别人的名字，所以不做。
    artist_pool, real_used, title_of = {}, {}, {}
    for r in all_rows:
        if int(r["id"]) in official:
            ar = (r.get("artist") or "").strip()
            if ar:
                artist_pool.setdefault(ar, []).append(int(r["id"]))
            title_of[int(r["id"])] = r.get("title") or ""

    made = 0
    for row in all_rows:
        cid = int(row["id"])
        if wanted is not None and cid not in wanted:
            continue
        if cid in official:                     # 有官方海报的场次保持原样
            continue
        out_path = os.path.join(OUT_DIR, f"{cid}.jpg")
        if os.path.exists(out_path) and not force:
            continue
        style = ps.STYLE_ORDER[_style_index(cid, n_style)]

        # 底图选择：只有「同艺人」才复用官方海报，而且用法是"原图直用"。
        # 为什么不再跨品类借图：借来的海报上印着别人的艺人名和巡演名，卡片标题却是
        # 本场演出，一眼就是串台；而把整张碾成色块又糊得看不出内容（实测四轮）。
        # 同艺人的海报则艺人名、巡演名都是对的，只需盖掉底部的旧城市/日期。
        artist = (row.get("artist") or "").strip()
        pool, key = artist_pool.get(artist, []), f"a:{artist}"

        plate = rotation.get(cid)
        if pool:
            # 同艺人也可能跨巡演，优先用标题最接近的那张——同一巡演的海报
            # 连设计都是同一套，换站沿用最自然。
            if len(pool) > 1:
                pool = sorted(pool, key=lambda pid: -_title_overlap(
                    row.get("title") or "", title_of.get(pid, "")))
            k = real_used.get(key, 0)
            real_used[key] = k + 1
            plate = f"r{pool[(k + cid) % len(pool)]}"
            style = "reuse"                     # 原图直用 + 底部信息条盖旧日期

        if compose(row, out_path, plate, style=style):
            made += 1
    if made:
        rewrite_mapping()
    return made


def rewrite_mapping() -> str:
    """重建 frontend/src/concert-posters.js：官方图优先，其余指向生成的 {id}.jpg。"""
    con = sqlite3.connect(DB_PATH)
    try:
        ids = [r[0] for r in con.execute("select id from concerts order by id")]
    finally:
        con.close()

    official = _official_map()
    lines = [
        "// 本文件由 backend/app/posters.py 自动生成，请勿手改。",
        "// 演出 id -> 该场演出的专属海报：有官方图用官方图，其余为按同风格合成的专属海报，",
        "// 保证任意两场的封面都不相同。",
        "export const CONCERT_POSTERS = {",
    ]
    for cid in ids:
        path = official.get(cid) or f"{GEN_URL_PREFIX}{cid}.jpg?v={POSTER_VER}"
        lines.append(f'  "{cid}": "{path}",')
    lines.append("}")
    txt = "\n".join(lines) + "\n"
    os.makedirs(os.path.dirname(JS_OUT), exist_ok=True)
    with open(JS_OUT, "w", encoding="utf-8") as f:
        f.write(txt)
    return JS_OUT


if __name__ == "__main__":
    import sys

    force = "--force" in sys.argv
    only = [a for a in sys.argv[1:] if a.isdigit()]
    n = generate_missing(ids=only or None, force=force)
    print(f"生成 {n} 张，映射已更新：{JS_OUT}")
