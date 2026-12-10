# 演唱会门票个性化推荐系统

![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-REST%20API-009485?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue.js-3.x-4FC08D?logo=vuedotjs&logoColor=white)

基于 **ItemCF + UserCF + 内容过滤** 的演唱会门票个性化推荐系统。后端 Python FastAPI 负责算法与推荐服务，前端 Vue3 承载用户端与管理端。

> 演出数据来自公开票务平台；用户行为为固定种子的可复现模拟数据（票务平台日志不对外公开）。详见[数据说明](#数据说明)。

## 一眼看懂

| 维度 | 内容 |
|---|---|
| **解决什么** | 演出数量多、口味差异大，热门榜单无法覆盖长尾。系统用协同过滤从行为共现中学口味，并按城市、预算、时间做个性化筛选。 |
| **核心算法** | ItemCF 主召回（0.75）+ UserCF 辅助召回（0.10）+ 内容过滤冷启动兜底（0.15），各路归一后加权融合。 |
| **工程能力** | 多源抓取与六层去重、偏好硬/软约束、MMR 多样性重排、曝光去重、可解释归因、负反馈即时补位。 |
| **系统形态** | Web 用户端（推荐 / 浏览 / 搜索 / 画像 / 订单）+ 管理端（权重配置 / 数据同步 / 离线评估 / 算法实验室）。 |
| **评估方式** | 按时间留出 20%~40% 五档取均值，P@10 / R@10 / NDCG@10 / RMSE / 覆盖率 / 多样性。 |

## 技术栈

| 层次 | 技术选型 |
|---|---|
| 数据采集 | Requests + BeautifulSoup，多源抓取、六层去重、脏链接修复 |
| 后端服务 | Python 3.13、FastAPI、SQLAlchemy、Pydantic |
| 推荐算法 | ItemCF（IUF / 热门惩罚 / 邻居截断）、UserCF（IIF）、TF-IDF 内容召回、MMR 重排、ε-greedy 探索 |
| 数据存储 | SQLite（默认，开箱即跑）/ MySQL（可选，docker-compose 已备好） |
| 前端 | Vue 3、Vite、原生 CSS |
| 评估 | 离线评估模块，时间留出协议，固定随机种子 20261110 |

## 系统架构

```mermaid
flowchart TB
    subgraph DATA["数据层"]
        A1["多源票务抓取"] --> A2["六层去重与清洗"]
        A3["模拟行为生成器"] --> A4["用户—演出交互矩阵"]
        A2 --> DB["SQLite / MySQL 持久化"]
        DB --> A4
    end

    subgraph ALGO["算法层"]
        B1["ItemCF 主召回"]
        B2["UserCF 辅助召回"]
        B3["内容过滤 冷启动兜底"]
        B1 --> F["加权融合<br/>0.75 / 0.10 / 0.15"]
        B2 --> F
        B3 --> F
        F --> R["MMR 重排 · 曝光去重<br/>归因解释 · epsilon-greedy 探索"]
    end

    subgraph SERV["服务层"]
        C1["FastAPI：推荐 / 搜索 / 画像 / 订单"]
        C2["管理端：权重配置 / 数据同步 / 离线评估"]
    end

    subgraph UI["展示层"]
        D1["首页推荐"]
        D2["全部演出 · 城市筛选"]
        D3["口味画像"]
        D4["管理后台 · 算法实验室"]
    end

    A4 --> B1
    A4 --> B2
    DB --> B3
    R --> C1
    C1 --> D1
    C1 --> D2
    C1 --> D3
    C2 --> D4
```

推荐不是一次性输出，而是一条会自我修正的闭环：

```mermaid
flowchart LR
    A["用户行为<br/>点击 / 收藏 / 评分 / 下单"] --> B["画像与偏好更新"]
    B --> C["三路召回"]
    C --> D["融合与重排"]
    D --> E["推荐展示 + 理由"]
    E --> A
    E --> F["曝光与负反馈日志"]
    F --> B
```

## 功能截图

> 以下是**占位示意图**，不是真实界面。`docs/screenshots/` 下的文件与此处同名，用真实截图直接覆盖即可，README 无需改动。

| 首页 · 为你推荐 | 城市筛选 · 附近城市 |
| :---: | :---: |
| ![首页推荐](docs/screenshots/01-home-recommend.png) | ![城市筛选](docs/screenshots/02-city-filter.png) |
| 偏好引导 · 六项小问 | 管理端 · 算法配置 |
| ![偏好引导](docs/screenshots/03-preference-guide.png) | ![管理端](docs/screenshots/04-admin-console.png) |
| 算法实验室 · 三路召回 | |
| ![算法实验室](docs/screenshots/05-algo-lab.png) | |

## 算法效果

五档时间留出（20%~40%）平均，K=10；完整协议与复现命令见 [`docs/协同过滤算法设计与评估.md`](docs/协同过滤算法设计与评估.md)。

| 策略 | NDCG@10 | P@10 | 说明 |
|---|---:|---:|---|
| 热门基线（无个性化） | 0.0355 | 0.0266 | 对照组 |
| ItemCF-改进 | 0.0970 | 0.0647 | 主算法 |
| UserCF | 0.0904 | 0.0607 | 辅助召回 |
| 内容过滤 | 0.0539 | 0.0334 | 冷启动兜底 |
| **三路混合（本系统）** | **0.1050** | **0.0658** | 最终方案 |

结论：协同过滤约为热门基线的 2.7 倍，三路混合比单用 ItemCF 再高约 8%。增益主要来自「用不用协同过滤」，单项超参微调只有约 3% 的温和改进。

## 数据说明

- **演出数据**：由 `scripts/import_real_concerts.py` 从公开票务站点抓取，经多源去重与脏链接修复。仓库不含抓取结果，按下方「素材准备」重新生成。
- **用户行为**：票务平台不公开用户日志，`scripts/regen_behaviors.py` 以固定种子 20261110 生成可复现的模拟行为，内含城市/品类/艺人偏好与潜在口味簇，用于离线评估与冷启动演示。
- 因此以上指标是**离线可复现实验结果**，不代表线上真实 CTR。

## 核心特性

- **混合推荐算法**（本项目重点）
  - 协同过滤：ItemCF（基于物品，主线）+ UserCF（基于用户，辅助召回）
  - 内容过滤：基于演出标签（艺人/城市/类型/票价档）的特征向量与用户画像
  - **加权融合**：每路先 min-max 归一化，再按 0.75 / 0.10 / 0.15 求和；权重可在管理端调节
- **多场景推荐**
  - 首页「为你推荐」（带推荐理由、契合度环、不感兴趣反馈）
  - 演出详情页「相似演出」
  - 城市模式：本城演出播完后自动接附近城市（按经纬度算距离）
  - 冷启动兜底（新用户：热门 + 同城）
- **交互式偏好引导**：预算、城市、时间为硬约束；歌手、风格、歌名为软加权
- **检索**：TF-IDF 语义搜索与精确匹配两级并存，支持历史搜索
- **可解释**：融合分拆回三路贡献，生成不含术语的自然语言理由
- **离线评估**：Precision@K / Recall@K / NDCG@K、RMSE / MAE、覆盖率 / 多样性 / 新颖性
- **线上指标**：CTR / CVR 代理（基于行为日志统计）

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
│   ├── scripts/             # 建库 / 重训 / 数据导入 / 行为生成
│   ├── schema.sql           # 建表语句
│   └── requirements.txt
├── frontend/                # Vue3 前端（Vite）
│   ├── src/views/           # 首页 / 浏览 / 热门 / 画像 / 管理
│   └── src/components/      # 演出卡片 / 城市选择 / 偏好引导
├── docs/                    # 设计说明书 / 部署指南 / 评估报告 / 截图位
├── tools/                   # 数据清理与权重扫描脚本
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
> 也可直接双击项目根目录的 `start_all.bat`：后端会在 8000 端口同时托管前端构建产物，无需启动 5173。

## 素材准备

本仓库**不包含图片素材**，原因有二：体积过大（海报共 1888 张、约 245 MB），且素材抓取自第三方票务平台，公开分发存在版权风险。

| 目录 | 内容 | 是否入仓 |
|---|---|---|
| `frontend/public/posters/` | 演出海报与品类氛围图 | 否 |
| `backend/assets/plates/` | 风格化底版 17 张 | 否 |
| `docs/screenshots/` | README 截图位（占位图） | 是，可直接覆盖 |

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
|---|---|---|
| POST | `/api/users/register` | 注册用户 |
| GET | `/api/concerts` | 演出列表（可按城市/类型/艺人筛选） |
| GET | `/api/concerts/cities` | 有在售演出的城市列表 |
| GET | `/api/concerts/city-feed` | 本城演出 + 附近城市热门演出 |
| POST | `/api/ratings` | 显式评分（1~5） |
| POST | `/api/behaviors` | 隐式行为（click/favorite/buy） |
| GET | `/api/recommend?user_id=&scene=&k=` | 多场景个性化推荐 |
| GET | `/api/concerts/{id}/similar` | 相似演出 |
| POST | `/api/admin/retrain` | 重训推荐引擎 |
| GET | `/api/admin/evaluate` | 离线评估指标 |
| GET | `/api/admin/stats` | 线上统计（CTR/CVR 代理） |

详见 `docs/设计说明书.md` 与 `docs/系统页面与模块说明.md`。
