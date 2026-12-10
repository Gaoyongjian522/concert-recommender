"""
偏好引导接口：给登录弹窗提供真实选项，并把「歌名」翻译成风格与相近演出。

- GET /api/preferences/options  城市 / 歌手 / 风格 / 预算 / 时间窗 / 歌名联想
- GET /api/preferences/song     输入歌名 → 曲风 + 相近歌手 + 同类真实演出
"""
from collections import Counter
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..data.regions import norm_city
from ..music_style import ARTIST_STYLES, STYLE_DESC, STYLE_ORDER, ensure_style_tags, style_counts
from ..preferences import BUDGET_TIERS, TIME_WINDOWS
from ..song_kb import SONG_KB, match_song, song_options

router = APIRouter(prefix="/api/preferences", tags=["偏好引导"])


def _known_artists_in_db(db, now) -> list:
    """
    歌手选项只给「确定是歌手、且库里真有演出」的名字。

    artist 字段里有少量标题截断的脏值（如「倒带」「我们的爱」），
    直接全量丢给下拉会很难看。这里用两张人工核对过的歌手名单
    （曲风映射表 + 歌名知识表）与库中演出做交集，保证：
      1. 选项都是真实歌手/团体；2. 选了之后库里一定有对应演出。
    用户仍可在输入框里自由填写任意歌手，走的是模糊软偏好。
    """
    known = set(ARTIST_STYLES.keys())
    known |= {a.split(" / ")[0].strip() for _s, a, _st in SONG_KB}
    known = {n for n in known if n}

    rows = (
        db.query(models.Concert.artist, models.Concert.id)
        .filter(models.Concert.start_time > now).all()
    )
    counter = Counter()
    for artist, cid in rows:
        text = artist or ""
        for name in known:
            if name.lower() in text.lower():
                counter[name] += 1
    # 同名歌手只算一次，按库内场次数排序，最多 40 个
    return [{"name": n, "count": c} for n, c in counter.most_common(40)]


@router.get("/options")
def preference_options(db: Session = Depends(get_db)):
    """
    弹窗里所有可选项都来自「当前真实在售的演出」，不会出现选了却没结果的死选项。
    """
    # 风格标签是启动时幂等生成的；这里再兜一次，保证后端没重启时也能用
    ensure_style_tags(db)
    now = datetime.now()

    city_rows = (
        db.query(models.Concert.city, func.count(models.Concert.id))
        .filter(models.Concert.start_time > now)
        .group_by(models.Concert.city).all()
    )
    city_counter = Counter()
    for name, cnt in city_rows:
        label = norm_city(name or "")
        if label:
            city_counter[label] += cnt
    cities = [{"name": c, "count": n} for c, n in city_counter.most_common(40)]

    artists = _known_artists_in_db(db, now)

    counts = style_counts(db)
    styles = [
        {"name": s, "desc": STYLE_DESC.get(s, ""), "count": counts.get(s, 0)}
        for s in STYLE_ORDER if counts.get(s, 0) > 0
    ]

    songs = song_options()
    return {
        "cities": cities,
        "artists": artists,
        "styles": styles,
        "budgets": BUDGET_TIERS,
        "time_windows": TIME_WINDOWS,
        # 输入联想用全量歌名；首页弹窗直接展示前 12 首作为快捷示例
        "songs": songs,
        "hot_songs": songs[:12],
    }


@router.get("/song")
def match_song_api(
    q: str = Query(..., min_length=1, max_length=48, description="歌名，如「晴天」「成都」"),
    k: int = Query(8, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """
    输入一个歌名 → 返回曲风、相近歌手、以及库里同类风格 / 相近的真实演出。
    结果会作为「软偏好」存进用户的 song 项，参与推荐重排序。
    """
    ensure_style_tags(db)
    return match_song(db, q, limit=k)
