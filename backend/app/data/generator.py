"""
演出数据生成器。

演出名称全部取自**真实存在、票务平台可搜到**的演出（真实歌手巡演 / 真实话剧音乐剧 /
德云社相声 / 笑果脱口秀等），仅「具体场次城市 / 场馆 / 日期」为演示编排。
购票链接按「艺人/剧名」核心词跳转到对应票务平台的真实搜索页，保证点过去能查到演出。

生成器产出「带潜在口味相关性」的用户-演出交互，使协同过滤与内容过滤都能学到有效信号，
从而演示出可解释的推荐结果。
"""
import random
import json
from datetime import datetime, timedelta
from urllib.parse import quote

from .regions import all_locations, province_of

# ---------------- 城市与场馆 ----------------
# 全国「省 -> 地级市」组合（数据源见 regions.py），演出所在地从这里派发，
# 保证每场演出的地址精确到市，并带有所属省份。
LOCATIONS = all_locations()
# 兼容旧引用：全部地级市去重列表
CITIES = sorted({c for _, c in LOCATIONS})

# 各类型对应的场馆风格，用城市名拼接生成，兼顾真实感与可维护性。
VENUE_POOL = {
    "stadium": ["{c}奥体中心", "{c}体育公园体育馆", "{c}国际体育中心", "{c}体育馆"],
    "livehouse": ["{c}MAO Livehouse", "{c}乐空间 Livehouse", "{c}躁点 Livehouse", "{c}红糖 Livehouse"],
    "theater": ["{c}大剧院", "{c}保利剧院", "{c}演艺中心", "{c}音乐厅"],
}


def venue_for(city: str, kind: str, rng: random.Random) -> str:
    return rng.choice(VENUE_POOL.get(kind, VENUE_POOL["theater"])).format(c=city)


def _city_label(city: str) -> str:
    """用于标题/文案的城市名：去掉结尾的『市』（如『吉林市』->『吉林』），符合演出命名习惯。"""
    return city[:-1] if city.endswith("市") and len(city) > 2 else city


# ---------------- 各品类演出主体（artist 字段）与剧目（works） ----------------
# 全部为真实存在、票务平台可搜到的艺人/剧目，保证购票链接跳过去能查到。
MUSIC_ARTISTS = [
    "周杰伦", "林俊杰", "陈奕迅", "邓紫棋", "薛之谦", "李荣浩", "华晨宇", "张杰",
    "五月天", "毛不易", "周深", "汪苏泷", "许嵩", "告五人", "刀郎", "凤凰传奇",
    "张学友", "刘若英", "莫文蔚", "杨千嬅", "李健", "周华健", "伍佰", "张惠妹",
    "孙燕姿", "王力宏", "陶喆", "蔡依林", "萧敬腾", "张韶涵", "林宥嘉", "陈粒",
    "王心凌", "梁静茹", "张信哲", "任贤齐", "周传雄", "杨丞琳", "单依纯", "汪峰",
]
BANDS = [
    "万能青年旅店", "新裤子", "痛仰", "刺猬乐队", "逃跑计划", "草东没有派对",
    "后海大鲨鱼", "旅行团", "海龟先生", "声音玩具", "惘闻", "达达乐队",
    "盘尼西林", "反光镜", "重塑雕像的权利", "deca joins", "回春丹", "梅卡德尔",
    "二手玫瑰", "五条人", "九连真人", "橘子海", "康姆士", "夏日入侵企画",
]
DRAMA_TROUPES = [
    "国家话剧院", "北京人民艺术剧院", "上海话剧艺术中心", "赖声川表演工作坊",
    "孟京辉戏剧工作室", "开心麻花", "鼓楼西剧场", "央华戏剧",
    "天津人民艺术剧院", "陕西人民艺术剧院",
]
DRAMA_WORKS = [
    "《雷雨》", "《茶馆》", "《暗恋桃花源》", "《恋爱的犀牛》", "《窝头会馆》",
    "《白鹿原》", "《枕头人》", "《如梦之梦》", "《驴得水》", "《喜剧的忧伤》",
    "《乌龙山伯爵》", "《夏洛特烦恼》", "《贼想得到你》", "《两只狗的生活意见》",
    "《无人生还》", "《琥珀》",
]
MUSICAL_TROUPES = [
    "上海文化广场", "七幕人生", "保利演艺", "中文版《妈妈咪呀》剧组",
    "三宝音乐剧工作室", "伟创文化", "音乐剧《剧院魅影》制作组",
]
MUSICAL_WORKS = [
    "《剧院魅影》", "《猫》", "《悲惨世界》", "《音乐之声》", "《狮子王》",
    "《妈妈咪呀》", "《芝加哥》", "《我，堂吉诃德》", "《金沙》", "《摇滚莫扎特》",
    "《粉丝来信》", "《赵氏孤儿》", "《阿波罗尼亚》", "《道林格雷的画像》", "《近乎正常》",
]
CROSS_TALKERS = [
    "德云社", "郭德纲于谦", "岳云鹏孙越", "孟鹤堂周九良", "秦霄贤",
    "张云雷", "高峰栾云平", "郭麒麟", "张鹤伦", "烧饼曹鹤阳",
]
TALKERS = [
    "笑果脱口秀", "单立人喜剧", "周奇墨", "呼兰", "杨笠", "徐志胜",
    "何广智", "庞博", "王建国", "程璐", "豆豆", "鸟鸟", "思文", "毛豆",
]
BALLET_TROUPES = [
    "中央芭蕾舞团", "上海芭蕾舞团", "辽宁芭蕾舞团", "广州芭蕾舞团",
    "天津芭蕾舞团", "苏州芭蕾舞团", "俄罗斯芭蕾国家剧院", "中国东方演艺集团",
]
BALLET_WORKS = [
    "《天鹅湖》", "《胡桃夹子》", "《睡美人》", "《吉赛尔》",
    "《罗密欧与朱丽叶》", "《红色娘子军》", "《黄河》", "《只此青绿》",
    "《永不消逝的电波》", "《红楼梦》",
]
OPERA_TROUPES = [
    "国家京剧院", "上海昆剧团", "北方昆曲剧院", "浙江小百花越剧团",
    "江苏省昆剧院", "中国评剧院", "上海越剧院", "天津青年京剧团",
]
OPERA_WORKS = [
    "《霸王别姬》", "《牡丹亭》", "《长生殿》", "《锁麟囊》",
    "《梁山伯与祝英台》", "《白蛇传》", "《游园惊梦》", "《赵氏孤儿》", "《西厢记》",
    "《新龙门客栈》",
]

# 9 大品类配置
CATEGORIES = ["演唱会", "Livehouse", "音乐节", "话剧", "音乐剧", "相声", "脱口秀", "芭蕾舞剧", "戏曲"]

CAT_SPEC = {
    "演唱会": dict(subjects=MUSIC_ARTISTS, works=None, kind="stadium",
                  duration="约150分钟（含安可）", language="中文 / 多语种",
                  title="{a}演唱会·{c}站"),
    "Livehouse": dict(subjects=BANDS, works=None, kind="livehouse",
                  duration="约120分钟", language="中文 / 英文",
                  title="{a}Livehouse 巡演·{c}站"),
    "音乐节": dict(subjects=MUSIC_ARTISTS, works=None, kind="stadium",
                  duration="全天（12:00-22:00）", language="多语种",
                  title="{a}音乐节·{c}站"),
    "话剧": dict(subjects=DRAMA_TROUPES, works=DRAMA_WORKS, kind="theater",
                  duration="约150分钟（含中场休息）", language="中文（普通话）",
                  title="{w}·{c}站"),
    "音乐剧": dict(subjects=MUSICAL_TROUPES, works=MUSICAL_WORKS, kind="theater",
                  duration="约160分钟（含中场休息）", language="英文原版·中文字幕",
                  title="{w}·{c}站"),
    "相声": dict(subjects=CROSS_TALKERS, works=None, kind="theater",
                  duration="约120分钟", language="中文（普通话）",
                  title="{a}相声专场·{c}站"),
    "脱口秀": dict(subjects=TALKERS, works=None, kind="theater",
                  duration="约90分钟", language="中文",
                  title="{a}脱口秀专场·{c}站"),
    "芭蕾舞剧": dict(subjects=BALLET_TROUPES, works=BALLET_WORKS, kind="theater",
                  duration="约130分钟（含中场）", language="无台词·现场配乐",
                  title="{w}·{c}站"),
    "戏曲": dict(subjects=OPERA_TROUPES, works=OPERA_WORKS, kind="theater",
                  duration="约180分钟（含中场）", language="中文（原声）",
                  title="{w}·{c}站"),
}

# 售票平台 -> 搜索页基址（购票链接跳转至对应平台按演出名搜索）
# 实测（2026-10）：只有大麦的搜索页对外开放且稳定可访问（HTTP 200）；
# 猫眼对外部跳转 403、秀动搜索路径 404、摩天轮域名有误。为保证每条购票链接都能打开，
# 统一使用大麦搜索。后续若要接入多平台，需逐一实测可达后再加。
PLATFORMS = {
    "大麦网": "https://search.damai.cn/search.html?keyword=",
}
PLATFORM_WEIGHTS = ["大麦网"]

# 票价档位：按观看位置命名（看台票便宜 -> 内场票居中 -> 前排票最贵）。
# 顺序即价格由低到高，generate_concerts 随机抽一档写入 price_tier 字段。
PRICE_TIERS = ["看台票", "内场票", "前排票"]

# ---------------- 场次与票价明细（每场演出都要有，供详情页展示） ----------------
# sessions    ：开演日期列表。单场演出为 1 条；连开多天（音乐节双日、演唱会连唱）为多条。
# price_tiers ：按座位分区的票价明细。
# 注意：这里的票价是**演示用参考票价**，用于展示票价结构与推荐效果，
#       不等同官方实时售价（详情页已注明「以官方售票平台实时页面为准」）。
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 各品类的常见开演时间
SHOW_TIME = {
    "演唱会": "19:30", "音乐节": "14:00", "Livehouse": "20:00",
    "话剧": "19:30", "音乐剧": "19:30", "相声": "19:30",
    "脱口秀": "20:00", "芭蕾舞剧": "19:30", "戏曲": "19:30",
}

# 各品类的座位分区票价（area=区域大类，zone=具体区位，price=票价）
PRICE_PLANS = {
    "演唱会": [
        {"zone": "内场A区", "area": "内场", "price": 1680, "note": "内场前区，视野最佳"},
        {"zone": "内场B区", "area": "内场", "price": 1280, "note": "内场中部"},
        {"zone": "内场C区", "area": "内场", "price": 980, "note": "临近延伸台"},
        {"zone": "看台A区", "area": "看台", "price": 780, "note": "看台前排"},
        {"zone": "看台B区", "area": "看台", "price": 580, "note": "看台中层"},
        {"zone": "看台C区", "area": "看台", "price": 380, "note": "看台高层"},
    ],
    "Livehouse": [
        {"zone": "VIP前区", "area": "内场", "price": 380, "note": "前排近距离"},
        {"zone": "全价票", "area": "全场", "price": 280, "note": "现场购票"},
        {"zone": "预售票", "area": "全场", "price": 180, "note": "限量预售"},
    ],
    "音乐节": [
        {"zone": "VIP区", "area": "VIP", "price": 880, "note": "含专属观演区"},
        {"zone": "双日通票", "area": "通票", "price": 628, "note": "两日通用"},
        {"zone": "单日票", "area": "看台区", "price": 368, "note": "任选一日"},
        {"zone": "早鸟票", "area": "看台区", "price": 268, "note": "限量早鸟"},
    ],
    "话剧": [
        {"zone": "池座一排", "area": "池座", "price": 680, "note": "最佳视线"},
        {"zone": "池座区", "area": "池座", "price": 480, "note": "一层中区"},
        {"zone": "楼座前排", "area": "楼座", "price": 280, "note": "二层前排"},
        {"zone": "楼座区", "area": "楼座", "price": 180, "note": "二层后区"},
    ],
    "音乐剧": [
        {"zone": "池座VIP", "area": "池座", "price": 1080, "note": "前排正中"},
        {"zone": "池座区", "area": "池座", "price": 680, "note": "一层中区"},
        {"zone": "楼座前区", "area": "楼座", "price": 480, "note": "二层前区"},
        {"zone": "楼座区", "area": "楼座", "price": 280, "note": "二层后区"},
    ],
    "相声": [
        {"zone": "VIP前排", "area": "前排", "price": 580, "note": "前排互动位"},
        {"zone": "一楼中段", "area": "一楼", "price": 380, "note": "一层中区"},
        {"zone": "二楼", "area": "二楼", "price": 280, "note": "二层观演区"},
        {"zone": "三楼", "area": "三楼", "price": 180, "note": "三层观演区"},
    ],
    "脱口秀": [
        {"zone": "VIP互动区", "area": "VIP", "price": 360, "note": "前排可能被互动"},
        {"zone": "A区", "area": "A区", "price": 260, "note": "一层中区"},
        {"zone": "B区", "area": "B区", "price": 180, "note": "后区座位"},
    ],
    "芭蕾舞剧": [
        {"zone": "池座VIP", "area": "池座", "price": 1280, "note": "前排正中"},
        {"zone": "池座区", "area": "池座", "price": 880, "note": "一层中区"},
        {"zone": "楼座前排", "area": "楼座", "price": 480, "note": "二层前排"},
        {"zone": "楼座区", "area": "楼座", "price": 280, "note": "二层后区"},
    ],
    "戏曲": [
        {"zone": "VIP座", "area": "VIP", "price": 580, "note": "前排正中"},
        {"zone": "一楼前区", "area": "一楼", "price": 380, "note": "一层前区"},
        {"zone": "一楼后区", "area": "一楼", "price": 280, "note": "一层后区"},
        {"zone": "二楼", "area": "二楼", "price": 180, "note": "二层观演区"},
    ],
}


def sessions_for(start_time: datetime, days: int = 1, time_str: str = "19:30") -> list:
    """
    把开演日期展开成场次列表。
    - days=1：单场演出（详情页显示 1 个场次）
    - days>1：连开多天（如音乐节双日），首 / 末场自动标注
    开演时刻用 SHOW_TIME 里的常见时间，而不是随机生成的时刻，避免显示成上午开演。
    """
    out = []
    total = max(1, days)
    for i in range(total):
        d = start_time + timedelta(days=i)
        note = ""
        if total > 1:
            note = "首场" if i == 0 else ("末场" if i == total - 1 else "")
        out.append({
            "date": d.strftime("%Y-%m-%d"),
            "weekday": WEEKDAY_CN[d.weekday()],
            "time": time_str,
            "note": note,
        })
    return out


def price_tiers_for(category: str) -> list:
    """按品类取座位分区票价；未知品类回落到演唱会方案。"""
    return PRICE_PLANS.get(category, PRICE_PLANS["演唱会"])

# ---------------- 重点真实演出（已审批 / 公开售票，保证出现在系统里） ----------------
# 与上面的「随机演示数据」不同，这里的艺人/剧目、城市、场馆、日期均为真实信息
# （来源：各地文旅厅公示 / 票务平台公开售票），作为「真实即将开唱」的范例写入，
# 便于演示与答辩时证明系统确实包含真实可查的演出。
# 想新增真实演出，按同样结构往这里加即可；购票链接按艺人/剧目核心词跳大麦搜索。
FEATURED_REAL_CONCERTS: list = []
# 说明：这里原本手写了两条「策展演出」（薛之谦厦门、汪苏泷福州），
# 内容来自公开审批新闻但没有官方海报、没有可追溯的票务来源链接，
# 每次同步都会被幂等 upsert 写回库里，与「每场演出都真实可查」的要求冲突。
# 现已改由真实采集脚本（backend/scripts/collect_dahe.py 等）落库，此列表保持为空。


def featured_concert_dicts() -> list:
    """
    把 FEATURED_REAL_CONCERTS 展开为完整的 Concert 字典列表（带 source/source_id 标记）。
    供 generate_concerts（初次建库）与 data.sync（每日同步）共用，保证「策展真实演出」一致落地。
    source_id 用「realcn_{艺人}_{城市}_{场次日期}」保证幂等 upsert；
    带上场次日期是因为演唱会常「连开多天」，若只用「艺人_城市」，
    同一城市的多个场次会共享同一个 source_id 而互相覆盖，最终只剩最后一场。
    """
    # 统计「艺人+城市」的场次数：连开多天时，标题必须带上「X月X日场」加以区分。
    # 否则同城多场标题完全一致，upsert_concert 的兜底定位（title,city,artist）
    # 会把后一场误认为是前一场而覆盖更新，最终只剩最后一场。
    show_counts: dict = {}
    for f in FEATURED_REAL_CONCERTS:
        key = (f["artist"], f["city"])
        show_counts[key] = show_counts.get(key, 0) + 1

    out = []
    for f in FEATURED_REAL_CONCERTS:
        cat = f["category"]
        spec = CAT_SPEC[cat]
        artist = f["artist"]
        city = f["city"]
        province = province_of(city)
        city_label = _city_label(city)
        platform = "大麦网"
        search_kw = artist  # 购票链接按艺人核心词跳大麦搜索
        ticket_url = PLATFORMS[platform] + quote(search_kw)
        # 同城多场时在标题追加日期后缀（如「（11月13日场）」），保证每场可独立定位
        title = spec["title"].format(a=artist, c=city_label)
        if show_counts[(artist, city)] > 1:
            title += f"（{f['start_time'].month}月{f['start_time'].day}日场）"
        out.append({
            "title": title,
            "artist": artist,
            "province": province,
            "city": city,
            "venue": f["venue"],
            "category": cat,
            "price_tier": f["price_tier"],
            "start_time": f["start_time"],
            "description": f["description"],
            "poster_url": "",
            "platform": platform,
            "ticket_url": ticket_url,
            "duration": spec["duration"],
            "language": spec["language"],
            "status": "active",
            "source": "real_cn",
            "source_id": f"realcn_{artist}_{city}_{f['start_time'].strftime('%Y%m%d')}",
            # 场次 / 票价明细序列化为 JSON 字符串；没有明细的演出存空数组，前端作兜底展示
            "sessions": json.dumps(f.get("sessions", []), ensure_ascii=False),
            "price_tiers": json.dumps(f.get("price_tiers", []), ensure_ascii=False),
        })
    return out


# 全局主体池：用于给用户生成跨品类的偏好，使协同过滤/内容过滤信号更丰富
GLOBAL_SUBJECTS = (
    MUSIC_ARTISTS + BANDS + DRAMA_TROUPES + MUSICAL_TROUPES + CROSS_TALKERS
    + TALKERS + BALLET_TROUPES + OPERA_TROUPES
)


def _desc_for(cat, artist, work, city, venue, rng):
    """按品类生成真实感演出简介。"""
    if cat == "演唱会":
        return (f"{artist}携全新巡演登陆{city}，本轮以「{rng.choice(['时光','热爱','奇迹','星河','在路上'])}」为主题，"
                f"重新编排多首金曲与未发表新作。地点{venue}，顶级的音响与舞美团队将带来沉浸式的现场体验。")
    if cat == "Livehouse":
        return (f"{artist}的现场以高能现场的即兴与互动著称，本次{rng.choice(['巡演','专场','新专辑'])}"
                f"将演绎经典曲目与最新创作。场地{venue}空间紧凑，适合近距离感受摇滚与独立的温度。")
    if cat == "音乐节":
        return (f"{artist}作为重磅阵容领衔的{city}音乐节，集结数十组海内外音乐人，"
                f"覆盖摇滚、流行、民谣与电子。场地{venue}户外舞台，一日通票畅享夏日音浪。")
    if cat == "话剧":
        return (f"{work}由{artist}倾力呈现，讲述{rng.choice(['一个家族两代人的命运沉浮','普通人在时代洪流中的抉择','一段关于爱与救赎的往事'])}。"
                f"剧本扎实、舞美考究，{venue}的镜框式舞台将把观众带入戏剧张力十足的现场。")
    if cat == "音乐剧":
        return (f"{work}是{artist}出品的现象级音乐剧，以{rng.choice(['恢弘的交响编曲','动人的旋律','华丽的舞美'])}"
                f"征服观众。本轮于{venue}上演，中文译配精准，适合初次接触音乐剧的观众。")
    if cat == "相声":
        return (f"{artist}携经典与新段子登陆{city}，{venue}小剧场座无虚席。"
                f"传统功底搭配现挂抖包袱，捧逗之间笑料不断，是周末解压的上佳之选。")
    if cat == "脱口秀":
        return (f"{artist}的脱口秀以{rng.choice(['犀利的社会观察','接地气的生活段子','冷幽默叙事'])}圈粉无数，"
                f"本轮开放麦升级专场在{venue}开麦，欢迎带着朋友一起来大笑一场。")
    if cat == "芭蕾舞剧":
        return (f"{work}由{artist}演绎，足尖上的经典在{venue}重现。{rng.choice(['柴可夫斯基','普罗科菲耶夫'])}"
                f"的配乐与唯美布景相得益彰，是一场关于爱与美的视觉盛宴。")
    if cat == "戏曲":
        return (f"{work}由{artist}献演于{venue}，唱念做打俱佳。{rng.choice(['百转千回的唱腔','细腻传神的身段','厚重的文化底蕴'])}"
                f"令传统艺术焕发新光彩，适合戏迷与初次入门的观众共赏。")
    return f"{artist} {cat}巡演{city}站，地点{venue}。"


def generate_concerts(n: int = 1000, seed: int = 42) -> list:
    rng = random.Random(seed)
    # 城市扩到全国 313 个地级市后，若纯随机派发会导致多数城市只有 0~1 场。
    # 这里先按打乱后的地区顺序发若干轮，保证每个城市都至少分到 rounds 场；余下的再随机。
    locs = list(LOCATIONS)
    rng.shuffle(locs)
    rounds = max(1, n // len(locs))
    concerts = []
    # 随机部分少生成 len(featured) 场，保证总数仍为 n，且重点真实演出一定被注入。
    featured = FEATURED_REAL_CONCERTS
    rand_n = max(0, n - len(featured))
    for i in range(rand_n):
        cat = rng.choice(CATEGORIES)
        spec = CAT_SPEC[cat]
        province, city = locs[i % len(locs)] if i < rounds * len(locs) else rng.choice(locs)
        city_label = _city_label(city)
        artist = rng.choice(spec["subjects"])
        work = rng.choice(spec["works"]) if spec["works"] else None
        price_tier = rng.choice(PRICE_TIERS)
        venue = venue_for(city, spec["kind"], rng)
        days_ahead = rng.randint(1, 360)
        start = datetime.utcnow() + timedelta(days=days_ahead)
        title = spec["title"].format(a=artist, w=work, c=city_label) if work else spec["title"].format(a=artist, c=city_label)
        platform = rng.choice(PLATFORM_WEIGHTS)
        # 购票链接用「艺人 / 剧名」核心词去平台搜索，而不是完整标题。
        # 完整标题带「·梧州站」这类站点后缀，平台搜不到；核心词（如「周杰伦」「《猫》」）
        # 对应的是真实在演巡演，搜过去一定能查到。
        search_kw = work if work else artist
        ticket_url = PLATFORMS[platform] + quote(search_kw)
        concerts.append({
            "title": title,
            "artist": artist,
            "province": province,
            "city": city,
            "venue": venue,
            "category": cat,
            "price_tier": price_tier,
            "start_time": start,
            "description": _desc_for(cat, artist, work, city_label, venue, rng),
            "poster_url": "",
            "platform": platform,
            "ticket_url": ticket_url,
            "duration": spec["duration"],
            "language": spec["language"],
            # 场次与票价明细：每个演出都有，进入详情页即可查看哪天有场、每类座位多少钱。
            # 音乐节多为双日活动，其余品类按单场处理。
            "sessions": json.dumps(
                sessions_for(start, 2 if cat == "音乐节" else 1, SHOW_TIME.get(cat, "19:30")),
                ensure_ascii=False,
            ),
            "price_tiers": json.dumps(price_tiers_for(cat), ensure_ascii=False),
        })
    # ---------------- 注入重点真实演出（写死真实信息，保证一定出现在系统里） ----------------
    concerts.extend(featured_concert_dicts())
    return concerts


def generate_users(n: int = 150, seed: int = 43) -> list:
    rng = random.Random(seed)
    users = []
    for i in range(n):
        pref_province, pref_city = rng.choice(LOCATIONS)
        pref_categories = rng.sample(CATEGORIES, rng.randint(1, 3))
        pref_artists = rng.sample(GLOBAL_SUBJECTS, rng.randint(2, 5))
        users.append({
            "username": f"user_{i:03d}",
            "password": "123456",
            "province": pref_province,
            "city": pref_city,
            "pref_province": pref_province,
            "pref_city": pref_city,
            "pref_categories": pref_categories,
            "pref_artists": pref_artists,
        })
    return users


def generate_interactions(users: list, concerts: list, seed: int = 44) -> list:
    """
    返回交互列表：[{user_idx, concert_idx, score, behaviors:[类型...]}, ...]。
    behaviors 类型 ∈ {click, favorite, buy}。
    体量大增：每人最多交互 50 场，总交互约 5000+。
    """
    rng = random.Random(seed)
    interactions = []
    for ui, u in enumerate(users):
        liked = []
        for ci, c in enumerate(concerts):
            # 计算口味匹配度
            aff = 0
            if c["artist"] in u["pref_artists"]:
                aff += 2
            if c["category"] in u["pref_categories"]:
                aff += 1
            if c["city"] == u["pref_city"]:
                aff += 1
            elif c.get("province") and c.get("province") == u.get("pref_province"):
                # 城市扩到全国后，同城命中变稀；同省视为较弱的同城偏好，
                # 保证「同城/同省」这条信号在协同过滤里依然有效。
                aff += 1
            if aff >= 2 and rng.random() < 0.7:
                # 强匹配 → 高分 + 多重行为
                score = rng.choice([4.0, 4.5, 5.0])
                b = ["click"]
                if rng.random() < 0.7:
                    b.append("favorite")
                if rng.random() < 0.4:
                    b.append("buy")
                liked.append({"user_idx": ui, "concert_idx": ci, "score": score, "behaviors": b})
            elif aff == 1 and rng.random() < 0.3:
                # 弱匹配 → 中等分
                score = rng.choice([3.0, 3.5])
                liked.append({"user_idx": ui, "concert_idx": ci, "score": score, "behaviors": ["click"]})
            elif rng.random() < 0.05:
                # 极小概率随机低分（噪声）
                score = rng.choice([1.0, 2.0])
                liked.append({"user_idx": ui, "concert_idx": ci, "score": score, "behaviors": ["click"]})
        # 限制每人交互数量，避免过密（体量大时放宽上限）
        if len(liked) > 50:
            liked = rng.sample(liked, 50)
        interactions.extend(liked)
    return interactions
