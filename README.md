<div align="center">

<img src="docs/assets/banner.svg" alt="RetailInsight Data Agent Banner" width="100%" />

<br/><br/>

**面向电商运营分析的可控多轮对话式 Data Agent（ChatBI）**
*YAML 语义契约治理 · 受控 Text-to-DSL · SQLGlot AST 白名单 · DuckDB 分层数仓 · `Decimal(64)` 确定性对账 · Redis 分布式流控*

<p>
  <a href="#核心界面预览">核心界面预览</a> ·
  <a href="#系统架构与-agent-执行流程">系统架构</a> ·
  <a href="#核心能力与业务边界">业务覆盖</a> ·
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

> 完整交互录屏：涵盖引导首页 → 经营分析看板 → 自然语言取数 → 多轮上下文继承 → 两期贡献拆解与可视化 → `Decimal` 零误差对账与 SQL 证据 → Excel / PDF 一键导出。

<div align="center">
  <img src="docs/assets/demo.gif" alt="RetailInsight ChatBI 完整操作演示" width="100%" />
</div>

<details>
<summary><b>展开查看全部高清界面截图（7 张原图）</b></summary>

| 引导首页（业务范围与指标口径弹窗） | 经营分析看板（月度 KPI · 趋势 · 异动快捷归因） |
| :---: | :---: |
| <img src="docs/assets/01_landing.png" alt="引导首页" width="100%"/> | <img src="docs/assets/02_dashboard.png" alt="经营分析看板" width="100%"/> |

| 自然语言问数 + 执行步骤耗时 | 多轮追问（继承 2018-07 范围并切换 SP 州类目） |
| :---: | :---: |
| <img src="docs/assets/03_nl2dsl_query.png" alt="自然语言查询" width="100%"/> | <img src="docs/assets/04_multiturn_followup.png" alt="多轮追问" width="100%"/> |

| 两期对比与维度贡献拆解（环比卡片 + 正负变化柱状图 + 贡献明细） |
| :---: |
| <img src="docs/assets/05_attribution_chart.png" alt="两期贡献拆解与图表" width="100%"/> |

| 查询证据（口径 · 零误差对账 · 参数化 SQL 快照） | 报告交付（Excel 工作簿 / 中文排版 PDF 导出） |
| :---: | :---: |
| <img src="docs/assets/06_sql_evidence.png" alt="SQL 证据与对账" width="100%"/> | <img src="docs/assets/07_report_export.png" alt="Excel 与 PDF 导出" width="100%"/> |

</details>

---

## 系统架构与 Agent 执行流程

### 1. 系统整体架构

```mermaid
flowchart TB
    UI["Streamlit ChatBI 前端 (app/streamlit_app.py)"] --> API["FastAPI 网关 (api/application.py)"]

    subgraph Dist["分布式协调层 · 可选 RETAIL_REDIS_URL"]
        RL["Redis Lua 滑动窗口限流 · 429"]
        SLOCK["跨实例会话互斥锁 SET NX PX · 409"]
        SEM["Redis ZSET 全局并发信号量 · TTL 租约"]
    end

    API --> RL --> SLOCK --> SEM --> SESS["Sessions 异步调度器 (api/sessions.py)"]
    SESS --> LG["LangGraph 状态机 + SqliteSaver WAL (agent/workflow.py)"]

    subgraph Plan["双模式规划与执行门控"]
        GATE["CallGate · BoundedSemaphore + 守护线程超时门控"]
        LP["LocalChatPlanner · 本地规则基线"]
        MP["ProviderPlanner · OpenAI-compatible / Qwen"]
    end

    LG --> GATE
    GATE --> LP
    GATE --> MP
    LG -.->|"非交互短路径"| RET["检索模块 · BM25 + 可选 MiniLM / Chroma RRF"]

    subgraph Engine["受控查询与确定性交付"]
        COMP["参数化 SQL 编译 (query/compiler.py)"]
        AST["SQLGlot AST 节点白名单 (query/sql_validator.py)"]
        DDB["锁定只读 DuckDB ADS 视图 · Timer 中断 + 字节截断"]
        CALC["Decimal(64) 两期对比与全量对账 (analysis/service.py)"]
        OUT["Plotly 图表 · OpenPyXL · ReportLab PDF"]
    end

    LG --> COMP --> AST --> DDB --> CALC --> OUT
```

### 2. Agent 工作流与安全门禁流转

```mermaid
flowchart LR
    IN(["用户输入"]) --> P1["parse_request<br/>恢复 Checkpointer / 确认状态"]
    P1 --> P2["classify_task<br/>Intent 分类"]
    P2 --> P3["merge_context<br/>槽位校验 · 实体对齐 · 路由分发"]

    P3 -->|"short · 非交互"| R1["retrieve_context<br/>BM25 / RRF 召回"] --> Q1["build_query_plan"]
    P3 -->|"short · 交互"| Q1
    Q1 --> Q2["validate_plan<br/>编译 + AST 校验"] --> EX["CallGate 工具执行循环<br/>Query / Analyze / Chart / Report"]

    P3 -->|"multi"| T1["build_task_plan<br/>TaskPlan DAG"] --> T2["validate_task_plan<br/>依赖与粒度核验"] --> EX
    P3 -->|"definition"| D1["prepare_definition<br/>零 SQL 读取 YAML 口径"] --> EX
    P3 -->|"clarify / reset"| END(["compose_response<br/>写回检查点 · 返回结果/澄清"])

    EX -->|"Execution Failed 且 retry < max_repairs"| REP["repair_query"] --> EX
    EX --> END
```

---

## 核心能力与业务边界

底层基于公开 **Olist 巴西电商历史订单明细**（已送达订单下单时间覆盖 **`2016-09-15` 至 `2018-08-29`**，统一左闭右开 `[start, end)`，仅统计含商品明细行订单）：

| 主题分类 | 注册指标（`config/metrics/*.yaml`） | 支持维度与分析能力 |
| :--- | :--- | :--- |
| **销售规模** | `item_sales_amount`（商品销售额，不含运费）、`gross_gmv`（含运费成交额）、`sold_item_count`（已售商品件数） | 维度：`customer_state`、`seller_state`、`product_category`、`seller_id`、`order_month`（≤2 年）、`order_year`<br>支持两期对比 + 全量对账维度贡献拆解 |
| **订单与客户** | `completed_order_count`（已送达去重订单数）、`canceled_order_count`（取消订单数）、`completed_customer_count`（已送达去重买家数） | 订单数按 `order_id` 去重且支持 `customer_state` 贡献拆解；去重买家数支持全国或按买家州汇总，**禁止跨州加总或做贡献拆解** |
| **客单与履约** | `item_sales_aov`（商品销售客单价）、`freight_amount`（运费总额）、`freight_per_order`（单均运费）、`freight_ratio`（运费占比） | 运费总额支持 4 维度贡献拆解；客单价、单均运费、运费占比为**非可加比率指标，仅支持总体对比** |
| **明确拦截范围** | — | 支付方式/实付金额、净利率/毛利、库存周转、商品评分、送达时长、按单品 SKU 拆分、相对时间（如“上个月/今年”）、未来预测；贡献率仅作描述性拆解，**不宣称因果归因** |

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
