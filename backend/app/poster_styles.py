# -*- coding: utf-8 -*-
"""
海报「流派」渲染器：八种在结构上互不相同的版式。

为什么要分流派
--------------
早期只准备了 17 张 AI 底图，靠换底图 + 调色区分场次。但底图本身全是
「暗调舞台 + 光束 + 人海」，即使色调不同，缩略图上仍然是同一类画面，
一页里看上去就是一个系列。真正要拉开差异，必须让**构图、明暗、文字位置**
都不同，而不是只换颜色。

八种流派
--------
1. noir   照片满幅：照片铺满、暗角压暗、左下堆叠文字（经典演唱会海报）
2. pop    亮色几何：高明度底色 + 巨型同心圆/色块 + 中央深色横带承载文字
3. swiss  瑞士极简：纸白底、顶部巨大艺人名占满宽度、细线分隔、底部大日期
4. window 圆形开窗：亮底上一个圆形（或拱形）窗口内嵌照片，文字在窗下
5. split  上下分屏：上半照片、下半纯色块，文字落在色块里
6. grain  纸感网点：米白纸底 + 半调网点 + 双线边框 + 衬线小字（文艺/话剧气质）
7. slash  斜切拼贴：照片被斜切成条、两个对角色块切割画面，文字压在色块上
8. mesh   深色网格：无照片，垂直渐变 + 细网格 + 彩色光晕（抽象/电音气质）

约定
----
- 全部由 id 派生（seed），同样的数据重复生成结果一致；
- 文字内容只来自数据库字段，不编造；
- 亮底用深色字、暗底用浅色字，保证缩略图仍可读；
- 单张失败抛异常，由调用方捕获后跳过，不影响整批。
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import re
from datetime import datetime

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 600, 800

# 画布 3:4；底图原始 1024x1536，底部 96px 是平台水印，裁掉
PLATE_TRIM_BOTTOM = 96

F_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"    # 中文粗体
F_REG = r"C:\Windows\Fonts\msyh.ttc"       # 中文常规
F_NUM = r"C:\Windows\Fonts\ariblk.ttf"     # 数字（硬朗）
F_SER = r"C:\Windows\Fonts\georgiab.ttf"   # 衬线英文粗体
F_COND = r"C:\Windows\Fonts\bahnschrift.ttf"  # 窄体英文

WEEKDAY = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# ---------------------------------------------------------------- 色板
# 深色系：(文字主色, 次要文字, 强调色)
DARK_INKS = [
    ((255, 255, 255), (255, 255, 255), (255, 72, 96)),
    ((236, 250, 255), (220, 240, 248), (72, 214, 240)),
    ((255, 246, 240), (250, 232, 222), (255, 138, 61)),
    ((244, 248, 234), (232, 238, 220), (188, 222, 96)),
    ((255, 240, 246), (248, 226, 234), (255, 96, 168)),
]

# 亮色系：(底色, 深色字, 强调色)
BRIGHT_SETS = [
    ((243, 238, 226), (26, 24, 22), (226, 66, 52)),      # 米黄纸 / 黑 / 朱红
    ((228, 240, 252), (18, 32, 54), (30, 110, 220)),     # 冰蓝 / 深蓝 / 亮蓝
    ((251, 232, 234), (58, 16, 26), (214, 42, 96)),      # 藕粉 / 酒红 / 玫红
    ((231, 245, 238), (12, 44, 34), (16, 150, 110)),     # 薄荷 / 墨绿 / 翠绿
    ((253, 240, 226), (68, 36, 12), (236, 116, 32)),     # 杏色 / 棕 / 橙
    ((240, 240, 232), (28, 30, 26), (122, 140, 44)),     # 石灰 / 墨 / 橄榄
    ((234, 240, 242), (18, 34, 40), (0, 140, 160)),      # 冷灰 / 深青 / 青
]

# 暗色底的基色：不同流派/不同场次从这组里取，避免所有暗色海报都是同一个深红
DARK_BASE = [
    (12, 12, 18),    # 墨黑
    (6, 15, 26),     # 深蓝
    (17, 10, 16),    # 深酒红
    (7, 19, 16),     # 墨绿
    (20, 15, 7),     # 深褐
    (11, 10, 26),    # 深靛
]

# 双色调（照片着色）：(暗部, 亮部)
DUOS = [
    ((10, 8, 22), (255, 210, 168)),
    ((4, 16, 30), (176, 238, 255)),
    ((26, 4, 20), (255, 182, 214)),
    ((8, 10, 34), (192, 204, 255)),
    ((10, 10, 12), (234, 234, 238)),
    ((6, 24, 20), (186, 246, 226)),
]

# window（圆形/拱形开窗）已从池子里摘掉：照片只占一个 380px 的方窗，
# 缩略成 200px 卡片后就是"白底上托着一张小图"，像占位符。
# 函数保留在 _BG 里，改回来只改这一行即可。
STYLE_ORDER = ["noir", "pop", "swiss", "split", "grain", "slash", "mesh"]


# ---------------------------------------------------------------- 基础工具
def _mix(a, b, k):
    """两色线性插值，k=0 取 a，k=1 取 b。"""
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def _lum(c):
    """感知亮度，用来判断底色该配黑字还是白字。"""
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def _theme(style: str, seed: int, accent: tuple) -> dict:
    """按流派与种子决定配色、文字色、布局。

    亮色流派（swiss / window / grain）会按种子翻转成暗色版：
    同一风格在一页里出现两次时，一深一浅，不会看着像同一系列。
    """
    dark_styles = {"noir", "mesh", "split", "slash", "reuse"}
    # swiss / grain 现在下半或整幅是插画，纸面必须保持亮色：
    # 一旦反色成暗底，深色文字会和照片一起糊掉（实测 2 号海报整张发黑）
    invert = style in {"window"} and bool((seed >> 12) & 1)
    if style in dark_styles or invert:
        fg, dim, acc = DARK_INKS[seed % len(DARK_INKS)]
        # 暗色流派保留品类色做强调，但不用它当主文字色（个别品类色偏亮）
        acc = accent if _lum(accent) > 70 else acc
        # 暗色底只用纯基色：一旦掺进品类色，所有暗色海报都会染成同一种深红
        bg = DARK_BASE[(seed // 3) % len(DARK_BASE)]
        ink = (12, 12, 16)
        panel = _mix((10, 10, 14), accent, 0.10)
    else:
        idx = (seed // 7) % len(BRIGHT_SETS)
        bg, ink, acc = BRIGHT_SETS[idx]
        # 品类色只保留少量偏移，避免同一页全是同一个色系
        acc = _mix(acc, accent, 0.35)
        fg, dim = ink, _mix(ink, bg, 0.35)
        panel = ink

    # swiss 上半纸面、下半照片：文字集中在纸面区，日期压在下半照片上（白字）
    layout = {"swiss": "paper", "pop": "band", "slash": "band"}.get(style, "bottom")
    return {
        "style": style,
        "bg": bg, "ink": ink, "fg": fg, "dim": dim, "accent": acc,
        "panel": panel, "layout": layout,
        "dark": style in dark_styles or invert,
        "invert": invert,
        # 横带里的文字色：带子是深色时用白色
        "band_fg": (255, 255, 255),
    }


def _is_real_poster(path: str) -> bool:
    """底图来源判断：真实官方海报（concerts/ 下）还是 AI 底图（plates/ 下）。

    真实海报自带别人的标题、艺人名和主办 logo，直接当底图会出现"文不对题"，
    所以要多做一层"去字化"处理；AI 底图本来就是无字的，正常调色即可。
    """
    p = path.replace("\\", "/").lower()
    return "/posters/concerts/" in p


def _strip_text(img: Image.Image, seed: int) -> Image.Image:
    """真实海报去字化：强量化色块 + 双色调 + 颗粒。

    为什么必须这么狠（四轮实测的结论，别再往回退）
    --------------------------------------------
    原海报上的大字对比极高（纯白字压深底，亮度差 160+）：
    - 高斯模糊 1/12 → 笔画弯钩清晰可读；
    - 局部对比压缩（高频只留 14%）→ 仍是可辨的笔画形状；
    - 叠 64% 品牌色蒙版 → 白字还是比背景亮一大截。
    要把 165 的对比压到不可见，蒙版得到 95% 以上，那时人像也没了。

    唯一可靠的做法是让文字在像素层就不存在：长边缩到 1/40 后，
    一个 40px 高的字在缩略图上占不到 1 个像素，笔画直接消失；
    留下来的是人物剪影、追光、天空这些大块色域，正好当氛围底。
    最后叠一层颗粒，把"低分辨率"变成"刻意的粗纹质感"。
    """
    size = img.size
    small = (max(8, size[0] // 40), max(8, size[1] // 40))
    img = img.resize(small, Image.BOX).resize(size, Image.BILINEAR)
    img = img.filter(ImageFilter.GaussianBlur(4.0))
    img = ImageEnhance.Color(img).enhance(1.45)

    gray = img.convert("L")
    duo = DUOS[(seed >> 5) % len(DUOS)]
    mapped = ImageOps.colorize(gray, black=duo[0], white=duo[1]).convert("RGB")
    img = Image.blend(img, mapped, 0.60)

    # 颗粒：按 seed 造可复现噪声。PIL 的 effect_noise 不能设种子，
    # 会让同一场次每次生成结果不同，破坏幂等。
    rnd = random.Random(seed & 0x7FFFFFFF)
    nw, nh = max(8, size[0] // 3), max(8, size[1] // 3)
    noise = Image.frombytes("L", (nw, nh), bytes(rnd.getrandbits(8) for _ in range(nw * nh)))
    noise = noise.resize(size, Image.BILINEAR)
    img = Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.10)

    dark = Image.new("RGB", img.size, (8, 8, 12))
    return Image.blend(img, dark, 0.18 + ((seed >> 11) % 4) * 0.04)


def _photo(path: str, seed: int, size=(W, H), zoom: float = 1.0,
           clean: bool = True, flip: bool | None = None) -> Image.Image:
    """读底图并裁成目标比例：cover 缩放 + 取景偏移 + 左右翻转。

    clean=False 用于「原样复用」：同艺人的往年海报本身就是对的素材，
    不能去字、更不能镜像（镜像会把海报上的中文变成反字）。
    """
    img = Image.open(path).convert("RGB")
    real = _is_real_poster(path)
    # AI 底图底部带生成水印，裁掉；真实海报不能裁，否则会切掉画面内容
    if not real:
        img = img.crop((0, 0, img.width, max(1, img.height - PLATE_TRIM_BOTTOM)))
    tw, th = size
    scale = max(tw / img.width, th / img.height) * zoom
    nw, nh = int(img.width * scale) + 1, int(img.height * scale) + 1
    img = img.resize((nw, nh), Image.LANCZOS)
    dx = int((nw - tw) * (((seed >> 6) % 5) / 4))
    dy = int((nh - th) * (((seed >> 9) % 5) / 4))
    img = img.crop((dx, dy, dx + tw, dy + th))
    if flip is None:
        flip = bool(seed & 1)
    if flip:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    if real and clean:                  # 真实海报：抹掉原图文案，只当氛围底
        img = _strip_text(img, seed)
    return img


def _grade(img: Image.Image, seed: int, accent: tuple, amount: float = 0.38) -> Image.Image:
    """照片调色：色相微移 + 饱和/对比调整 + 双色调映射。"""
    shift = ((seed >> 5) % 23) - 11
    if shift:
        hsv = img.convert("HSV")
        h, s, v = hsv.split()
        h = h.point(lambda x: (x + int(shift * 255 / 360)) % 256)
        img = Image.merge("HSV", (h, s, v)).convert("RGB")

    img = ImageEnhance.Color(img).enhance(0.80 + ((seed >> 8) % 5) * 0.08)
    img = ImageEnhance.Contrast(img).enhance(1.02 + ((seed >> 11) % 4) * 0.05)

    duo = DUOS[(seed >> 7) % len(DUOS)]
    gray = img.convert("L")
    mapped = ImageOps.colorize(gray, black=duo[0], white=duo[1]).convert("RGB")
    return Image.blend(img, mapped, amount)


def _illustrate(plate: str, seed: int, mode: str, size=(W, H),
                zoom: float = 1.03) -> Image.Image:
    """把舞台照片转成「插画」：丝网印刷 / 赛璐璐 / 霓虹 / 双色网点。

    为什么必须插画化
    ----------------
    底图是写实舞台照，原样铺满会和官方海报抢辨识度；而纯几何图形
    （早期的同心圆、方块阵列）缩成 200px 卡片后就是一张占位图 —— 一页里
    七八张长得一样，这是被反复吐槽的点。插画化取中间态：保留「有舞台、
    有光、有人」的叙事，又一眼能看出是设计过的封面。

    四种画风都只依赖 PIL + numpy，按 id 稳定复现，不引入外部素材。
    """
    img = _photo(plate, seed, size=size, zoom=zoom)
    # 底图偏暗，插画化前先提亮加饱和，否则 posterize 出来是一团黑
    img = ImageEnhance.Brightness(img).enhance(1.16 + ((seed >> 4) % 5) * 0.07)
    img = ImageEnhance.Color(img).enhance(1.45 + ((seed >> 9) % 4) * 0.14)
    duo = DUOS[(seed >> 7) % len(DUOS)]

    if mode == "screen":
        # 丝网印刷（波普）：降噪 → 压到 7 个色阶 → 双色调映射
        img = img.filter(ImageFilter.MedianFilter(3))
        q = img.quantize(colors=7, method=Image.MEDIANCUT).convert("RGB")
        q = ImageEnhance.Color(q).enhance(1.18)
        mapped = ImageOps.colorize(q.convert("L"), black=duo[0], white=duo[1]).convert("RGB")
        img = Image.blend(q, mapped, 0.44)
        return ImageEnhance.Contrast(img).enhance(1.14)

    if mode == "anime":
        # 赛璐璐（动画背景）：先降采样把细节磨平，再压成 9 色块。
        # 不再逐块描黑边：量化的色块边界本来就很密，描完满屏都是细线，
        # 缩略图上像一层噪点（实测两版）。改成把暗部统一压成深紫，
        # 得到动画里那种「分色阴影」的块面感，画面干净得多。
        img = ImageEnhance.Brightness(img).enhance(1.42)
        img = img.resize((max(1, size[0] // 2), max(1, size[1] // 2)), Image.BILINEAR).resize(size, Image.BILINEAR)
        sm = img.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.GaussianBlur(1.0))
        q = sm.quantize(colors=12, method=Image.MEDIANCUT).convert("RGB")
        q = ImageEnhance.Color(q).enhance(1.34)
        gray = ImageOps.autocontrast(q.convert("L"))
        shadow = gray.point(lambda v: 255 if v < 104 else 0).filter(ImageFilter.GaussianBlur(2.5))
        return Image.composite(Image.new("RGB", q.size, (26, 18, 42)), q, shadow)

    if mode == "neon":
        # 霓虹：青 + 品红两组色映射用 screen 叠在一起，再补一层模糊辉光
        gray = img.convert("L")
        cyan = ImageOps.colorize(gray, black=(6, 9, 30), white=(126, 246, 255)).convert("RGB")
        mag = ImageOps.colorize(gray, black=(22, 6, 30), white=(255, 122, 206)).convert("RGB")
        mag = Image.blend(mag, Image.new("RGB", mag.size, (0, 0, 0)), 0.42)
        neon = ImageChops.screen(cyan, mag)
        glow = neon.filter(ImageFilter.GaussianBlur(13))
        neon = ImageChops.screen(neon, glow.point(lambda v: int(v * 0.42)))
        # 留一点原片的色相，避免所有霓虹都长成同一张
        return Image.blend(neon, img, 0.28)

    # riso：双色孔版印刷，暖墨 + 米黄纸，反差大、留细节
    gray = img.convert("L")
    mapped = ImageOps.colorize(gray, black=duo[0], white=duo[1]).convert("RGB")
    return Image.blend(img, mapped, 0.62)


def _halftone(img: Image.Image, seed: int, ink=(28, 20, 20), paper=(246, 240, 228),
              step: int = 7) -> Image.Image:
    """真正的半调网点：每个 step×step 格里按明暗画大小不同的实心点。

    缩放近似（先缩小再放大）做不出网点，只会得到马赛克方块；这里按像素
    距离向量化计算，480k 像素一次算完，单张十几毫秒。
    """
    import numpy as np

    w, h = img.size
    # 底图普遍偏暗，先拉伸对比，再按中位亮度自适应抬中间调：
    # 固定 gamma 会让暗场次印成一团黑、亮场次糊成一片白（实测两种都出现过）
    gray_img = ImageOps.autocontrast(img.convert("L"))
    probe = sorted(gray_img.resize((32, 48), Image.BOX).getdata())
    med = probe[len(probe) // 2]
    gamma = min(0.96, max(0.58, 0.58 + med / 420))
    gray_img = gray_img.point(lambda v: int(255 * (v / 255) ** gamma))
    gray = np.asarray(gray_img.resize((max(1, w // step), max(1, h // step)),
                                      Image.BOX), dtype=np.float32)
    # 每个 cell 的灰度铺回像素网格
    val = np.repeat(np.repeat(gray, step, axis=0), step, axis=1)[:h, :w]
    yy, xx = np.mgrid[0:h, 0:w]
    cx = (xx % step) - (step - 1) / 2
    cy = (yy % step) - (step - 1) / 2
    dist = np.sqrt(cx * cx + cy * cy)
    # 暗处点大、亮处点小（经典 30% 网点）
    rad = (1.0 - val / 255.0) * (step * 0.66) + 0.35
    dot = dist <= rad

    out = np.empty((h, w, 3), dtype=np.uint8)
    out[:, :] = paper
    out[dot] = ink
    # 逐场微调网点色，同一页里不会所有网点图都是同一种墨色
    tint = ((seed >> 11) % 3)
    if tint == 1:
        out[dot] = (26, 30, 44)
    elif tint == 2:
        out[dot] = (48, 24, 30)
    return Image.fromarray(out, "RGB")


def _vignette(img: Image.Image, strength: int = 70) -> Image.Image:
    """四周压暗，让注意力集中在画面中部。"""
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    for i in range(strength):
        d.ellipse([-i * 3 - 40, -i * 3 - 40, W + i * 3 + 40, H + i * 3 + 40],
                  outline=int(3 + i * 1.6))
    mask = mask.filter(ImageFilter.GaussianBlur(24))
    return Image.composite(Image.new("RGB", (W, H), (8, 8, 12)), img, mask)


def _top_fade(img: Image.Image, color=(6, 6, 10), height=150, strength=110):
    """顶部渐入纯色，给角标留一块干净的底。"""
    grad = Image.new("L", (1, H), 0)
    for y in range(H):
        if y < height:
            grad.putpixel((0, y), int(strength * (1 - y / height) ** 1.4))
        else:
            grad.putpixel((0, y), 0)
    return Image.composite(Image.new("RGB", (W, H), color), img,
                           grad.resize((W, H)).filter(ImageFilter.GaussianBlur(2)))


def _solid_band(img: Image.Image, color=(8, 8, 12), start=400, full=520):
    """底部整块压成纯色：过渡带很窄，之后完全不透明。

    和 _bottom_fade 的区别是"到点即满"——渐隐留半透明的话，原海报底部的
    白色日期、票价会从过渡带里透出来，和新排的文字糊在一起。
    """
    grad = Image.new("L", (1, H), 0)
    for y in range(H):
        if y <= start:
            a = 0
        elif y >= full:
            a = 255
        else:
            a = int(255 * ((y - start) / (full - start)) ** 0.9)
        grad.putpixel((0, y), a)
    return Image.composite(Image.new("RGB", (W, H), color), img, grad.resize((W, H)))


def _bottom_fade(img: Image.Image, color=(10, 10, 14), start=340, strength=225):
    """底部渐入纯色，形成干净的排版区。"""
    grad = Image.new("L", (1, H), 0)
    for y in range(H):
        if y < start:
            grad.putpixel((0, y), 0)
        else:
            k = (y - start) / max(1, H - start)
            grad.putpixel((0, y), int(strength * (k ** 1.3)))
    return Image.composite(Image.new("RGB", (W, H), color), img,
                           grad.resize((W, H)).filter(ImageFilter.GaussianBlur(2)))


def _layer():
    """返回 (透明图层, 其 Draw)，最后用 _flatten 合成，避免半透明叠在 RGB 上失效。"""
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    return ov, ImageDraw.Draw(ov)


def _flatten(img: Image.Image, ov: Image.Image) -> Image.Image:
    return Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")


def _grid(ov, step, color, alpha=14):
    d = ImageDraw.Draw(ov)
    for x in range(0, W + step, step):
        d.line([(x, 0), (x, H)], fill=color + (alpha,), width=1)
    for y in range(0, H + step, step):
        d.line([(0, y), (W, y)], fill=color + (alpha,), width=1)


# ---------------------------------------------------------------- 八种背景
def _bg_noir(t, plate, row, seed):
    """照片满幅 + 暗角 + 底部渐暗，最经典的一种。"""
    img = _photo(plate, seed, zoom=1.02 + ((seed >> 3) % 7) * 0.03)
    img = _grade(img, seed, t["accent"])
    img = _vignette(img)
    return _bottom_fade(img, (10, 10, 14), start=320, strength=228)


def _bg_reuse(t, plate, row, seed):
    """原样复用同艺人的往年海报：不糊、不翻、不调色，只用底部信息带盖掉旧城市和日期。

    这是「周杰伦这站没图，就把他上站的海报改个日子」最贴近的做法：
    同一位艺人的海报上，艺人名和巡演名本来就是对的，错的只有「某站 + 某月某日 + 场馆」
    这几个字 —— 而它们几乎都印在海报最底部，用我们自己的信息条整条盖住即可。
    相比把整张碾成色块，这样既保住了官方海报的画质，也不会露出别人的名字。
    """
    # 取景放大比例随 seed 变化：同一张底图被两场复用时，构图不会长得一模一样
    img = _photo(plate, seed, zoom=1.03 + ((seed >> 4) % 4) * 0.035, clean=False, flip=False)
    # 调色强度也要够：同一位艺人的两张卡并排时，靠色相/饱和的差异把两张分开
    img = _grade(img, seed, t["accent"], amount=0.30)
    # 顶部轻压暗：原海报顶部常有巨大的巡演名，我们的品类角标直接压上去会看不清
    img = _top_fade(img, (6, 6, 10), 150, 110)
    # 下 46% 整块压黑：旧的城市/日期/票价/艺人落款全在渐变里被吃掉。
    # 斜率要陡（410→530 就压满），否则白字会从半透明的过渡带里透出来。
    return _solid_band(img, (8, 8, 12), start=410, full=530)


def _bg_pop(t, plate, row, seed):
    """波普拼贴：丝网印刷插画打底，上层压色块与棋盘格。

    早期这里是纯几何图形（同心圆 / 方块阵列），缩略图上就是一张配色卡，
    一页里出现两三张就分不清。现在图形只做「版式层」，底下的舞台画面
    才是内容；几何依然按 seed 在三种构图间切换，观感差异靠构图不在配色。
    """
    rnd = random.Random(seed)
    img = _illustrate(plate, seed, "screen")
    ov, d = _layer()
    acc, ink, bg = t["accent"], t["ink"], t["bg"]
    kind = (seed >> 4) % 3

    if kind == 0:                                   # 下半纯色块 + 大圆拱出
        d.rectangle([0, 468, W, H], fill=bg + (255,))
        d.ellipse([-70, 320, 330, 720], fill=_mix(acc, bg, 0.55) + (255,))
        d.ellipse([W - 170, 372, W + 120, 662], fill=_mix(acc, bg, 0.28) + (120,))
        d.line([(0, 468), (W, 468)], fill=acc + (255,), width=5)
    elif kind == 1:                                 # 斜条纹（半透明，透出画面）
        for i in range(-4, 12):
            x0 = i * 78
            d.polygon([(x0, -40), (x0 + 38, -40),
                       (x0 + 38 - 300, H + 40), (x0 - 300, H + 40)],
                      fill=_mix(acc, bg, 0.22) + (118,))
        d.rectangle([0, 0, W, 12], fill=acc + (255,))
        d.rectangle([0, 468, W, H], fill=bg + (255,))
    else:                                           # 圆环 + 斜线 + 下半纯色
        for i, r in enumerate((150, 232, 314)):
            d.ellipse([W * 0.72 - r, 246 - r, W * 0.72 + r, 246 + r],
                      outline=_mix(acc, bg, 0.12) + (156 - i * 34,), width=8)
        d.line([(0, 336), (W, 336)], fill=acc + (150,), width=3)
        d.rectangle([0, 468, W, H], fill=bg + (255,))

    # 一条贯穿的细线，压住几何块的碎感
    d.line([(0, 392), (W, 392)], fill=ink + (70,), width=2)
    img = _flatten(img, ov)

    # 整体叠一层品类色：插画原色很杂，不统一的话和几何块撞色
    tint = Image.new("RGB", (W, H), _mix(bg, acc, 0.30))
    img = Image.blend(img, tint, 0.13)

    # 中央横带：承载文字，整块不透明，压住底下的画面
    band, bd = _layer()
    bd.rectangle([0, 404, W, 636], fill=ink + (240,))
    bd.rectangle([0, 404, 14, 636], fill=acc + (255,))
    bd.line([(0, 404), (W, 404)], fill=acc + (190,), width=2)
    img = _flatten(img, band)

    # 日期区整块回到亮底：波普配色下 fg 是深字，压在插画/暗面上会读不出来
    veil = Image.new("L", (1, H), 0)
    for y in range(H):
        if y >= 622:
            veil.putpixel((0, y), int(255 * min(1.0, (y - 622) / 54) ** 0.8))
    img = Image.composite(Image.new("RGB", (W, H), _mix(bg, (0, 0, 0), 0.04)),
                          img, veil.resize((W, H)))
    return img


def _bg_swiss(t, plate, row, seed):
    """上半纸面排版 + 下半整幅插画（剧院节目单式的国际主义版式）。

    早期这里完全没有照片，只有一个巨大的月份数字和几条线，缩略成卡片后
    就是一张"印刷品占位符"。现在下半张是赛璐璐插画，上半张留给排版，
    中间用一道强调色横线切开 —— 既有画面，又不丢掉原来的版式气质。
    """
    img = Image.new("RGB", (W, H), t["bg"])
    fg, acc = t["fg"], t["accent"]          # 线条/数字跟随前景色：暗色版自动变白

    # 下半：插画；交界处向上渐隐到纸色，避免照片像贴上去的硬边
    ph = _illustrate(plate, seed, "anime", size=(W, H - 368), zoom=1.05)
    img.paste(ph, (0, 368))
    fade = Image.new("L", (1, 150), 0)
    for y in range(150):
        fade.putpixel((0, y), int(255 * (1 - y / 150) ** 1.5))
    img.paste(Image.new("RGB", (W, 150), t["bg"]), (0, 368), fade.resize((W, 150)))

    ov, d = _layer()
    # 纸面上的线组与色块（保留瑞士排版的语言）
    d.line([(44, 96), (W - 44, 96)], fill=fg + (90,), width=2)
    d.rectangle([W - 44 - 84, 46, W - 44, 66], fill=acc + (255,))
    for i, wl in enumerate((120, 66)):
        d.line([(44, 112 + i * 9), (44 + wl, 112 + i * 9)], fill=fg + (45,), width=1)

    # 巨大的月份数字：纸面水印，压得很淡，只做视觉重心
    mm = (row.get("_mmdd") or "").split(".")[0]
    if mm.isdigit():
        f_big = ImageFont.truetype(F_NUM, 156, index=0)
        d.text((W - 26, 306), mm, font=f_big, fill=fg + (22,), anchor="rs")

    # 交界：强调色粗线 + 一条细线
    d.line([(0, 360), (W, 360)], fill=acc + (255,), width=6)
    d.line([(0, 368), (W, 368)], fill=fg + (60,), width=1)
    if (seed >> 13) & 1:                    # 一半场次顶部再加一条通栏色带
        d.rectangle([0, 0, W, 12], fill=acc + (255,))
    img = _flatten(img, ov)

    # 照片顶部轻压 + 底部压暗：白字日期要落在暗处
    grad = Image.new("L", (1, H), 0)
    for y in range(368, 500):
        grad.putpixel((0, y), int(58 * (1 - (y - 368) / 132) ** 1.4))
    img = Image.composite(Image.new("RGB", (W, H), (6, 6, 10)), img, grad.resize((W, H)))
    return _bottom_fade(img, (8, 8, 12), start=642, strength=196)


def _bg_window(t, plate, row, seed):
    """亮底 + 圆形/拱形/圆角方窗口内嵌照片，窗口外留白。

    同一种风格在一页里可能出现两次，所以窗口的形状、水平位置、尺寸
    都由 seed 决定（3×3×2），保证两张「拱门」不会像同一张。
    """
    img = Image.new("RGB", (W, H), t["bg"])
    ov, d = _layer()
    ink, acc = t["ink"], t["accent"]

    # 背景装饰：一个大半圆 + 细线，位置随 seed
    if seed & 2:
        d.ellipse([-200, -160, 340, 380], fill=_mix(t["bg"], acc, 0.14) + (255,))
    else:
        d.rectangle([0, 0, W, 300], fill=_mix(t["bg"], acc, 0.12) + (255,))

    # 窗口：形状 3 档 × 水平位置 3 档 × 尺寸 2 档
    shape = (seed >> 4) % 3
    bw = 380 if (seed >> 8) & 1 else 336
    left = (W - bw) // 2 + ((seed >> 6) % 3 - 1) * 46
    top = 128
    box = [left, top, left + bw, top + bw]

    if shape == 0:      # 圆形
        d.ellipse(box, fill=ink + (255,))
    elif shape == 1:    # 拱形（上半圆 + 下方矩形）
        d.pieslice([left, top, left + bw, top + bw], 180, 360, fill=ink + (255,))
        d.rectangle([left, top + bw // 2, left + bw, top + bw], fill=ink + (255,))
    else:               # 大圆角方
        d.rounded_rectangle(box, radius=48, fill=ink + (255,))

    img = _flatten(img, ov)

    # 在窗口内嵌照片
    ph = _photo(plate, seed, size=(bw, bw))
    ph = _grade(ph, seed, acc, amount=0.30)
    mask = Image.new("L", (bw, bw), 0)
    md = ImageDraw.Draw(mask)
    if shape == 0:
        md.ellipse([0, 0, bw - 1, bw - 1], fill=255)
    elif shape == 1:
        md.pieslice([0, 0, bw - 1, bw - 1], 180, 360, fill=255)
        md.rectangle([0, bw // 2, bw - 1, bw - 1], fill=255)
    else:
        md.rounded_rectangle([0, 0, bw - 1, bw - 1], radius=44, fill=255)
    img.paste(ph, (left, top), mask)

    # 窗口描边
    ov2, d2 = _layer()
    if shape == 0:
        d2.ellipse(box, outline=acc + (255,), width=5)
    elif shape == 1:
        d2.arc([left, top, left + bw, top + bw], 180, 360, fill=acc + (255,), width=5)
        d2.line([(left, top + bw // 2), (left, top + bw)], fill=acc + (255,), width=5)
        d2.line([(left + bw, top + bw // 2), (left + bw, top + bw)], fill=acc + (255,), width=5)
    else:
        d2.rounded_rectangle(box, radius=48, outline=acc + (255,), width=5)
    return _flatten(img, ov2)


def _bg_split(t, plate, row, seed):
    """上半照片、下半纯色块，中间一条强调色分隔线。"""
    ph = _photo(plate, seed, size=(W, 480))
    ph = _grade(ph, seed, t["accent"], amount=0.34)
    img = Image.new("RGB", (W, H), t["panel"])
    img.paste(ph, (0, 0))

    ov, d = _layer()
    # 照片与色块之间的一条强调色
    d.rectangle([0, 474, W, 486], fill=t["accent"] + (255,))
    # 色块里加一点竖向细纹，避免整块死板
    for x in range(0, W, 24):
        d.line([(x, 490), (x, H)], fill=(255, 255, 255, 10), width=1)
    # 左上角照片压暗，让角标可读
    d.rectangle([0, 0, W, 110], fill=(0, 0, 0, 90))
    return _flatten(img, ov)


def _bg_grain(t, plate, row, seed):
    """双色孔版 + 半调网点：整幅舞台画面被印成一层网点。

    原来是「米白纸 + 大号日期 + 一小块网点带」，画面完全是空的；
    现在把底图先做双色插画、再转真正的大小可变网点，保留印刷品气质的同时
    有了内容。网点覆盖全幅，下半部渐隐回纸色以保证文字可读。
    """
    ill = _illustrate(plate, seed, "riso", zoom=1.02)
    paper = t["bg"] if _lum(t["bg"]) > 150 else (244, 238, 226)
    ink = (34, 26, 24) if _lum(paper) > 150 else (238, 234, 226)
    img = _halftone(ill, seed, ink=ink, paper=paper, step=8)

    # 孔版错位：单独印一版强调色网点，往右下挪 3px 叠上去，像套印没对准
    acc_plate = _halftone(ill, seed ^ 0x5A5A, ink=t["accent"], paper=(0, 0, 0), step=8)
    acc_plate = acc_plate.point(lambda v: int(v * 0.13))
    img = ImageChops.add(img, ImageChops.offset(acc_plate, 3, 2))

    ov, d = _layer()
    fg, acc = t["fg"], t["accent"]

    # 文字区渐隐回纸色（92%）：网点只做背景，字必须干净利落
    veil = Image.new("L", (1, H), 0)
    for y in range(H):
        if y > 392:
            veil.putpixel((0, y), int(234 * min(1.0, (y - 392) / 130) ** 1.3))
    img = Image.composite(Image.new("RGB", (W, H), paper), img, veil.resize((W, H)))

    # 大号日期水印：压在右上，用纸色反相（很淡）
    mmdd = row.get("_mmdd") or ""
    if mmdd:
        f_big = ImageFont.truetype(F_SER, 150, index=0)
        d.text((W - 34, 300), mmdd.replace(".", "·"), font=f_big,
               fill=fg + (26,), anchor="rs")

    # 线组 + 双线边框 + 强调色短线（原来的印刷语言，保留）
    for i, wl in enumerate((190, 120, 260)):
        d.line([(44, 92 + i * 12), (44 + wl, 92 + i * 12)], fill=fg + (110,), width=2)
    d.rectangle([26, 26, W - 26, H - 26], outline=fg + (105,), width=2)
    d.rectangle([34, 34, W - 34, H - 34], outline=fg + (50,), width=1)
    d.rectangle([44, 44, 44 + 72, 50], fill=acc + (255,))
    d.rectangle([W - 44 - 18, H - 44 - 18, W - 44, H - 44], fill=acc + (255,))

    img = _flatten(img, ov)
    # 纸纹噪点
    noise = Image.effect_noise((W, H), 20).convert("RGB")
    return Image.blend(img, noise, 0.04)


def _bg_slash(t, plate, row, seed):
    """斜切拼贴：照片被斜切成条，再加对角色块，文字压在暗块上。"""
    img = Image.new("RGB", (W, H), t["bg"])
    ph = _photo(plate, seed, zoom=1.05)
    ph = _grade(ph, seed, t["accent"], amount=0.50)

    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    if seed & 2:
        md.polygon([(0, 0), (W, 0), (W, 470), (0, 590)], fill=255)
    else:
        md.polygon([(0, 0), (W, 0), (W, 590), (0, 470)], fill=255)
    img.paste(ph, (0, 0), mask)

    ov, d = _layer()
    # 对角深色块（承载文字）
    if seed & 2:
        d.polygon([(0, 560), (W, 440), (W, H), (0, H)], fill=t["ink"] + (252,))
    else:
        d.polygon([(0, 440), (W, 560), (W, H), (0, H)], fill=t["ink"] + (252,))
    # 斜边上的强调色细条
    if seed & 2:
        d.polygon([(0, 560), (W, 440), (W, 462), (0, 582)], fill=t["accent"] + (255,))
    else:
        d.polygon([(0, 440), (W, 560), (W, 582), (0, 462)], fill=t["accent"] + (255,))
    # 照片区上方压暗，角标可读
    d.rectangle([0, 0, W, 96], fill=(0, 0, 0, 80))
    return _flatten(img, ov)


def _bg_mesh(t, plate, row, seed):
    """霓虹夜景：霓虹插画压暗 + 网格 + 同心环 + 斜向光带。

    原来这里是纯渐变 + 几道圈，卡片上就是一张深色占位图（被吐槽"太简略、
    每张都一样"的原型）。现在底下是一张霓虹化的现场画面：舞台、光束、
    人海都在，网格和圆圈退成版式层，观感立刻有内容。
    """
    img = _illustrate(plate, seed, "neon")
    # 只轻压一层：压太狠的话底下的画面会被吃掉，一页里几张网格看着就像同一张
    img = Image.blend(img, Image.new("RGB", (W, H), _mix(t["bg"], (0, 0, 0), 0.35)), 0.26)

    # 网格 + 同心圆环；光晕色从一组互补色里取，避免几张网格全是同一种红
    tints = [(255, 72, 96), (72, 214, 240), (255, 150, 61),
             (170, 222, 110), (255, 96, 168), (130, 160, 255)]
    tint = tints[(seed >> 6) % len(tints)]
    ov, d0 = _layer()
    _grid(ov, 48, (255, 255, 255), 14)
    cx, cy = W // 2 + (seed % 3 - 1) * 90, 296
    for i, rad in enumerate((88, 148, 214, 286)):
        d0.ellipse([cx - rad, cy - rad, cx + rad, cy + rad],
                   outline=tint + (46 - i * 8,), width=2)
    img = _flatten(img, ov)

    # 几条斜向光带
    rnd = random.Random(seed)
    ov2, d2 = _layer()
    for i in range(3):
        y0 = 120 + i * 150 + rnd.randint(-30, 30)
        d2.line([(-40, y0 + 90), (W + 40, y0 - 90)], fill=t["accent"] + (54,), width=2)
    img = _flatten(img, ov2)

    return _bottom_fade(img, (6, 6, 10), start=392, strength=196)


_BG = {
    "noir": _bg_noir, "pop": _bg_pop, "swiss": _bg_swiss, "window": _bg_window,
    "split": _bg_split, "grain": _bg_grain, "slash": _bg_slash, "mesh": _bg_mesh,
    "reuse": _bg_reuse,
}


# ---------------------------------------------------------------- 文字排版
def _wrap(d, text: str, font, max_w: int, max_lines: int = 3):
    """按像素宽度折行；含空格时按单词折，避免把英文词切两半。"""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if " " in text:
        lines, cur = [], ""
        for word in text.split(" "):
            cand = word if not cur else cur + " " + word
            if d.textlength(cand, font=font) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
    else:
        lines, cur = [], ""
        # 中文没有空格，但仍有「·｜/——」这类可断点，优先在它们之后折行，
        # 避免把「永恒——理查德」切成「永恒——理 / 查德」
        breaks = "·｜|/—"
        for ch in text:
            if d.textlength(cur + ch, font=font) <= max_w:
                cur += ch
            else:
                cut = max((cur.rfind(c) for c in breaks), default=-1)
                if 0 <= cut < len(cur) - 1:
                    lines.append(cur[:cut + 1])
                    cur = cur[cut + 1:] + ch
                else:
                    if cur:
                        lines.append(cur)
                    cur = ch
        if cur:
            lines.append(cur)
    return lines[:max_lines]


def _fit(d, text, max_w, max_h, sizes, path=F_BOLD, max_lines=3, lead=1.16):
    """字号自适应：从大到小尝试，直到行数与高度都不超限。"""
    for s in sizes:
        f = ImageFont.truetype(path, s, index=0)
        lines = _wrap(d, text, f, max_w, max_lines)
        lh = int(s * lead)
        if lines and len(lines) * lh <= max_h:
            return f, lines, lh
    s = sizes[-1]
    f = ImageFont.truetype(path, s, index=0)
    return f, _wrap(d, text, f, max_w, max_lines), int(s * lead)


def _date_parts(row):
    """把 start_time 拆成 MM.DD 与星期。"""
    day = str(row.get("start_time") or "")[:10]
    if re.match(r"\d{4}-\d{2}-\d{2}", day):
        try:
            dt = datetime.strptime(day, "%Y-%m-%d")
            return f"{dt.month}.{dt.day:02d}", WEEKDAY[dt.weekday()]
        except Exception:
            pass
    return (day[5:].replace("-", ".") if len(day) >= 10 else day), ""


def _badge(d, t, x, y, text, dark_bg=False):
    """品类角标：色块 + 白字（暗底）或深色字（亮底）。"""
    f = ImageFont.truetype(F_BOLD, 17, index=0)
    tw = int(d.textlength(text, font=f))
    d.rounded_rectangle([x, y, x + tw + 26, y + 32], radius=3,
                        fill=t["accent"] + (240,))
    d.text((x + 13, y + 7), text, font=f, fill=(255, 255, 255, 255))


def _loc_text(city: str, venue: str) -> str:
    """「城市 · 场馆」：场馆名本身已带城市名时不再重复一遍。

    采集来的 data 里常出现「成都 · 成都五粮液文化体育中心」这种重复。
    """
    c, v = (city or "").strip(), (venue or "").strip()
    if not v:
        return c
    if not c or v.startswith(c):
        return v
    return f"{c} · {v}"


def _draw_info(img: Image.Image, row: dict, t: dict) -> None:
    """按流派布局排文字：角标、艺人名、副标题、日期、城市场馆。"""
    d = ImageDraw.Draw(img, "RGBA")
    artist = row.get("_artist") or "现场演出"
    sub = row.get("_sub") or ""
    city = row.get("city") or ""
    venue = row.get("venue") or ""
    cat = row.get("category") or "演出"
    if row.get("_mmdd") is not None:
        mmdd, wd = row["_mmdd"], row.get("_wd") or ""
    else:
        mmdd, wd = _date_parts(row)
    fg, dim, acc = t["fg"], t["dim"], t["accent"]
    layout = t["layout"]
    shadow = (0, 0, 0, 120) if t["dark"] else None

    def put(xy, txt, font, fill, anchor="ls"):
        if shadow:
            d.text((xy[0] + 1, xy[1] + 2), txt, font=font, fill=shadow, anchor=anchor)
        d.text(xy, txt, font=font, fill=fill, anchor=anchor)

    def clip(txt, font, max_w):
        if d.textlength(txt, font=font) <= max_w:
            return txt
        while txt and d.textlength(txt + "…", font=font) > max_w:
            txt = txt[:-1]
        return txt + "…"

    # ---------------- 纸面 + 照片（paper 布局：上排字、下排画面）
    if layout == "paper":
        _badge(d, t, 44, 44, cat)
        # 逐个降档试：末行只剩一两个字（「王嘉尔魔术师 / 2」）说明断得难看
        f_a, lines, lh = None, [], 0
        for s in (96, 84, 78, 68, 60, 50):
            f_a, lines, lh = _fit(d, artist, W - 88, 196, (s,),
                                  max_lines=2, lead=1.04)
            if not (len(lines) > 1 and len(lines[-1]) <= 2):
                break
        y = 292 - (len(lines) - 1) * lh
        for ln in lines:
            put((44, y), ln, f_a, fg + (255,))
            y += lh
        if sub:
            f_s = ImageFont.truetype(F_REG, 22, index=0)
            for ln in _wrap(d, sub, f_s, W - 88, 1):
                put((44, 330), ln, f_s, dim + (240,))

        # 年份：纸面右上角，弱化处理
        yr = str(row.get("start_time") or "")[:4]
        if yr.isdigit():
            d.text((W - 44, 72), yr, font=ImageFont.truetype(F_SER, 20, index=0),
                   fill=dim + (170,), anchor="ra")

        # 照片区：日期与城市用白字（下方已渐变压暗），加一层阴影保证可读
        f_d = ImageFont.truetype(F_NUM, 74, index=0)
        d.text((42, 745), mmdd, font=f_d, fill=(0, 0, 0, 150), anchor="ls")
        d.text((40, 742), mmdd, font=f_d, fill=(255, 255, 255, 255), anchor="ls")
        if wd:
            d.text((40 + d.textlength(mmdd, font=f_d) + 14, 736), wd,
                   font=ImageFont.truetype(F_REG, 20, index=0),
                   fill=(255, 255, 255, 225), anchor="ls")
        f_c = ImageFont.truetype(F_REG, 20, index=0)
        d.text((42, 782), clip(_loc_text(city, venue), f_c, W - 84),
               font=f_c, fill=(255, 255, 255, 228), anchor="ls")
        return

    # ---------------- 顶部（top 布局：巨大字压在上半部）
    if layout == "top":
        _badge(d, t, 44, 44, cat)
        f_a, lines, lh = _fit(d, artist, W - 88, 286, (94, 82, 72, 62, 54),
                              max_lines=3, lead=1.06)
        y = 300 + lh * 0.72
        for ln in lines:
            put((44, y), ln, f_a, fg + (255,))
            y += lh
        if sub:
            f_s = ImageFont.truetype(F_REG, 23, index=0)
            for i, ln in enumerate(_wrap(d, sub, f_s, W - 88, 2)):
                put((44, y + 6 + i * 30), ln, f_s, dim + (235,))

        # 底部：大日期 + 城市
        f_d = ImageFont.truetype(F_NUM, 78, index=0)
        put((42, 742), mmdd, f_d, fg + (255,))
        if wd:
            d.text((42 + d.textlength(mmdd, font=f_d) + 16, 738), wd,
                   font=ImageFont.truetype(F_REG, 22, index=0), fill=dim + (220,),
                   anchor="ls")
        f_c = ImageFont.truetype(F_REG, 20, index=0)
        d.text((44, 786), clip(_loc_text(city, venue), f_c, W - 88),
               font=f_c, fill=dim + (210,), anchor="ls")
        return

    # ---------------- 横带（band 布局：文字都落在 y=404~636 的色带里）
    if layout == "band":
        _badge(d, t, 42, 44, cat)
        bfg = t["band_fg"]
        band_w = W - 108                        # 右侧留白，避免长名顶到带边
        f_a, lines, lh = _fit(d, artist, band_w, 150, (62, 54, 46, 40), max_lines=2, lead=1.10)
        y = 552 - (len(lines) - 1) * lh
        for ln in lines:
            d.text((44, y), ln, font=f_a, fill=bfg + (255,), anchor="ls")
            y += lh
        if sub:
            f_s = ImageFont.truetype(F_REG, 23, index=0)
            for i, ln in enumerate(_wrap(d, sub, f_s, band_w, 2)):
                d.text((44, 592 + i * 30), ln, font=f_s, fill=bfg + (200,), anchor="ls")

        f_d = ImageFont.truetype(F_NUM, 58, index=0)
        put((40, 730), mmdd, f_d, fg + (255,))
        if wd:
            d.text((40 + d.textlength(mmdd, font=f_d) + 14, 728), wd,
                   font=ImageFont.truetype(F_REG, 20, index=0), fill=dim + (230,),
                   anchor="ls")
        f_c = ImageFont.truetype(F_REG, 20, index=0)
        d.text((42, 772), clip(_loc_text(city, venue), f_c, W - 84),
               font=f_c, fill=dim + (220,), anchor="ls")
        return

    # ---------------- 底部堆叠（bottom 布局）
    _badge(d, t, 40, 40, cat)
    d.text((W - 44, 46), "LIVE", font=ImageFont.truetype(F_NUM, 15, index=0),
           fill=fg + (150,), anchor="ra")

    max_w = W - 80
    bottom_anchor = 596
    f_a, lines, lh = _fit(d, artist, max_w, bottom_anchor - 150, (66, 58, 50, 44, 38),
                          max_lines=3, lead=1.16)

    sub_lines, f_s = [], None
    if sub:
        f_s = ImageFont.truetype(F_REG, 25, index=0)
        sub_lines = _wrap(d, sub, f_s, max_w, 2)

    sub_last_y = bottom_anchor + 52
    sub_top_y = sub_last_y - (len(sub_lines) - 1) * 32 if sub_lines else sub_last_y
    a_last_y = (sub_top_y - 34) if sub_lines else (bottom_anchor + 4)
    if a_last_y - (len(lines) - 1) * lh < 150:
        a_last_y = 150 + (len(lines) - 1) * lh

    for i, ln in enumerate(lines):
        y = a_last_y - (len(lines) - 1 - i) * lh
        put((40, y), ln, f_a, fg + (255,))

    if sub_lines:
        for i, ln in enumerate(sub_lines):
            y = sub_top_y + i * 32
            put((40, y), ln, f_s, dim + (235,) if t["dark"] else fg + (200,))

    # 分隔线
    rule_y = 664
    d.line([(40, rule_y), (W - 40, rule_y)], fill=fg + (70,), width=1)
    d.line([(40, rule_y), (104, rule_y)], fill=acc + (255,), width=3)

    f_d = ImageFont.truetype(F_NUM, 58, index=0)
    put((38, 730), mmdd, f_d, fg + (255,))
    if wd:
        d.text((40 + d.textlength(mmdd, font=f_d) + 14, 728), wd,
               font=ImageFont.truetype(F_REG, 20, index=0), fill=dim + (200,), anchor="ls")

    f_c = ImageFont.truetype(F_REG, 21, index=0)
    d.text((40, 772), clip(_loc_text(city, venue), f_c, max_w),
           font=f_c, fill=dim + (215,), anchor="ls")


# ---------------------------------------------------------------- 对外入口
def style_for(seed: int) -> str:
    """按种子挑一个流派（单张生成时的兜底；批量生成走调用方的轮换）。"""
    return STYLE_ORDER[seed % len(STYLE_ORDER)]


def render(row: dict, plate_path: str, out_path: str, seed: int | None = None,
           style: str | None = None) -> bool:
    """渲染一张海报并保存为 JPEG。row 需含 _artist / _sub（已清洗的文案）。"""
    if seed is None:
        seed = int(hashlib.md5(f"{row.get('id')}|{row.get('title')}".encode("utf-8")).hexdigest()[:8], 16)
    style = style or row.get("_style") or style_for(seed)
    accent = row.get("_accent") or (255, 72, 96)

    row = dict(row)
    row["_mmdd"], row["_wd"] = _date_parts(row)   # 背景层要用到月份做装饰

    t = _theme(style, seed, accent)
    img = _BG[style](t, plate_path, row, seed)
    _draw_info(img, row, t)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path, "JPEG", quality=85, optimize=True, progressive=True)
    return True
