# 演唱会门票个性化推荐系统

基于**协同过滤 + 内容过滤的混合推荐**算法，面向演唱会/演出票务场景的个性化推荐系统。
前后端分离：Python（FastAPI）负责算法与推荐服务，Vue3 负责前端展示。

## 核心特性

- **混合推荐算法**（本项目重点）
  - 协同过滤：ItemCF（基于物品，主线）+ UserCF（基于用户，辅助召回）
  - 内容过滤：基于演出标签（艺人/城市/类型/票价档）的特征向量与用户画像
  - **加权融合**：`final = w_cf·norm(cf) + w_content·norm(content)`，权重可在配置/管理接口调节
- **多场景推荐**
  - 首页「猜你喜欢」（个性化融合推荐）
  - 演出详情页「相似演出」
  - 冷启动兜底（新用户：热门 + 同城）
  - 维度推荐（偏好城市 / 艺人）
- **离线评估**：Precision@K / Recall@K / NDCG@K、RMSE / MAE、覆盖率 / 多样性 / 新颖性
- **线上指标**：CTR / CVR 代理（基于行为日志统计）
- **数据双通道**：内置数据生成器（开箱即跑）+ 合规爬虫模块（自行在授权环境运行）

## 目录结构

```
concert-recommender/
├── backend/                 # Python 后端（FastAPI）
│   ├── app/
│   │   ├── main.py          # 应用入口
│   │   ├── config.py        # 配置（DB、融合权重）
│   │   ├── database.py      # SQLAlchemy 引擎/会话
│   │   ├── models.py        # ORM 模型
│   │   ├── schemas.py       # Pydantic 校验
│   │   ├── data/            # 数据生成器 + 合规爬虫
│   │   ├── recommender/     # 推荐算法（ItemCF/UserCF/Content/Fusion/ColdStart/Engine）
│   │   ├── evaluation/      # 离线评估指标
│   │   └── routers/         # API 路由（用户/演出/评分/行为/推荐/管理）
│   ├── scripts/             # init_db / retrain
│   ├── schema.sql           # MySQL 建表语句
│   └── requirements.txt
├── frontend/                # Vue3 前端（Vite）
├── docs/                    # 设计说明书 / 部署指南
└── docker-compose.yml       # MySQL + phpMyAdmin
```

## 快速开始

```bash
# 1) 后端：安装依赖并初始化（默认 SQLite，开箱即跑）
cd backend
pip install -r requirements.txt
cp .env.example .env
python -m scripts.init_db
uvicorn app.main:app --reload --port 8000
# 打开 http://127.0.0.1:8000/docs 查看接口

# 2) 前端：另开终端
cd frontend
npm install
npm run dev
# 打开 http://localhost:5173
```

> 生产数据库用 MySQL：见 `docs/部署指南.md`（docker-compose 已备好）。

## 素材准备

本仓库**不包含图片素材**，原因有二：体积过大（海报共 1888 张、约 245 MB），且素材抓取自第三方票务平台，公开分发存在版权风险。

| 目录 | 内容 | 是否入仓 |
|---|---|---|
| `frontend/public/posters/` | 演出海报与品类氛围图 | 否 |
| `backend/assets/plates/` | 风格化底版 17 张 | 否 |

未准备素材时系统仍可运行：卡片会回落到内置品类配色与渐变色块，推荐逻辑、接口与数据流程不受影响，仅视觉效果打折。需要完整视觉时，在 `backend` 目录执行：

```bash
python -m scripts.fetch_concert_posters   # 抓取演出海报到 frontend/public/posters/
```

> 抓取脚本仅供本地学习与演示，请遵守来源站点的 robots 协议与使用条款。

## 数据库

仓库不含 `concert_rec.db`（数据库文件及历史备份均已忽略）。首次运行按以下任一方式初始化：

```bash
python -m scripts.init_db                # 建表 + 生成演示数据（开箱即用）
python -m scripts.import_real_concerts   # 导入真实演出数据（需联网）
```

表结构见 `backend/schema.sql`。

## 安全提示

`backend/.env` 已被 `.gitignore` 排除，请勿提交。对外部署前务必修改以下默认值：

| 配置项 | 当前默认 | 处理方式 |
|---|---|---|
| `ADMIN_PASSWORD` | `admin123`（仅本地演示） | 改为强密码 |
| `SECRET_KEY` | 示例占位符 | 替换为随机字符串 |
| `VOLCENGINE_ARK_API_KEY` / `TICKETMASTER_API_KEY` | 空 | 按需在 `.env` 中填写，勿写入源码 |

所有密钥均通过环境变量读取，代码中无硬编码凭据。

## 主要 API

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/users/register` | 注册用户 |
| GET  | `/api/concerts` | 演出列表（可按城市/类型/艺人筛选） |
| POST | `/api/ratings` | 显式评分（1~5） |
| POST | `/api/behaviors` | 隐式行为（click/favorite/buy） |
| GET  | `/api/recommend?user_id=&scene=&k=` | 多场景个性化推荐 |
| GET  | `/api/concerts/{id}/similar` | 相似演出 |
| POST | `/api/admin/retrain` | 重训推荐引擎 |
| GET  | `/api/admin/evaluate` | 离线评估指标 |
| GET  | `/api/admin/stats` | 线上统计（CTR/CVR 代理） |

详见 `docs/设计说明书.md`。
