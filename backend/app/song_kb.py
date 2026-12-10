"""
歌名知识表：把「输入一首歌」翻译成「曲风 + 相近歌手 + 库里同类演出」。

为什么用本地知识表而不是联网大模型：
  1. 答辩演示要能断网跑、结果每次一致，可逐条核验；
  2. 歌名→歌手→曲风属于公开常识，用一张静态表足够，不必引入不可复现的外部调用；
  3. 查不到时再退回系统已有的 TF-IDF 语义检索（/api/search 同源索引）。

表里只收录真实存在、歌手对应确定的歌曲；不编造歌曲，也不编造演出。
命中的风格会去 concert_tags 的 style 标签里反查「当前真实在售的同类演出」，
所以最终推荐一定落在本系统 200 场真实演出上。
"""
import difflib
import re
from datetime import datetime

# 每条：(歌名, 歌手, [风格])。风格取值必须与 music_style.STYLE_ORDER 一致
SONG_KB = [
    # ---- 华语流行 / R&B ----
    ("晴天", "周杰伦", ["华语流行", "R&B/灵魂"]),
    ("七里香", "周杰伦", ["华语流行", "R&B/灵魂"]),
    ("夜曲", "周杰伦", ["华语流行", "R&B/灵魂"]),
    ("稻香", "周杰伦", ["华语流行"]),
    ("简单爱", "周杰伦", ["华语流行", "R&B/灵魂"]),
    ("以父之名", "周杰伦", ["华语流行"]),
    ("东风破", "周杰伦", ["华语流行", "国风/古风"]),
    ("青花瓷", "周杰伦", ["华语流行", "国风/古风"]),
    ("烟花易冷", "周杰伦", ["华语流行", "国风/古风"]),
    ("兰亭序", "周杰伦", ["华语流行", "国风/古风"]),
    ("江南", "林俊杰", ["华语流行"]),
    ("修炼爱情", "林俊杰", ["华语流行"]),
    ("不为谁而作的歌", "林俊杰", ["华语流行"]),
    ("可惜没如果", "林俊杰", ["华语流行"]),
    ("爱很简单", "陶喆", ["R&B/灵魂", "华语流行"]),
    ("小镇姑娘", "陶喆", ["R&B/灵魂", "华语流行"]),
    ("普通朋友", "陶喆", ["R&B/灵魂"]),
    ("今天你要嫁给我", "陶喆 / 蔡依林", ["R&B/灵魂", "华语流行"]),
    ("唯一", "王力宏", ["华语流行", "R&B/灵魂"]),
    ("大城小爱", "王力宏", ["华语流行", "R&B/灵魂"]),
    ("演员", "薛之谦", ["华语流行"]),
    ("认真的雪", "薛之谦", ["华语流行"]),
    ("丑八怪", "薛之谦", ["华语流行"]),
    ("年少有为", "李荣浩", ["华语流行"]),
    ("模特", "李荣浩", ["华语流行"]),
    ("李白", "李荣浩", ["华语流行"]),
    ("说谎", "林宥嘉", ["华语流行"]),
    ("残酷月光", "林宥嘉", ["华语流行"]),
    ("小幸运", "田馥甄", ["华语流行"]),
    ("你就不要想起我", "田馥甄", ["华语流行"]),
    ("后来", "刘若英", ["华语流行"]),
    ("至少还有你", "林忆莲", ["华语流行", "R&B/灵魂"]),
    ("小半", "陈粒", ["民谣", "华语流行"]),
    ("奇妙能力歌", "陈粒", ["民谣"]),
    ("起风了", "买辣椒也用券", ["华语流行"]),
    ("爱爱爱", "方大同", ["R&B/灵魂"]),
    ("三人游", "方大同", ["R&B/灵魂"]),
    ("春风吹", "方大同", ["R&B/灵魂"]),
    ("特别的人", "方大同", ["R&B/灵魂"]),

    # ---- 港乐经典 ----
    ("浮夸", "陈奕迅", ["港乐经典", "华语流行"]),
    ("十年", "陈奕迅", ["港乐经典", "华语流行"]),
    ("富士山下", "陈奕迅", ["港乐经典"]),
    ("孤勇者", "陈奕迅", ["华语流行"]),
    ("海阔天空", "Beyond", ["港乐经典", "摇滚"]),
    ("光辉岁月", "Beyond", ["港乐经典", "摇滚"]),
    ("真的爱你", "Beyond", ["港乐经典", "摇滚"]),
    ("一生中最爱", "谭咏麟", ["港乐经典"]),
    ("朋友", "谭咏麟", ["港乐经典"]),
    ("红日", "李克勤", ["港乐经典"]),
    ("月半小夜曲", "李克勤", ["港乐经典"]),
    ("友情岁月", "郑伊健", ["港乐经典"]),
    ("漂洋过海来看你", "娃娃（金智娟）", ["港乐经典", "华语流行"]),
    ("再回首", "姜育恒", ["港乐经典", "华语流行"]),

    # ---- 摇滚 / 乐队 ----
    ("倔强", "五月天", ["摇滚", "华语流行"]),
    ("突然好想你", "五月天", ["摇滚", "华语流行"]),
    ("知足", "五月天", ["摇滚", "华语流行"]),
    ("温柔", "五月天", ["摇滚", "华语流行"]),
    ("恋爱ING", "五月天", ["摇滚", "华语流行"]),
    ("蓝莲花", "许巍", ["摇滚"]),
    ("曾经的你", "许巍", ["摇滚"]),
    ("故乡", "许巍", ["摇滚", "民谣"]),
    ("夜空中最亮的星", "逃跑计划", ["摇滚"]),
    ("山海", "草东没有派对", ["摇滚"]),
    ("一无所有", "崔健", ["摇滚"]),
    ("花房姑娘", "崔健", ["摇滚"]),
    ("假行僧", "崔健", ["摇滚"]),
    ("挪威的森林", "伍佰", ["摇滚", "华语流行"]),
    ("Last Dance", "伍佰", ["摇滚", "华语流行"]),
    ("突然的自我", "伍佰", ["摇滚", "华语流行"]),
    ("死了都要爱", "信乐团", ["摇滚"]),
    ("自由", "张震岳", ["摇滚", "华语流行"]),
    ("爱我别走", "张震岳", ["摇滚", "华语流行"]),
    ("小宇", "张震岳", ["摇滚", "华语流行"]),
    ("爱人错过", "告五人", ["摇滚", "华语流行"]),
    ("平凡之路", "朴树", ["摇滚", "民谣"]),
    ("那些花儿", "朴树", ["民谣"]),

    # ---- 民谣 ----
    ("成都", "赵雷", ["民谣"]),
    ("南方姑娘", "赵雷", ["民谣"]),
    ("理想", "赵雷", ["民谣"]),
    ("董小姐", "宋冬野", ["民谣"]),
    ("斑马斑马", "宋冬野", ["民谣"]),
    ("南山南", "马頔", ["民谣"]),

    # ---- 说唱 / 嘻哈 ----
    ("野狼disco", "董宝石（宝石Gem）", ["说唱/嘻哈"]),
    ("差不多先生", "MC HotDog", ["说唱/嘻哈"]),
    ("目不转睛", "王以太", ["说唱/嘻哈"]),
    ("经济舱", "KAFE.HU", ["说唱/嘻哈"]),
    ("烈火战马", "GAI周延", ["说唱/嘻哈"]),
    ("沧海一声笑", "许冠杰", ["港乐经典", "国风/古风"]),

    # ---- 国风 / 古风 ----
    ("赤伶", "HITA", ["国风/古风"]),
    ("牵丝戏", "银临", ["国风/古风"]),

    # ---- 电子 / 电音 ----
    ("Faded", "Alan Walker", ["电子/电音", "欧美流行"]),
    ("Something Just Like This", "The Chainsmokers / Coldplay", ["电子/电音", "欧美流行"]),
    ("江南Style", "PSY", ["日韩流行", "电子/电音"]),

    # ---- 古典 / 器乐 ----
    ("卡农", "帕赫贝尔", ["古典/器乐"]),
    ("天空之城", "久石让", ["古典/器乐"]),
    ("克罗地亚狂想曲", "马克西姆", ["古典/器乐"]),

    # ---- 爵士 ----
    ("Fly Me To The Moon", "Frank Sinatra", ["爵士", "欧美流行"]),
    ("What A Wonderful World", "Louis Armstrong", ["爵士", "欧美流行"]),

    # ---- 日韩流行 ----
    ("Gee", "少女时代", ["日韩流行"]),
    ("Dynamite", "BTS", ["日韩流行", "欧美流行"]),

    # ---- 欧美流行 ----
    ("Bad Guy", "Billie Eilish", ["欧美流行", "电子/电音"]),
    ("Shape of You", "Ed Sheeran", ["欧美流行"]),
    ("Yesterday", "The Beatles", ["欧美流行", "摇滚"]),
    ("Hotel California", "Eagles", ["欧美流行", "摇滚"]),
    ("Rolling in the Deep", "Adele", ["欧美流行", "R&B/灵魂"]),

    # ---- 音乐剧 ----
    ("Memory", "音乐剧《猫》", ["音乐剧"]),
    ("Do Re Mi", "音乐剧《音乐之声》", ["音乐剧"]),
]


def song_options() -> list:
    """返回全部可联想的歌名（前端输入框做提示用）。"""
    return [{"song": s, "artist": a, "styles": st} for s, a, st in SONG_KB]


def _norm(text: str) -> str:
    """归一化：去空白/书名号/常见标点，英文转小写，便于模糊匹配。"""
    return re.sub(r"[\s《》（）()·,，.。!！?？'\"\-—_/]+", "", (text or "")).lower()


def _find_song(query: str):
    """三级匹配：精确 → 子串 → 字符相似度（防错别字，如「情天」→「晴天」）。"""
    q = _norm(query)
    if not q:
        return None
    for song, artist, styles in SONG_KB:
        if _norm(song) == q:
            return {"song": song, "artist": artist, "styles": styles, "match": "exact"}
    for song, artist, styles in SONG_KB:
        if q in _norm(song) or _norm(song) in q:
            return {"song": song, "artist": artist, "styles": styles, "match": "partial"}
    best, best_ratio = None, 0.0
    for song, artist, styles in SONG_KB:
        r = difflib.SequenceMatcher(None, q, _norm(song)).ratio()
        if r > best_ratio:
            best, best_ratio = (song, artist, styles), r
    # 短歌名允许更宽松的容错（「情天」→「晴天」共同字符占比 0.5），
    # 但会带上 match='fuzzy'，前端可提示「你是不是想找《晴天》」。
    threshold = 0.5 if len(q) <= 3 else 0.62
    if best and best_ratio >= threshold:
        s, a, st = best
        return {"song": s, "artist": a, "styles": st, "match": "fuzzy", "similarity": round(best_ratio, 3)}
    return None


def _concerts_by_styles(db, styles: list, limit: int = 8) -> list:
    """按风格反查库中「真实存在且尚未开演」的演出，最多 limit 场。"""
    from . import models

    if not styles:
        return []
    rows = (
        db.query(models.Concert.id, models.Concert.title, models.Concert.artist,
                 models.Concert.city, models.Concert.category, models.Concert.start_time)
        .join(models.ConcertTag, models.ConcertTag.concert_id == models.Concert.id)
        .filter(models.ConcertTag.tag_type == "style",
                models.ConcertTag.tag_value.in_(styles),
                models.Concert.start_time > datetime.now())
        .distinct().limit(limit).all()
    )
    return [
        {"concert_id": cid, "title": t, "artist": a, "city": c, "category": cat,
         "start_time": st.isoformat() if hasattr(st, "isoformat") else str(st or "")}
        for cid, t, a, c, cat, st in rows
    ]


def _artists_by_styles(db, styles: list, limit: int = 8) -> list:
    """相近歌手 = 知识表同风格歌手（干净可靠） + 库中同风格演出的真实艺人（补充）。"""
    from . import models

    # 知识表里的歌手名是人工核对过的，优先展示
    kb_artists = [a for _s, a, st in SONG_KB if set(st) & set(styles)]
    live = (
        db.query(models.Concert.artist)
        .join(models.ConcertTag, models.ConcertTag.concert_id == models.Concert.id)
        .filter(models.ConcertTag.tag_type == "style",
                models.ConcertTag.tag_value.in_(styles),
                models.Concert.start_time > datetime.now())
        .distinct().limit(60).all()
    )

    # 库里 artist 有少量「标题截断」的脏值（如「活水伍周年｜」「谢霆锋 进化」），
    # 这里用「像不像人名」的启发式清洗，保证弹窗里提示的都是读得通的名字。
    bad_chars = set("｜|·「」《》【】[]（）()／/&＆,，.。!！—-")
    bad_words = ["周年", "演出", "剧目", "专场", "巡演", "音乐", "现场", "系列",
                 "嘉年华", "录制", "消费", "音乐会", "站", "话剧", "恋歌",
                 "金曲", "莫西干", "钢琴师", "来看你", "戏社", "钱塘"]

    def looks_like_name(n: str) -> bool:
        if not n or any(ch in bad_chars for ch in n):
            return False
        if any(w in n for w in bad_words) or any(ch.isdigit() for ch in n):
            return False
        # 英文歌手名（Alan Walker / The Chainsmokers）允许带空格，长度放宽
        if all(ch.isascii() and (ch.isalpha() or ch.isspace()) for ch in n):
            return 2 <= len(n) <= 24
        cn = sum("一" <= ch <= "鿿" for ch in n)
        # 纯中文名一般 2~4 字；更长的多半是标题片段
        if cn == len(n) and not (2 <= len(n) <= 4):
            return False
        return len(n) <= 8

    merged, seen = [], set()
    for name in kb_artists + [a for (a,) in live if a]:
        n = name.split(" / ")[0].strip()
        # 只有「中文人名 + 多余后缀」（如「谢霆锋 进化」）才截第一段，英文名不截
        if " " in n and any("一" <= ch <= "鿿" for ch in n):
            n = n.split(" ")[0].strip()
        if not looks_like_name(n) or n in seen:
            continue
        seen.add(n)
        merged.append(n)
        if len(merged) >= limit:
            break
    return merged


def _semantic_fallback(db, query: str, limit: int = 8) -> list:
    """知识表未收录时，用系统已有的 TF-IDF 语义索引找相近演出。"""
    from . import models

    try:
        from .intelligence import _get_index
        hits = _get_index(db).search(query, k=limit, min_score=0.01)
    except Exception:
        hits = []
    if not hits:
        return []
    ids = [cid for cid, _ in hits]
    rows = (
        db.query(models.Concert.id, models.Concert.title, models.Concert.artist,
                 models.Concert.city, models.Concert.category, models.Concert.start_time)
        .filter(models.Concert.id.in_(ids), models.Concert.start_time > datetime.now()).all()
    )
    return [
        {"concert_id": r[0], "title": r[1], "artist": r[2], "city": r[3],
         "category": r[4],
         "start_time": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5] or "")}
        for r in rows
    ]


def match_song(db, query: str, limit: int = 8) -> dict:
    """
    输入歌名 → 输出可直接喂给推荐接口的「软偏好」。

    返回 {
      matched: 是否命中知识表, song, singer, styles, related_artists,
      concerts: 同类真实演出（含 id）, fallback: 是否走了语义兜底, message
    }
    前端把 styles / related_artists / concerts[].concert_id 一起存进偏好里的 song 项，
    推荐接口据此做重排序加权。
    """
    q = (query or "").strip()
    if not q:
        return {"matched": False, "message": "还没有输入歌名", "styles": [],
                "related_artists": [], "concerts": [], "fallback": False}

    hit = _find_song(q)
    if hit:
        styles = hit["styles"]
        concerts = _concerts_by_styles(db, styles, limit)
        return {
            "matched": True,
            "song": hit["song"],
            "singer": hit["artist"],
            "match": hit["match"],
            "styles": styles,
            "related_artists": _artists_by_styles(db, styles),
            "concerts": concerts,
            "fallback": False,
            "message": f"《{hit['song']}》· {hit['artist']} → 属于「{' / '.join(styles)}」，"
                       f"为你找到 {len(concerts)} 场相近风格的真实演出",
        }

    # 未收录：退回 TF-IDF 语义检索，不让用户卡住
    concerts = _semantic_fallback(db, q, limit)
    return {
        "matched": False,
        "song": q,
        "singer": "",
        "styles": [],
        "related_artists": [],
        "concerts": concerts,
        "fallback": True,
        "message": (f"歌名库暂未收录《{q}》，已用语义检索找到 {len(concerts)} 场相关演出"
                    if concerts else
                    f"暂未找到与《{q}》相关的演出，这一项可以直接跳过，其他偏好照样生效"),
    }
