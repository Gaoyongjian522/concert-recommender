"""
全局配置：数据库连接、融合权重、推荐参数。

设计说明：
- 通过 .env 覆盖配置，做到「开发/生产」一套代码两种数据库。
- 本地默认 SQLite，开箱即跑；生产切 MySQL（见 .env.example）。
- 融合权重 W_ITEMCF / W_USERCF / W_CONTENT 不必和为 1，内部会归一化，方便调参。
"""
import os

from dotenv import load_dotenv

load_dotenv()

# 数据库：默认 SQLite（开发/演示），生产改为 MySQL 连接串
# MySQL 示例：mysql+pymysql://user:pass@localhost:3306/concert_rec
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./concert_rec.db")

# ---------------- 混合推荐三路融合权重 ----------------
# 三路分别是 ItemCF（主召回）、UserCF（辅助召回）、内容过滤（冷启动兜底）。
# 2026-11-30 重扫：早期网格搜索（0.8/0.1/0.6，NDCG 0.1165）是在清洗前的库上做的，
# 经过多轮去重与脏数据清理后矩阵已变，内容权重 0.6 会把准确率稀释到低于纯 ItemCF。
# 细扫结果（tools/tune_weights.py，按时间留出、60 用户、步长 0.05）：
#   CF 占比 0.60（旧值）-> NDCG@10 9.84%
#   CF 占比 0.85        -> 11.77%   ← 采用
#   CF 占比 1.00（纯 CF）-> 11.98%（峰值，但内容归零后 532 场零交互演出无曝光通道）
# 取 0.85：NDCG 只差 0.21pt，却保住 15% 内容权重作为新演出的曝光兜底。
# 权重不必和为 1，fuse_multi 内部会按总和归一化。
W_ITEMCF = float(os.getenv("W_ITEMCF", "0.75"))   # 物品协同过滤（主召回）
W_USERCF = float(os.getenv("W_USERCF", "0.1"))    # 用户协同过滤（辅助召回）
W_CONTENT = float(os.getenv("W_CONTENT", "0.15"))  # 内容过滤（兜底召回，过高会拉低准确率）

# 兼容旧字段：历史上只有两路（CF=ItemCF / 内容），保留以便旧配置仍可读
W_CF = W_ITEMCF

# ---------------- 协同过滤超参（离线网格搜索结果） ----------------
# ItemCF 物品相似度：alpha 为热门惩罚指数（0.5 = 经典余弦），IUF 为活跃用户降权。
# 取 alpha=0.5（经典余弦）+ IUF + 邻居截断 20。
# 依据：5 档留出比例（0.2/0.25/0.3/0.35/0.4）取平均的 NDCG@10——
#   经典余弦 0.0938 → 仅加 IUF 0.0931 → 仅加截断 0.0965 → IUF+截断 0.0970（+3.4%）。
# 注：单次划分的差异可达 ±0.01，会淹没这几项改进，故必须以多档平均判断。
ITEMCF_ALPHA = float(os.getenv("ITEMCF_ALPHA", "0.5"))
ITEMCF_IUF = os.getenv("ITEMCF_IUF", "1") == "1"
ITEMCF_TOPN = int(os.getenv("ITEMCF_TOPN", "20"))

# UserCF 用户近邻：topn=15 最优（NDCG@10=0.0980），过少（5）噪声大、过多（30）引入无关邻居
USERCF_TOPN = int(os.getenv("USERCF_TOPN", "15"))
USERCF_IIF = os.getenv("USERCF_IIF", "1") == "1"

# 行为时间衰减：score *= exp(-λ · 距今天数)
# 离线扫描未观测到正向增益（0 → 0.1050，0.01 → 0.1032），故默认关闭。
# 保留该能力是为了在真实长期数据（口味确实会漂移）上启用，可作消融实验对照组。
TIME_DECAY_LAMBDA = float(os.getenv("TIME_DECAY_LAMBDA", "0.0"))

# 推荐列表默认长度
TOP_K = int(os.getenv("TOP_K", "10"))

# 隐式行为置信度权重：将点击/收藏/购买折算进协同过滤交互矩阵
BEHAVIOR_WEIGHT = {
    "click": 1.0,
    "favorite": 3.0,
    "buy": 4.0,
}

# 显式评分缺失、仅有隐式行为时，折算的基础分值
IMPLICIT_BASE = 1.0

# ---------------- 负反馈、曝光去重与新增推荐能力（论文第十章） ----------------
# 设计原则：所有新能力都是「可开关的旁路」，不改动已调好的三路融合权重，
# 也不改变离线主结论；实验室页面可通过请求参数临时关闭某一项做对照演示。
# 注意：.env 中若存在同名键会覆盖这里的值，改默认值时请同步 .env.example。

# 负反馈行为类型：这类记录不进入正向交互矩阵（由 engine 显式过滤），
# 只用于「排除该演出 + 压低其相似邻居的分数」。
NEGATIVE_BEHAVIORS = {"dislike"}
DISLIKE_DECAY = float(os.getenv("DISLIKE_DECAY", "0.6"))       # 相似邻居分数乘数
DISLIKE_NEIGHBOR_TOPN = int(os.getenv("DISLIKE_NEIGHBOR_TOPN", "10"))

# 曝光去重：N 天内曝光过、但用户没有任何正向行为的演出不再重复推荐。
EXPOSURE_DEDUP_ENABLED = os.getenv("EXPOSURE_DEDUP_ENABLED", "1") == "1"
EXPOSURE_DEDUP_DAYS = int(os.getenv("EXPOSURE_DEDUP_DAYS", "7"))
# 曝光至少达到这个次数、且用户从未产生正向行为，才不再重复推。
# 设为 2 是为了避免「刷新一次页面推荐就全换掉」这种糟糕体验。
EXPOSURE_DEDUP_MIN_COUNT = int(os.getenv("EXPOSURE_DEDUP_MIN_COUNT", "2"))

# MMR 多样性重排：score = λ·相关度 -(1-λ)·与已选项最大内容相似度。
# λ=1 等价于关闭重排；0.85 为「轻微去同质化」，对 NDCG 影响很小。
MMR_ENABLED = os.getenv("MMR_ENABLED", "1") == "1"
MMR_LAMBDA = float(os.getenv("MMR_LAMBDA", "0.85"))

# 探索与利用：Top-K 中 ε 比例的位置换成高新颖性长尾候选。
EE_ENABLED = os.getenv("EE_ENABLED", "1") == "1"
EE_EPSILON = float(os.getenv("EE_EPSILON", "0.1"))
EE_POOL = int(os.getenv("EE_POOL", "60"))                       # 长尾候选池大小

# 新演出属性投影：零交互演出借 Top-N 相似老演出的 ItemCF 相似度向量作代理。
NEW_ITEM_PROXY_ENABLED = os.getenv("NEW_ITEM_PROXY_ENABLED", "1") == "1"
NEW_ITEM_PROXY_TOPN = int(os.getenv("NEW_ITEM_PROXY_TOPN", "5"))
# 代理相似度整体缩放：内容相似只是「估计」，不能盖过真实共现证据
NEW_ITEM_PROXY_STRENGTH = float(os.getenv("NEW_ITEM_PROXY_STRENGTH", "0.6"))

# ---------------- 隐语义模型离线对照（ALS / BPR-MF） ----------------
# 仅用于离线评估对比，不接入线上融合；全部固定种子，保证结果可复现。
# 隐因子维度分别取扫描最优值（单次时间留出，80 位测试用户，见文档第十章）：
# ALS 在小样本上低维更稳（F=8 → 0.0652，F=32 → 0.0538）；
# BPR 直接优化排序、容量需求更高（F=32 → 0.0735，F=8 → 0.0646）。
MF_FACTORS = int(os.getenv("MF_FACTORS", "16"))           # 通用默认，供调试使用
MF_ALS_FACTORS = int(os.getenv("MF_ALS_FACTORS", "8"))
MF_BPR_FACTORS = int(os.getenv("MF_BPR_FACTORS", "32"))
MF_SEED = int(os.getenv("MF_SEED", "20261110"))
MF_ALS_ALPHA = float(os.getenv("MF_ALS_ALPHA", "10.0"))        # 隐式置信度 c = 1 + α
MF_ALS_REG = float(os.getenv("MF_ALS_REG", "0.01"))
MF_ALS_ITERS = int(os.getenv("MF_ALS_ITERS", "15"))
MF_BPR_LR = float(os.getenv("MF_BPR_LR", "0.05"))
MF_BPR_REG = float(os.getenv("MF_BPR_REG", "0.01"))
MF_BPR_EPOCHS = int(os.getenv("MF_BPR_EPOCHS", "25"))

SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-prod")

# 后端管理系统（/admin）独立管理员账号。
# 仅用于演示/答辩，生产环境务必修改为强密码。账号密码不存数据库，直接走 .env。
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")

# ---------------- 实时同步：Ticketmaster Discovery API（国际演出真实数据源） ----------------
# 免费官方 API，自助申请：https://developer.ticketmaster.com/ （注册即得 Consumer Key）
# 留空则不拉取国际演出，系统仅保留「策展式中国演出清单」+ 随机生成数据。
# 注意：该 API 覆盖美/加/墨/澳/新/英/爱及欧洲，不含中国大陆演出；价格为可选字段、近期多缺失。
TICKETMASTER_API_KEY = os.getenv("TICKETMASTER_API_KEY", "")
TICKETMASTER_COUNTRY = os.getenv("TICKETMASTER_COUNTRY", "US")  # 拉取国家代码：US/CA/GB/AU 等
TICKETMASTER_KEYWORDS = [k.strip() for k in os.getenv("TICKETMASTER_KEYWORDS", "concert,music,festival").split(",") if k.strip()]
TICKETMASTER_PAGE_SIZE = int(os.getenv("TICKETMASTER_PAGE_SIZE", "50"))

# ---------------- 实时同步：火山引擎方舟 Ark 联网搜索（国内演出真实数据源） ----------------
# 字节官方「联网搜索」能力，实时检索大麦/猫眼等正规购票平台的演出动态并交叉验证，对标国内正规票务网站。
# 文档：https://www.volcengine.com/docs/82379/1338552  （Responses API，OpenAI 协议兼容）
# 申请：登录火山方舟(ark.volcengine.com) -> 创建 API Key -> 开通 doubao 模型 -> 开启「联网搜索」组件。
# 留空则不拉取国内实时演出，系统仅保留「策展式中国演出清单」+ 随机生成数据。
# 说明：该接口返回的是搜索增强文本（含大麦/猫眼引用），本适配器用提示词让其输出结构化 JSON 再入库。
VOLCENGINE_ARK_API_KEY = os.getenv("VOLCENGINE_ARK_API_KEY", "")
VOLCENGINE_BASE_URL = os.getenv("VOLCENGINE_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3/responses")
VOLCENGINE_MODEL = os.getenv("VOLCENGINE_MODEL", "doubao-seed-2-1-pro-260915")  # 支持 web_search 的方舟模型
# 同步时执行的检索词（会触发联网搜索，每次同步各跑一遍）。可改为城市名/艺人名以更精准。
VOLCENGINE_QUERIES = [
    k.strip() for k in os.getenv(
        "VOLCENGINE_QUERIES",
        "列出当前大麦和猫眼正在预售或即将开售的全国演唱会，按城市分组",
    ).split("|") if k.strip()
]
VOLCENGINE_MAX_PER_SYNC = int(os.getenv("VOLCENGINE_MAX_PER_SYNC", "60"))  # 单次同步最多落库的国内演出数

# ---- 费用控制（按 token 计费，实测不设限时单次可达 1 元以上）----
# 单次调用的输出上限。关掉思考后实际输出通常只有几百 token，1200 是安全余量。
VOLCENGINE_MAX_OUTPUT_TOKENS = int(os.getenv("VOLCENGINE_MAX_OUTPUT_TOKENS", "1200"))
# 同一城市两次定向检索的最小间隔（天）。演出信息不会天天变，没必要反复查同一城市。
VOLCENGINE_PROBE_COOLDOWN_DAYS = int(os.getenv("VOLCENGINE_PROBE_COOLDOWN_DAYS", "7"))
# 每日调用次数硬闸门（所有城市合计）。超出后当轮直接跳过，不做任何请求。
VOLCENGINE_DAILY_CALLS = int(os.getenv("VOLCENGINE_DAILY_CALLS", "6"))
