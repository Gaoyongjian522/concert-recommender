# -*- coding: utf-8 -*-
"""演出系列（巡演）归一化工具。

同一轮巡演在不同城市落地时，标题往往只差一个城市后缀，甚至连人名前后的冠名、
年份、「新年 / 新春」这类装饰词，各家票务站写法都不一样：

    爱·永恒—理查德·克莱德曼2027新年钢琴音乐会成都站
    《爱·永恒》理查德·克莱德曼钢琴音乐会济南站
    理查德·克莱德曼钢琴音乐会武汉站

这三条本质是同一轮巡演的三个城市场次。若按原始标题去重，首页会把它们当成
三个不同演出并排展示，用户看到的是「同一个人、同一张脸」出现两三次。

因此这里只做两件事：
    norm_title()  把标题压成「去掉城市、年份、冠名、装饰词之后的核心」
    same_series() 判断两条归一结果是否属于同一轮巡演（相等 / 子串 / 高度相似）

注意：这里只服务「展示层」。数据库仍然是一场演出一条记录，这样详情页才能
列出该巡演的全部城市场次供用户选择，购票链接也各自独立。
"""
import re
from difflib import SequenceMatcher

# ---------------------------------------------------------------------------
# 城市词表：用于从标题里剥掉「-北京站」「·杭州」这类落地信息
# ---------------------------------------------------------------------------
_CITIES = (
    "北京 上海 广州 深圳 杭州 成都 武汉 西安 南京 重庆 天津 长沙 郑州 苏州 厦门 福州 "
    "合肥 济南 青岛 大连 沈阳 昆明 南宁 贵阳 太原 石家庄 哈尔滨 长春 南昌 兰州 银川 西宁 "
    "乌鲁木齐 呼和浩特 海口 三亚 无锡 宁波 温州 常州 佛山 东莞 珠海 中山 惠州 汕头 泉州 "
    "烟台 潍坊 临沂 徐州 扬州 绍兴 嘉兴 金华 台州 保定 唐山 洛阳 襄阳 宜昌 株洲 柳州 桂林 "
    "遵义 绵阳 南充 泸州 宜宾 大理 丽江 拉萨 包头 鄂尔多斯 大庆 齐齐哈尔 吉林 鞍山 抚顺 "
    "本溪 丹东 锦州 营口 阜新 辽阳 盘锦 铁岭 朝阳 葫芦岛 上饶 香港 澳门 台北"
).split()

CITY_RE = re.compile(
    r"[-—–·\s]*[\[\(（【]?(?:" + "|".join(_CITIES) + r")(?:站|市)?[\]\)）】]?"
)

# 装饰词：年份、节庆、巡演修饰。去掉它们不影响「是不是同一轮巡演」的判断，
# 但能消掉各家票务站写法不一致带来的差异。
_DECOR_RE = re.compile(
    r"(?:20\d{2}|19\d{2}|新年|新春|跨年|圣诞|情人节|暑期|暑期档|巡回|巡演|专场|返场|加场)"
)

# 日期前缀：「12月26日坂本龙一经典影视作品音乐会」这类标题会带着场次日期，
# 不剥掉的话同一节目换个日期就成了另一个系列。
_DATE_RE = re.compile(r"\d{1,2}月\d{1,2}[日号]?|\d{1,2}\.\d{1,2}")

# 冠名：《爱·永恒》「永恒之夜」【超级演唱会】这类前缀，通常 2~12 个字，
# 去掉后剩下的才是「谁在唱什么」。
_HEAD_BRAND_RE = re.compile(r"^\s*[《「【\[][^》」】\]]{1,14}[》」】\]]")

# 分隔符：整条标题常写成「冠名—主体」，取最长的分段作为主体
_SPLIT_RE = re.compile(r"(?:—{1,2}|–{1,2}|\|{1,2})")

# 需要清掉的标点（保留中文与字母数字）
_PUNCT_RE = re.compile(r"[\s\-—–·・,，.。、:：;；!！?？'\"“”‘’()（）\[\]【】《》「」<>/\\|+*#&@~^$%]")

# 归一后的最短有效长度。低于它的键（如「音乐会」「演唱会」）不具备区分度，
# 一旦参与合并，不同乐团的演出会被折叠成同一条。
_MIN_KEY_LEN = 4


def norm_title(title: str) -> str:
    """把演出标题压成「核心串」，只保留能区分节目本身的信息。

    处理顺序有讲究：
      1. 先切分隔符取最长段 —— 冠名一般在前且短，主体在后且长；
      2. 再剥开头的书名号冠名 —— 有些标题没有分隔符，直接「《爱·永恒》理查德…」；
      3. 之后才剥城市、年份、装饰词，避免先把「新年」去掉导致切分位置变化。
    """
    t = (title or "").strip()
    if not t:
        return ""

    # 1) 多段标题取最长的一段（「爱·永恒—理查德·克莱德曼2027新年钢琴音乐会成都站」）
    parts = [p.strip() for p in _SPLIT_RE.split(t) if p.strip()]
    if len(parts) > 1:
        t = max(parts, key=len)

    # 2) 书名号 / 方括号冠名
    t = _HEAD_BRAND_RE.sub("", t)

    # 3) 城市与「站/市」后缀
    t = CITY_RE.sub("", t)

    # 4) 年份、节庆、巡演修饰、场次日期
    t = _DATE_RE.sub("", _DECOR_RE.sub("", t))

    # 5) 标点与空白
    t = _PUNCT_RE.sub("", t)

    # 保底：剥得太狠会只剩「音乐会」三个字，不同乐团的演出因此撞成一类。
    # 这类标题宁可少剥一点（保留冠名、不切段），也要留住区分度。
    if len(t) < _MIN_KEY_LEN:
        raw = _SPLIT_RE.split((title or "").strip())
        raw = max(raw, key=len) if raw else ""
        t = _PUNCT_RE.sub("", _DATE_RE.sub("", _DECOR_RE.sub("", CITY_RE.sub("", raw))))
    return t


def series_key(title: str, artist: str = "") -> str:
    """返回同一轮巡演共享的键。

    保留 artist 参数是为了兼容旧调用方：只有当标题归一后为空（极端脏数据）
    时才退回艺人名，避免两条空标题被并成一类。

    归一后仍不足 _MIN_KEY_LEN 的（标题只剩「音乐会」），改用带城市的完整串，
    让各地不同的新年音乐会各自成组，不会被折叠成同一条。
    """
    key = norm_title(title)
    if len(key) < _MIN_KEY_LEN:
        fallback = _PUNCT_RE.sub("", f"{title}{artist}")
        return f"·{fallback}" if fallback else key
    return key


def same_series(a: str, b: str) -> bool:
    """判断两个 norm_title 结果是否属于同一轮巡演。

    三条规则，从严到宽：
      1. 完全相同；
      2. 一个是另一个的子串，且较短者至少 6 个字
         （「爱永恒理查德克莱德曼钢琴音乐会」⊃「理查德克莱德曼钢琴音乐会」）；
      3. 相似度 ≥ 0.82 且较短者至少 8 个字（错别字、多/少一两个修饰词）。

    较短长度门槛很关键：没有它，「出马」和「爆笑喜剧出马」会被并成一场，
    而它们往往是同城同日的两场不同话剧。
    """
    if not a or not b:
        return a == b
    if a == b:
        return True
    # 过短的键（「音乐会」）只能靠完全相等判定，任何模糊匹配都会误伤
    if len(a) < _MIN_KEY_LEN or len(b) < _MIN_KEY_LEN:
        return False
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 6 and short in long:
        return True
    if len(short) >= 8 and SequenceMatcher(None, short, long).ratio() >= 0.82:
        return True
    return False


def group_by_series(rows, title_of, artist_of=lambda r: "", hard_dup_of=None):
    """把演出按「同一轮巡演」分组，保持输入顺序。

    返回 [(代表键, [行, 行, ...]), ...]。用线性比较而不是字典精确匹配，
    因为同一轮巡演的标题常常不是完全相等，而是子串/近似关系。

    hard_dup_of 是可选的「铁证重复」提取器（返回来源网址字符串）。同一详情页
    被两个抓取批次各入库一次时，标题写法可能不同、艺人字段可能被写歪，
    same_series 认不出来；但只要来源网址相同就能确定是同一场，直接并组。
    这是展示层的兜底：即使去重脚本尚未运行，首页也不会重复出卡。

    O(n·组数)，在演出一两千条的量级上完全够用；比起为了省这点开销引入
    指纹索引，可读性和可解释性（答辩时能讲清楚）更重要。
    """
    groups: list[tuple[str, list]] = []
    for row in rows:
        key = series_key(title_of(row), artist_of(row))
        hard = (hard_dup_of(row) or "").strip() if hard_dup_of else ""
        for i, (gkey, members) in enumerate(groups):
            # 铁证优先：来源网址相同即同一详情页的重复入库，直接并入，不看标题。
            # 检查组内全部成员，防止同源的两条分别经标题判定进了不同组。
            if hard and any((hard_dup_of(m) or "").strip() == hard for m in members):
                members.append(row)
                break
            if same_series(key, gkey):
                members.append(row)
                break
        else:
            groups.append((key, [row]))
    return groups


def build_groups(rows, id_of, title_of, artist_of=lambda r: "", hard_dup_of=None):
    """按同一轮巡演分组，同时返回 id → 组内全部成员 的索引。

    列表、推荐、详情三个接口都需要回答「这条属于哪个系列、系列里有几场」，
    统一走这里，避免各写一套判定导致口径不一致（比如首页折叠了、详情页没折叠）。

    hard_dup_of 见 group_by_series：可选的同源铁证兜底，不传则行为与原来完全一致。
    """
    groups = group_by_series(rows, title_of, artist_of, hard_dup_of)
    index: dict[int, list] = {}
    for _key, members in groups:
        for m in members:
            index[id_of(m)] = members
    return groups, index
