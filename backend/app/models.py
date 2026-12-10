"""
数据库 ORM 模型（SQLAlchemy 2.0 风格）。

实体关系：
- User       用户（含偏好城市，用于冷启动同城兜底）
- Concert    演出（演唱会/Livehouse/音乐节），含艺人/城市/场馆/类型/票价档/时间
- ConcertTag 演出标签（artist/city/category/price_tier），用于内容过滤特征
- Rating     显式评分（1~5 星），协同过滤主输入之一
- Behavior   隐式行为（click/favorite/buy），折算进协同过滤矩阵并供线上 CTR/CVR 统计
"""
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Table, Column
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128), default="")
    province: Mapped[str] = mapped_column(String(32), default="")  # 偏好省份
    city: Mapped[str] = mapped_column(String(32), default="")  # 偏好城市，冷启动用
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    # ---- 登录时的「交互式偏好引导」----
    # 用一列 JSON 存六项偏好（预算/城市/时间/歌手/风格/歌名），避免为每项各建一列。
    # 每个小项都形如 {"skipped": false/true, ...}，跳过项不参与约束过滤与重排序。
    # 示例：{"budget":{"skipped":false,"max":600},"cities":{"skipped":true},...}
    # 旧库没有这两列时，由 database.ensure_extra_columns() 幂等补上，不重建数据库。
    pref_json: Mapped[str] = mapped_column(String(2048), default="")
    pref_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)

    ratings: Mapped[list["Rating"]] = relationship(back_populates="user")
    behaviors: Mapped[list["Behavior"]] = relationship(back_populates="user")


class Concert(Base):
    __tablename__ = "concerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(128), index=True)
    artist: Mapped[str] = mapped_column(String(64), index=True)
    province: Mapped[str] = mapped_column(String(32), index=True, default="")  # 所属省份
    city: Mapped[str] = mapped_column(String(32), index=True)  # 所属地级市
    venue: Mapped[str] = mapped_column(String(128), default="")
    category: Mapped[str] = mapped_column(String(32), index=True)  # 演唱会/Livehouse/音乐节
    price_tier: Mapped[str] = mapped_column(String(16), default="中")  # 低/中/高
    start_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    description: Mapped[str] = mapped_column(String(512), default="")
    poster_url: Mapped[str] = mapped_column(String(256), default="")
    platform: Mapped[str] = mapped_column(String(64), default="大麦网")  # 售票平台
    ticket_url: Mapped[str] = mapped_column(String(512), default="")  # 购票链接（跳转至对应票务平台搜索）
    duration: Mapped[str] = mapped_column(String(64), default="")  # 演出时长
    language: Mapped[str] = mapped_column(String(64), default="")  # 语言 / 字幕说明
    # 实时同步相关字段：
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active=在售(含预售) / ended=已结束(自动下架)
    source: Mapped[str] = mapped_column(String(16), default="generated", index=True)  # generated=随机生成 / real_cn=策展真实 / ticketmaster=官方API
    source_id: Mapped[str] = mapped_column(String(128), default="", index=True)  # 外部数据源唯一标识，用于 upsert 去重

    # ---- 数据真实性 / 开售时间（用于「预售上架、结束下架」的实时生命周期）----
    # sale_start_time 为空表示「开售时间未公布」，此时只要未开演即视为在售
    sale_start_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    # source_url 指向该演出信息的原始出处（票务站/官方稿件），答辩时可逐条核验
    source_url: Mapped[str] = mapped_column(String(512), default="")
    # verified=1 表示该条信息来自真实票务平台或官方公开信息，非模型生成
    verified: Mapped[int] = mapped_column(Integer, default=0, index=True)
    sale_platform: Mapped[str] = mapped_column(String(64), default="")  # 实际售票平台（大麦/猫眼/纷玩岛等）

    @property
    def sale_status(self) -> str:
        """三态生命周期：presale（预售/未开售）、onsale（在售）、ended（已结束）。

        每次读取都以当前时间为准实时计算，不依赖数据库里的 status 字段是否及时刷新，
        这样「到点自动开售」「开演即下架」无需重启或定时任务也不会出错。
        """
        now = datetime.now()
        if self.start_time and self.start_time <= now:
            return "ended"
        if self.sale_start_time and now < self.sale_start_time:
            return "presale"
        return "onsale"

    @property
    def on_shelf(self) -> bool:
        """是否应该出现在列表/推荐/搜索里（已结束的一律下架）。"""
        return self.sale_status != "ended"


    # ---- 场次与票价明细（JSON 字符串；为空表示无明细，前端兜底为「以官方为准」）----
    # 一场演出可能连开多天（如汪苏泷福州站连唱三天），这里不再为每个日期各插一条记录，
    # 而是把全部场次收在同一条演出里，配合下面的票价档位，在详情页统一展示，
    # 避免列表里出现标题重复的多条数据。
    # sessions    = [{"date":"2026-11-13","weekday":"周五","time":"19:00","note":""}, ...]
    sessions: Mapped[str] = mapped_column(String(1024), default="")
    # price_tiers = [{"zone":"内场A区","area":"内场","price":1680,"note":""}, ...]
    price_tiers: Mapped[str] = mapped_column(String(1024), default="")

    ratings: Mapped[list["Rating"]] = relationship(back_populates="concert")
    behaviors: Mapped[list["Behavior"]] = relationship(back_populates="concert")
    tags: Mapped[list["ConcertTag"]] = relationship(back_populates="concert")


class ConcertTag(Base):
    """演出标签表：内容过滤的特征来源。tag_type ∈ {artist, city, category, price_tier}。"""
    __tablename__ = "concert_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    concert_id: Mapped[int] = mapped_column(ForeignKey("concerts.id"), index=True)
    tag_type: Mapped[str] = mapped_column(String(32), index=True)
    tag_value: Mapped[str] = mapped_column(String(64), index=True)

    concert: Mapped["Concert"] = relationship(back_populates="tags")


class Rating(Base):
    """显式评分：用户给演出的 1~5 星。"""
    __tablename__ = "ratings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    concert_id: Mapped[int] = mapped_column(ForeignKey("concerts.id"), index=True)
    score: Mapped[float] = mapped_column(Float)  # 1.0 ~ 5.0
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    user: Mapped["User"] = relationship(back_populates="ratings")
    concert: Mapped["Concert"] = relationship(back_populates="ratings")


class Behavior(Base):
    """隐式行为：点击/收藏/购买/不感兴趣。behavior_type ∈ {click, favorite, buy, dislike}。

    dislike 是负反馈：不参与交互矩阵打分（由 engine 过滤），
    只用于排除该演出并压低其 ItemCF 相似邻居的推荐分。
    """
    __tablename__ = "behaviors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    concert_id: Mapped[int] = mapped_column(ForeignKey("concerts.id"), index=True)
    behavior_type: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    user: Mapped["User"] = relationship(back_populates="behaviors")
    concert: Mapped["Concert"] = relationship(back_populates="behaviors")


class Exposure(Base):
    """推荐曝光日志：记录「给用户看过哪些演出」，用于曝光去重与在线反馈闭环。

    一次推荐返回 K 条就写 K 条曝光；用户随后若产生 click/favorite/buy/rating，
    说明这次曝光是有效的，去重时不再排除该演出。
    由 Base.metadata.create_all() 自动建表，旧库也不受影响（幂等）。
    """
    __tablename__ = "exposures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    concert_id: Mapped[int] = mapped_column(ForeignKey("concerts.id"), index=True)
    scene: Mapped[str] = mapped_column(String(32), default="home")   # 曝光发生的场景
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class Order(Base):
    """购票意向单（轻量交易：不做在线选座，不接真实支付）。

    ## 为什么不是「在线订购」
    本课题的题目是《基于协同过滤算法的演唱会门票个性化推荐系统》，
    推荐算法才是主线。真实票务的座位锁、支付回调、退款对账属于独立的交易系统课题，
    与本系统「推荐 → 决策 → 去官方购票」的链路并不冲突，因此这里只沉淀**意向与售后**：
    用户选定票档与张数生成订单，跳转官方票务平台自行支付，回到本站标记「已购」，
    需要退票时提交申请，由管理端审核。

    ## 状态机
        pending → confirmed           用户标记已购（跳官方付完款回来）
        pending → cancelled           用户取消
        confirmed → refund_requested  用户申请退票（需填原因）
        refund_requested → refunded   管理员同意
        refund_requested → rejected   管理员驳回（退回 confirmed）

    状态流转集中在 routers/orders.py 与 routers/admin.py，任何非法跳转都会被拒绝并返回 409。
    """

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    concert_id: Mapped[int] = mapped_column(ForeignKey("concerts.id"), index=True)

    # 票档与金额：tier_zone 是演出 price_tiers 里的档位名，unit_price 为下单时的单价快照，
    # 之后官方调价不影响历史订单（订单金额必须可追溯）。
    tier_zone: Mapped[str] = mapped_column(String(64), default="")
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    amount: Mapped[float] = mapped_column(Float, default=0.0)

    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    contact_name: Mapped[str] = mapped_column(String(32), default="")
    contact_phone: Mapped[str] = mapped_column(String(32), default="")
    remark: Mapped[str] = mapped_column(String(200), default="")
    refund_reason: Mapped[str] = mapped_column(String(200), default="")
    admin_note: Mapped[str] = mapped_column(String(200), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
