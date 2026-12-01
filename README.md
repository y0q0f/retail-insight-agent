<div align="center">

<img src="docs/assets/banner.svg" alt="RetailInsight Data Agent Banner" width="100%" />

<br/>

<p>
  <a href="#核心界面预览">核心界面预览</a> ·
  <a href="#核心业务与指标体系">核心业务与指标</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#目录结构">目录结构</a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+"/>
  <img src="https://img.shields.io/badge/LangGraph-1.2+-1C3C3C?style=flat-square&logo=langchain&logoColor=white" alt="LangGraph"/>
  <img src="https://img.shields.io/badge/FastAPI-0.165+-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Streamlit-1.67+-FF4B4B?style=flat-square&logo=streamlit&logoColor=white" alt="Streamlit"/>
  <img src="https://img.shields.io/badge/DuckDB-2.0+-FFF000?style=flat-square&logo=duckdb&logoColor=black" alt="DuckDB"/>
  <img src="https://img.shields.io/badge/SQLGlot-AST%20Guard-2563EB?style=flat-square" alt="SQLGlot AST"/>
  <img src="https://img.shields.io/badge/Redis-Lua%20RateLimit-DC382D?style=flat-square&logo=redis&logoColor=white" alt="Redis"/>
  <img src="https://img.shields.io/badge/Tests-380%20passed-10B981?style=flat-square" alt="380 Tests Passed"/>
  <img src="https://img.shields.io/badge/License-MIT-6366F1?style=flat-square" alt="MIT License"/>
</p>

</div>

---

## 核心界面预览

> 从首页和经营看板，到自然语言查询、多轮追问、销售贡献分析及图表展示，最后演示 SQL 查询结果核对和 Excel/PDF 报告导出。

<div align="center">
  <img src="docs/assets/demo.gif" alt="RetailInsight ChatBI 完整操作演示" width="100%" />
</div>

<details>
<summary><b>展开查看全部高清界面截图（12 张原图）</b></summary>

| 引导首页（业务范围与指标口径弹窗） | 经营分析看板（月度 KPI · 趋势 · 异动快捷归因） |
| :---: | :---: |
| <img src="docs/assets/01_landing.png" alt="引导首页" width="100%"/> | <img src="docs/assets/02_dashboard.png" alt="经营分析看板" width="100%"/> |

| 自然语言问数（2018-07 各州商品销售额） | 多轮追问（继承 2018-07 并切换 SP 州类目） |
| :---: | :---: |
| <img src="docs/assets/03_nl2dsl_query.png" alt="自然语言查询" width="100%"/> | <img src="docs/assets/04_multiturn_followup.png" alt="多轮追问" width="100%"/> |

| 两期贡献拆解（SP 州 6 月 vs 7 月类目拆解） | 指标切换（2018-07 各州单均运费分布） |
| :---: | :---: |
| <img src="docs/assets/05_attribution_chart.png" alt="两期贡献拆解与图表" width="100%"/> | <img src="docs/assets/06_freight_metric.png" alt="单均运费查询" width="100%"/> |

| 阈值筛选（2018-07 销售额超过 50,000 BRL 的州） | 占比分析（2018-07 前五名类目集中度分析） |
| :---: | :---: |
| <img src="docs/assets/07_threshold_filter.png" alt="阈值筛选" width="100%"/> | <img src="docs/assets/08_share_analysis.png" alt="占比分析" width="100%"/> |

| 同比分析（2017-07 vs 2018-07 商品销售额对比） | 趋势分析（2018 年各月商品销售额折线图） |
| :---: | :---: |
| <img src="docs/assets/09_yoy_comparison.png" alt="同比分析" width="100%"/> | <img src="docs/assets/10_trend_line.png" alt="月度趋势折线图" width="100%"/> |

| SQL 查询结果核对（指标口径与参数化 SQL 快照） | 报告交付（Excel 工作簿与 PDF 报告导出） |
| :---: | :---: |
| <img src="docs/assets/11_sql_evidence.png" alt="SQL 查询结果核对" width="100%"/> | <img src="docs/assets/12_report_export.png" alt="Excel 与 PDF 报告导出" width="100%"/> |

</details>

---

## 核心业务与指标体系

底层基于公开 **Olist 巴西电商历史订单明细**（下单时间覆盖 **`2016-09-15` 至 `2018-08-29`**，统一左闭右开 `[start, end)`，仅统计含商品明细行订单），覆盖 **四大业务类别、10 项注册指标**：

| 业务类别 | 指标 | 计算口径 |
| :--- | :--- | :--- |
| **商品销售** | 商品销售额 `item_sales_amount`<br>含运费成交额 `gross_gmv`<br>商品件数 `sold_item_count` | 统计已送达订单。商品销售额按商品价格汇总，不含运费；含运费成交额为商品价格与运费之和；商品件数按订单商品明细行统计。 |
| **订单与客户** | 已送达订单数 `completed_order_count`<br>取消订单数 `canceled_order_count`<br>买家数 `completed_customer_count` | 订单数按订单 ID 去重；买家数按买家唯一 ID 去重。 |
| **客单价** | 商品销售客单价 `item_sales_aov` | 商品销售额除以已送达订单数。 |
| **履约运费** | 运费总额 `freight_amount`<br>单均运费 `freight_per_order`<br>运费占比 `freight_ratio` | 运费总额为运费汇总；单均运费为运费总额除以已送达订单数；运费占比为运费总额占含运费成交额的比例。 |

### 支持的分析场景

| 分析类型 | 支持能力 |
| :--- | :--- |
| **基础数据查询** | 支持按时间、地区、商品类目及卖家等维度查询销售额、订单数、买家数、商品件数和运费等指标。 |
| **多维度分析** | 支持多维分组、条件筛选、多值筛选、排除筛选及 Top-N 排名，可按指定条件查看不同业务维度的数据表现。 |
| **指标分析** | 支持商品销售额、含运费成交额、客单价、订单量及运费等指标切换，以及阈值筛选和销售占比分析。 |
| **时间对比分析** | 支持同比、环比、年度波动分析及月度趋势分析，观察不同时间段的业务变化。 |
| **业务贡献分析** | 支持对不同地区、商品类目及卖家的指标变化进行贡献拆解，并通过汇总对账核验计算结果。 |
| **业务知识问答** | 支持查询指标定义、统计口径及业务规则，帮助用户理解指标含义和计算方式。 |
| **综合分析与报告** | 支持组合查询、指标对比、贡献拆解和图表生成，并提供 Excel/PDF 分析结果导出。 |
| **查询交互与安全控制** | 支持多轮对话、查询条件继承、缺失条件追问及不支持指标的安全拒绝，减少错误查询。 |

---

## 快速开始

### 1. 安装依赖（Python 3.12+ / uv）

```bash
uv sync --locked

# 可选：启用本地多语言向量检索（Sentence-Transformers + Chroma）
uv sync --locked --extra vector --extra embedding
```

### 2. 准备数据并构建数仓与知识索引

从 Kaggle 手动下载 [Olist Brazilian E-Commerce Dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)（所需 6 份 CSV 清单见 [数据契约](docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md)）放入 `data/raw/olist/`：

```bash
# 构建 ODS / DWD / ADS DuckDB 数仓并执行质量对账
uv run --no-env-file python scripts/build_warehouse.py --raw-dir data/raw/olist

# 安装受控 ADS 只读查询视图
uv run --no-env-file python scripts/install_query_views.py --database data/warehouse/retailinsight.duckdb

# 构建本地知识索引（默认 BM25；传 --model-dir 可启用本地向量混合检索）
uv run --no-env-file python scripts/build_knowledge_index.py --query '2018年7月各州商品销售额排行'
```

*(若暂不下载原始 CSV，可直接运行 `uv run --no-env-file pytest -q`，测试会在临时目录自动生成合成夹具跑通全链路。)*

### 3. 启动本地 ChatBI 服务

```bash
# 终端 1：启动 FastAPI 后端（默认 RETAIL_PLANNER_MODE=local，无模型费用）
uv run --no-env-file uvicorn retail_insight_agent.api.main:app --host 127.0.0.1 --port 8000

# 终端 2：启动 Streamlit 前端
uv run --no-env-file streamlit run app/streamlit_app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false
```

打开浏览器访问 **http://127.0.0.1:8501**。

<details>
<summary><b>可选配置：启用 Redis 分布式限流 / Qwen LLM 规划模式</b></summary>

* **启用 Redis 分布式协调**（参考 `.env.example`）：
  ```bash
  RETAIL_REDIS_URL=redis://127.0.0.1:6379/0 \
  RETAIL_RATE_LIMIT_REQUESTS=30 \
  RETAIL_RATE_LIMIT_WINDOW_SECONDS=10 \
  RETAIL_GLOBAL_MAX_CONCURRENCY=4 \
  uv run --no-env-file uvicorn retail_insight_agent.api.main:app --host 127.0.0.1 --port 8000
  ```
* **启用 Qwen 模型规划模式**：需按 [.env.example](.env.example) 配置供应商凭证、批准域名/模型、单价与预算账本，并显式设置 `RETAIL_PLANNER_MODE=llm` 与 `RETAIL_LIVE_AUTHORIZED=1`（详见 [接入审计](docs/evidence/phase08c/integration_audit.md)）。

</details>

### 4. 运行测试与多实例压测

```bash
# 运行 380 项全量回归测试
uv run --no-env-file pytest -q

# 运行 3 实例 Uvicorn + 本地 Redis 并发压测（需本机已安装 redis-server 与已完成建库）
uv run --no-env-file python scripts/benchmark_multi_instance.py --json
```

---

## 目录结构

```text
retail-insight-agent/
├── app/                     # Streamlit ChatBI 前端、样式与明细排序脚本
├── config/                  # YAML 指标口径契约与模型关联关系
├── knowledge/               # 业务口径规则与已验证 SQL 示例
├── src/retail_insight_agent/
│   ├── data/                # Olist ETL、外键/主键质量检验与 DuckDB 分层建库
│   ├── semantic/            # 元数据契约校验、Catalog 抽取、BM25 + Chroma RRF 检索
│   ├── query/               # QueryPlan 校验、参数化编译、SQLGlot AST 白名单与只读沙箱
│   ├── analysis/            # 两期对比与 Decimal(64) 分组贡献全量对账
│   ├── agent/               # LangGraph 状态机、CallGate、参数溯源与确认门禁
│   ├── delivery/            # Plotly 图表、Excel / PDF 报告导出与隔离存储
│   ├── api/                 # FastAPI 网关、会话管理、Redis 分布式协调与本地规则规划器
│   └── evaluation/          # 8 阶段评分器、参考 SQL 盲测与 PilotLedger 预算账本
├── evals/                   # 业务评测题集、验收契约与参考规则
├── scripts/                 # 建库、建索引、离线/Pilot 评测与 3 实例压测脚本
├── tests/                   # 380 项单元、集成、安全边界与并发测试
└── docs/                    # 数据字典、Phase 01–08 开发/评测证据与界面截图
```

---

## 开源协议与数据声明

* **代码许可**：本项目源码基于 [MIT License](LICENSE) 开源。
* **数据集声明**：示例数仓采用 Kaggle 公开数据集 [Olist Brazilian E-Commerce](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)（**CC BY-NC-SA 4.0** 许可）。本仓库不分发任何原始数据集或派生数据库文件，请遵照原数据集许可自行下载。
* **核心开源依赖**：DuckDB · LangGraph · FastAPI · Streamlit · SQLGlot · Pydantic · Plotly · Redis · Chroma · Sentence-Transformers
