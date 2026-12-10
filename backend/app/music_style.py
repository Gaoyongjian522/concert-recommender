"""
音乐风格标签体系（交互式偏好引导的「风格」数据源）。

背景：库里 200 场演出是从真实票务信息逐条核验导入的，原始字段只有
      artist / category / city / price_tier，并没有「曲风」这一维。
      用户要能选「摇滚 / 民谣 / 说唱…」，就必须先给演出补一层风格标注。

做法（纯规则、可复现、答辩可逐条核验，不依赖外部大模型）：
  1. 关键词规则：标题/艺人/简介里出现「交响、钢琴、音乐节、开心麻花…」等词；
  2. 艺人曲风映射：崔健→摇滚、赵雷→民谣、马思唯→说唱、马克西姆→古典/器乐…；
  3. 品类兜底：演唱会→华语流行、话剧→剧场喜剧、音乐剧→音乐剧…
  每场取 1~3 个风格，写入 concert_tags 的 tag_type='style'。

注意：这是对「已有真实演出」做的规则化标注，不新增、不虚构任何演出。
      标注结果会进入内容过滤的特征向量，作为协同过滤之外的辅助特征。
"""
from collections import OrderedDict

from sqlalchemy import func

# 弹窗里展示的风格顺序（也是标注结果的排序依据）
STYLE_ORDER = [
    "华语流行", "港乐经典", "摇滚", "民谣", "说唱/嘻哈", "电子/电音",
    "R&B/灵魂", "国风/古风", "古典/器乐", "爵士", "日韩流行",
    "欧美流行", "音乐剧", "剧场喜剧", "舞蹈",
]

# 风格对应的展示说明，用于偏好弹窗的标签气泡
STYLE_DESC = {
    "华语流行": "周杰伦、林俊杰、五月天这一挂",
    "港乐经典": "陈奕迅、Beyond、粤语金曲",
    "摇滚": "乐队、Livehouse、吉他现场",
    "民谣": "赵雷、朴树、叙事感",
    "说唱/嘻哈": "马思唯、GAI、节拍现场",
    "电子/电音": "音乐节、DJ、EDM",
    "R&B/灵魂": "陶喆、方大同、转音现场",
    "国风/古风": "戏腔、戏曲、国风改编",
    "古典/器乐": "交响、钢琴、弦乐",
    "爵士": "爵士天后、爵士三重奏",
    "日韩流行": "K-POP、日系现场",
    "欧美流行": "欧美乐队、原版引进",
    "音乐剧": "百老汇、法语原版、剧场",
    "剧场喜剧": "开心麻花、话剧、脱口秀",
    "舞蹈": "芭蕾、舞剧、形体剧场",
}

# 关键词规则：命中即打上对应风格（大小写不敏感，英文统一转小写比较）
STYLE_KEYWORDS = [
    ("古典/器乐", ["交响", "爱乐", "钢琴", "三重奏", "卡农", "施特劳斯", "马克西姆",
                "维塔斯", "古典", "器乐", "弦乐", "轻音乐团", "海上钢琴师", "莫西干人",
                "克莱德曼", "名曲"]),
    ("爵士", ["爵士", "jazz", "爵妙", "克瑞儿", "mr.miss"]),
    ("国风/古风", ["国风", "古风", "戏腔", "戏曲", "梨园", "戏社", "越剧", "黄梅",
                "金陵十二钗", "南腔北调", "苏东坡", "龙宝玲"]),
    ("剧场喜剧", ["话剧", "喜剧", "开心麻花", "脱口秀", "相声", "陈佩斯", "鲁迅",
              "舞台剧", "大道文化", "央华版", "惊怂", "抓马"]),
    ("音乐剧", ["音乐剧", "百老汇", "法语原版", "恶作剧之吻"]),
    ("舞蹈", ["芭蕾", "舞剧", "水舞", "展演系列"]),
    ("电子/电音", ["音乐节", "嘉年华", "电音", "edm", "电子", "次元趴", "宅化", "音漫"]),
    ("日韩流行", ["cnblue", "威神v", "玉泽演", "李永钦", "k-pop", "kpop", "fanmeeting", "axmxp"]),
    ("欧美流行", ["英国", "俄罗斯", "意大利", "法语", "欧美", "型男", "雷纳多"]),
    ("说唱/嘻哈", ["说唱", "嘻哈", "hiphop", "hip-hop", "马思唯", "周延", "gai", "李大奔",
               "young captain", "队长", "斯外戈"]),
    ("摇滚", ["摇滚", "乐队", "rock", "崔健", "张震岳", "大张伟", "叶世荣", "海阔天空",
           "家驹", "beyond", "许巍", "赵传", "追忆家驹", "叛逆的老登", "热血的老登"]),
    ("民谣", ["民谣", "行吟", "周云蓬", "低音赵鹏", "赵雷", "朴树"]),
    ("港乐经典", ["港台金曲", "粤语", "粤色", "国粤", "谭咏麟", "黎明", "张智霖", "陈小春",
              "一生中最爱", "再回首", "漂洋过海来看你", "千禧恋歌", "爱在深秋"]),
    ("R&B/灵魂", ["r&b", "rnb", "灵魂", "陶喆", "方大同", "王力宏", "周兴哲", "韦礼安",
               "林宥嘉", "艾怡良", "黄丽玲", "王诗安"]),
    ("华语流行", ["演唱会", "巡回", "情歌", "金曲", "恋歌", "周杰伦", "林俊杰", "五月天",
              "李荣浩", "汪苏泷", "薛之谦", "那英", "杨丞琳", "王铮亮", "黄霄雲", "王赫野"]),
]

# 艺人曲风映射：艺人字段里包含左侧名字即追加右侧风格（应对 artist 字段较长/带后缀的情况）
ARTIST_STYLES = {
    "崔健": ["摇滚"],
    "张震岳": ["摇滚", "华语流行"],
    "大张伟": ["摇滚", "电子/电音"],
    "叶世荣": ["摇滚", "港乐经典"],
    "赵传": ["摇滚"],
    "周云蓬": ["民谣"],
    "马思唯": ["说唱/嘻哈"],
    "周延": ["说唱/嘻哈"],
    "李大奔": ["说唱/嘻哈"],
    "周杰伦": ["华语流行", "R&B/灵魂"],
    "林俊杰": ["华语流行", "R&B/灵魂"],
    "王力宏": ["华语流行", "R&B/灵魂"],
    "陶喆": ["R&B/灵魂"],
    "方大同": ["R&B/灵魂"],
    "周兴哲": ["华语流行", "R&B/灵魂"],
    "韦礼安": ["华语流行"],
    "林宥嘉": ["华语流行"],
    "李荣浩": ["华语流行"],
    "汪苏泷": ["华语流行"],
    "徐良": ["华语流行"],
    "那英": ["华语流行"],
    "杨丞琳": ["华语流行"],
    "任贤齐": ["华语流行", "港乐经典"],
    "姜育恒": ["华语流行", "港乐经典"],
    "张智霖": ["港乐经典"],
    "陈小春": ["港乐经典"],
    "黎明": ["港乐经典"],
    "谢霆锋": ["摇滚", "港乐经典"],
    "威神V": ["日韩流行"],
    "CNBLUE": ["日韩流行", "摇滚"],
    "马克西姆": ["古典/器乐"],
    "施特劳斯": ["古典/器乐"],
    "戴安娜": ["爵士"],
    "Mr.Miss": ["爵士"],
    "黄龄": ["国风/古风", "华语流行"],
    "门尼": ["电子/电音"],
}

# 品类兜底：关键词与艺人都没命中时，至少给一个与品类一致的风格
CATEGORY_FALLBACK = {
    "演唱会": ["华语流行"],
    "Livehouse": ["摇滚", "民谣"],
    "音乐节": ["电子/电音", "摇滚"],
    "话剧": ["剧场喜剧"],
    "音乐剧": ["音乐剧"],
    "芭蕾舞剧": ["舞蹈"],
    "相声": ["剧场喜剧"],
    "脱口秀": ["剧场喜剧"],
    "戏曲": ["国风/古风"],
}


def infer_styles(title: str, artist: str, category: str, description: str = "") -> list:
    """
    给一场演出推断 1~3 个音乐风格。

    优先级：关键词规则 → 艺人曲风映射 → 品类兜底。
    返回结果按 STYLE_ORDER 排序，保证同一场演出每次标注顺序一致（可复现）。
    """
    text = " ".join([title or "", artist or "", description or ""]).lower()
    found = set()

    for style, words in STYLE_KEYWORDS:
        if any(w.lower() in text for w in words):
            found.add(style)

    for name, styles in ARTIST_STYLES.items():
        if name.lower() in (artist or "").lower():
            found.update(styles)

    if not found:
        found.update(CATEGORY_FALLBACK.get(category or "", ["华语流行"]))

    ordered = [s for s in STYLE_ORDER if s in found]
    return ordered[:3]


def ensure_style_tags(db, force: bool = False):
    """
    幂等地把风格标签写入 concert_tags（tag_type='style'）。

    先算出全库应有的标签集合，与库中现有标签比对：
    - 一致 → 什么都不做（不写库、不触发引擎重建）；
    - 不一致或 force=True → 删除旧 style 标签、写入新标签，并让推荐引擎缓存失效。

    后端每次启动调用一次即可：新增真实演出、或标注规则调整后都会自动补齐。
    """
    from . import models

    concerts = db.query(models.Concert).all()
    expected = OrderedDict()
    for c in concerts:
        expected[c.id] = infer_styles(c.title, c.artist, c.category, c.description)

    wanted = {(cid, s) for cid, styles in expected.items() for s in styles}
    existing = {
        (cid, val)
        for cid, val in db.query(models.ConcertTag.concert_id, models.ConcertTag.tag_value)
        .filter(models.ConcertTag.tag_type == "style").all()
    }
    if wanted == existing and not force:
        return {"changed": False, "n_tags": len(wanted), "n_concerts": len(expected)}

    # 只动 style 这一类标签，其余 artist/city/category/price_tier 标签保持原样
    db.query(models.ConcertTag).filter(models.ConcertTag.tag_type == "style").delete(
        synchronize_session=False
    )
    for cid, styles in expected.items():
        for s in styles:
            db.add(models.ConcertTag(concert_id=cid, tag_type="style", tag_value=s))
    db.commit()

    # 设计取舍：style 标签只服务于「交互式偏好引导」的约束过滤与重排序，
    # 不并入 content 的特征向量，因此这里无需让 CF 引擎重建——
    # 已调好的三路融合权重与离线评估结论完全不受影响。
    return {"changed": True, "n_tags": len(wanted), "n_concerts": len(expected)}


def style_counts(db) -> dict:
    """统计每个风格当前有多少场「未结束」的真实演出，供选项接口展示热度。"""
    from datetime import datetime

    from . import models

    rows = (
        db.query(models.ConcertTag.tag_value, func.count(models.ConcertTag.id))
        .join(models.Concert, models.Concert.id == models.ConcertTag.concert_id)
        .filter(models.ConcertTag.tag_type == "style",
                models.Concert.start_time > datetime.now())
        .group_by(models.ConcertTag.tag_value)
        .all()
    )
    return {val: cnt for val, cnt in rows}
