"""
Pydantic 数据校验模型（API 请求/响应结构）。

FastAPI 用这些模型做参数校验与自动文档（Swagger）。
"""
from datetime import datetime

from pydantic import BaseModel, Field


# ---------------- 用户 ----------------
class UserRegister(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(default="", max_length=128)
    city: str = Field(default="", max_length=32)


class UserLogin(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(default="", max_length=128)


class UserOut(BaseModel):
    id: int
    username: str
    city: str
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------- 登录时的交互式偏好 ----------------
class PreferenceIn(BaseModel):
    """六项偏好（预算/城市/时间/歌手/风格/歌名），每项都带 skipped 标记。"""
    pref: dict


class PreferenceOut(BaseModel):
    user_id: int
    pref: dict
    summary: str = ""
    updated_at: str = ""


# ---------------- 演出 ----------------
class ConcertOut(BaseModel):
    id: int
    title: str
    artist: str
    province: str = ""  # 所属省份
    city: str
    venue: str
    category: str
    price_tier: str
    start_time: datetime
    description: str
    poster_url: str
    platform: str = ""
    ticket_url: str = ""
    duration: str = ""
    language: str = ""
    # 场次 / 票价明细（JSON 字符串），为空表示无明细数据
    sessions: str = ""
    price_tiers: str = ""
    # ---- 生命周期（前端据此显示「预售·11/19 开售」「在售」并做倒计时）----
    sale_status: str = "onsale"          # presale / onsale / ended
    sale_start_time: datetime | None = None
    # ---- 数据可信度：来源链接 + 是否已核验（真实票务信息）----
    source_url: str = ""
    sale_platform: str = ""
    verified: int = 0
    # 数据来源：dahepiao（票务站抓取）/ real_probe（城市定向探测）/ manual（人工录入）
    # 管理端据此显示「来源」列，便于区分抓取数据与人工维护数据
    source: str = ""
    # 语义检索时的匹配度（0~1），仅 /api/search 返回，其余接口为 0
    semantic_score: float = 0.0
    # ---- 巡演系列：同一轮巡演在不同城市的多场演出，列表里只出一条 ----
    # 卡片据此显示「6 城 8 场」角标，点进详情页再按城市选场次
    series_count: int = 1
    series_cities: list[str] = []
    # 同系列的全部场次（仅详情接口填充），供「选择场次」使用
    series_sessions: list[dict] = []

    model_config = {"from_attributes": True}


# ---------------- 评分 / 行为 ----------------
class RatingIn(BaseModel):
    user_id: int
    concert_id: int
    score: float = Field(..., ge=1.0, le=5.0)


class BehaviorIn(BaseModel):
    user_id: int
    concert_id: int
    # dislike 为负反馈，与三种正向行为共用一张表，但由引擎区别处理
    behavior_type: str = Field(..., pattern="^(click|favorite|buy|dislike)$")
    # 点「不感兴趣」时前端把当前展示的演出 id 一起传来，
    # 后端据此挑一条不在屏幕上的新推荐即时补位（无刷新替换）
    visible_ids: list[int] = Field(default_factory=list)


class ExposureIn(BaseModel):
    """前端批量上报曝光日志；一次推荐通常上报一批 concert_id。"""
    user_id: int
    concert_ids: list[int] = Field(default_factory=list)
    scene: str = "home"


# ---------------- 推荐请求 / 响应 ----------------
class RecommendQuery(BaseModel):
    user_id: int
    scene: str = Field(default="home", pattern="^(home|similar|coldstart|dimension)$")
    concert_id: int | None = None  # scene=similar 时必填
    k: int = Field(default=10, ge=1, le=50)


class RecommendItem(BaseModel):
    concert_id: int
    title: str
    artist: str
    province: str = ""  # 所属省份
    city: str
    category: str
    score: float
    reason: str = ""  # 推荐理由（用于前端展示可解释性）
    # 以下是完整演出信息。带上它们后，推荐列表里的卡片也能直接显示
    # 场馆/票价，并让「购票」按钮直接跳转到对应购票链接，无需先进详情页。
    venue: str = ""
    price_tier: str = ""
    # 真实票档明细（JSON 字符串）与场次明细：卡片靠它显示「¥380 起」，
    # 用户在预算偏好下才能自行核对「这场是不是真的落在我的预算里」。
    price_tiers: str = ""
    sessions: str = ""
    start_time: str = ""
    description: str = ""
    poster_url: str = ""
    platform: str = ""
    ticket_url: str = ""
    duration: str = ""
    language: str = ""
    # 推荐归因（可解释推荐）：两路召回贡献占比 + 触发来源 + 命中标签
    # 结构见 engine.explain()：{cf, content, kind, sources:[{concert_id,title,sim}], tags:[...]}
    explain: dict | None = None
    # 命中了本次登录选择的哪些偏好（如「你选的歌手」「这首歌的曲风」）
    pref_hits: list[str] = []
    # 同系列（同轮巡演）共有多少场、覆盖哪些城市
    series_count: int = 1
    series_cities: list[str] = []


class RecommendResponse(BaseModel):
    user_id: int
    scene: str
    items: list[RecommendItem]
    # 本次是否应用了登录偏好引导 / 用户可读的偏好摘要 / 条件过严时的放宽提示
    pref_applied: bool = False
    pref_summary: str = ""
    pref_relaxed: str = ""


# ---------------- 评估 ----------------
class EvaluateResponse(BaseModel):
    n_users: int
    precision_at_k: float
    recall_at_k: float
    ndcg_at_k: float
    rmse: float
    mae: float
    coverage: float
    diversity: float
    novelty: float
