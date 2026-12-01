# RetailInsight Data Agent

面向电商运营分析的可控多轮对话式 Data Agent（ChatBI）。基于 **YAML 业务语义契约、受控 Text-to-DSL、SQLGlot AST 白名单校验、DuckDB 分层数仓、LangGraph 状态机与 Redis 分布式流控** 构建，核心解决数据分析 Agent 中常见的**指标口径幻觉、多表 JOIN 粒度膨胀、裸写 SQL 安全风险与多实例并发失控**问题。

> **状态说明**：本仓库公开核心源码、语义配置、评测集、开发记录与可复现脚本；原始 Olist 数据集、本地数仓二进制及环境密钥按契约与许可协议保留在本地，不随仓库分发。

---

## 核心界面展示

### 1. 入口引导页与经营分析看板
| 引导首页（业务与指标口径入口） | 经营分析看板（月度 KPI · 趋势 · 异动快捷归因） |
| :---: | :---: |
| ![引导首页](docs/assets/01_landing.png) | ![经营看板](docs/assets/02_dashboard.png) |

### 2. 自然语言取数与多轮上下文继承
| 自然语言问数 + 执行步骤耗时 | 多轮追问（继承 2018-07 并切换 SP 州类目拆分） |
| :---: | :---: |
| ![自然语言查询](docs/assets/03_nl2dsl_query.png) | ![多轮追问](docs/assets/04_multiturn_followup.png) |

### 3. 两期对比与维度贡献拆解
![两期贡献拆解与正负变化图表](docs/assets/05_attribution_chart.png)

### 4. 参数化 SQL 证据、对账核验与报告导出
| 口径说明 · `Decimal` 零误差对账 · SQL 证据 | 一键导出 Excel 工作簿 / 中文排版 PDF 报告 |
| :---: | :---: |
| ![SQL证据与对账](docs/assets/06_sql_evidence.png) | ![Excel与PDF导出](docs/assets/07_report_export.png) |

---

## 核心功能与业务覆盖

项目以公开的 **Olist 巴西电商历史订单数据** 为载体（已送达订单下单时间覆盖 `2016-09-15` 至 `2018-08-29`，统一采用左闭右开日期区间 `[start, end)`，仅统计含商品明细行订单）：

| 业务板块 | 已实现能力 | 约束与安全边界 |
| :--- | :--- | :--- |
| **1. 多指标受控取数** | 覆盖 4 大主题 **10 项 YAML 注册指标**：<br>• **销售规模**：商品销售额（`item_sales_amount`，不含运费）、含运费成交额（`gross_gmv`）、已售商品件数（`sold_item_count`）<br>• **订单与买家**：已送达去重订单数（`completed_order_count`）、取消订单数（`canceled_order_count`）、已送达去重买家数（`completed_customer_count`）<br>• **客单与履约成本**：客单价（`item_sales_aov`）、运费总额（`freight_amount`）、单均运费（`freight_per_order`）、运费占比（`freight_ratio`） | 支持买家州（`customer_state`）、卖家州（`seller_state`）、商品类目（`product_category`，未知类目记为 `UNKNOWN`）、卖家（`seller_id`）及 `order_month` / `order_year` 分组；支持 `=` / `!=` / `IN`、`HAVING` 阈值、占比与 Top-N（≤500 行）；明确拦截支付方式、毛利、库存、评价、单品 SKU 拆分、相对时间（如“上个月”）及预测请求 |
| **2. 两期对比与贡献拆解** | 支持自然年、半年、季度、月、日及自定义区间两期对比；对可加性指标执行全量无 `limit` 分组并完成 `Decimal` 精度总值对账 | 不可加比率指标（客单价、单均运费、运费占比）及跨组去重买家数**禁止维度贡献拆解**；明确声明贡献率仅作描述性拆解，不宣称因果归因 |
| **3. 多轮上下文与确认** | 支持缺年单独补答、查询后增量修改时间/筛选/分组（`merge_query`）、取消部分或全部条件、显式“重新开始”重置会话 | `llm` 模式下对模糊表达生成候选 `QueryPlan`，需用户回复 `确认执行` 后方可触发只读 SQL |
| **4. 指标口径知识问答** | 直接依据 YAML 契约与业务规则文档解答口径定义、去重粒度、时间边界与防 JOIN 膨胀说明 | 零业务 SQL 执行 |
| **5. 看板、图表与导出** | 内置 `/dashboard` 首页月度经营概览；对话链路自动生成 Plotly 交互图表（柱状图/折线图/占比图）并支持 `.xlsx` / `.pdf` 导出 | 导出文件写入会话隔离目录（`O_NOFOLLOW` + `0o600`），下载接口执行会话 Token 鉴权并支持 TTL 自动清理 |

---

## 系统架构

```mermaid
flowchart TB
    UI["Streamlit ChatBI 前端 (app/streamlit_app.py)"] --> API["FastAPI 网关 (api/application.py)"]

    subgraph Dist["可选分布式治理层 (RETAIL_REDIS_URL)"]
        RL["Redis Lua 滑动窗口限流 (429 rate_limited)"]
        SEM["Redis ZSET 全局并发信号量 (TTL 租约防死锁)"]
        SLOCK["跨实例会话同步与互斥锁 (409 session_busy)"]
    end

    API --> RL --> SLOCK --> SEM --> SESS["Sessions 调度器 (api/sessions.py)"]
    SESS --> LG["LangGraph 状态机 + SqliteSaver 持久化 (agent/workflow.py)"]

    subgraph Planner["双模式规划与校验"]
        LP["LocalChatPlanner (本地规则基线)"]
        MP["ProviderPlanner (OpenAI-compatible / Qwen)"]
        GATE["CallGate (BoundedSemaphore + 守护线程超时门控)"]
    end

    LG --> GATE
    GATE --> LP
    GATE --> MP
    LG --> RET["语义检索 (BM25 + 可选 MiniLM/Chroma RRF)"]

    subgraph Engine["受控查询与确定性计算"]
        COMP["参数化 SQL 编译器 (query/compiler.py)"]
        AST["SQLGlot AST 节点白名单校验 (query/sql_validator.py)"]
        DDB["只读 DuckDB ADS 视图 (Timer 硬中断 + 字节上限)"]
        CALC["Decimal(64) 两期对比与全量对账 (analysis/calculation.py)"]
        DELIV["Plotly / OpenPyXL / ReportLab 交付"]
    end

    LG --> COMP --> AST --> DDB --> CALC --> DELIV
```

---

## 工程设计亮点

1. **受控 Text-to-DSL 与多道 SQL 防护（非裸写 SQL）**
   * 所有指标口径、默认状态过滤（如 `order_status = 'delivered'`）、时间字段与允许维度均声明在 [config/metrics/](config/metrics/) 的严格 Pydantic YAML 契约中。
   * 规划输出为结构化 `QueryPlan`，经 [plan_validator.py](src/retail_insight_agent/query/plan_validator.py) 与 [compiler.py](src/retail_insight_agent/query/compiler.py) 编译为纯位置参数（`?`）SQL，再经过 [sql_validator.py](src/retail_insight_agent/query/sql_validator.py) 做 **SQLGlot AST 节点白名单校验**（禁止多语句、子查询与未授权列；`customer_unique_id` 仅限特定去重计数使用）。
   * [executor.py](src/retail_insight_agent/query/executor.py) 以 `read_only=True` 打开锁定配置的 DuckDB 连接（禁外网与扩展加载、`128MB` 内存上限），查询前用 SQLGlot 反查视图定义 AST 防篡改、校验文件快照指纹，并通过 `threading.Timer(..., connection.interrupt)` 与流式结果字节阈值截断失控查询。

2. **确定性数字计算与跨工具快照绑定**
   * 两期对比与维度贡献拆解在 [analysis/service.py](src/retail_insight_agent/analysis/service.py) 与 [calculation.py](src/retail_insight_agent/analysis/calculation.py) 中使用 `Decimal(prec=64, ROUND_HALF_EVEN)` 执行，强制校验上下游 `snapshot_id`、视图来源、无 `limit` 全量分组与总值差额的容差对账；模型不参与数值估算。

3. **本地 `CallGate` 与 Redis 分布式限流协同**
   * 进程内通过 [CallGate](src/retail_insight_agent/agent/runtime.py) 串联 `BoundedSemaphore`、单调时钟 `deadline` 与带 `copy_context()` 的守护线程 `Queue`（信号量释放绑定在子线程 `finally` 中，防止超时后滞留线程导致本地并发超标）。
   * 多实例部署时配置 `RETAIL_REDIS_URL` 即启用 [distributed.py](src/retail_insight_agent/api/distributed.py)：基于 Redis 服务端 `TIME` + Lua 脚本实现原子滑动窗口限流、带过期租约自动回收的全局并发信号量及跨实例会话互斥锁，并配合 `fcntl.flock` + SQLite WAL 初始化解决多进程并发启动锁冲突。

4. **8 阶段评测流水线与事务型成本账本**
   * [business_score.py](src/retail_insight_agent/evaluation/business_score.py) 将评估拆解为 `intent → routing → planning → tools → sql_data → analysis → delivery → presentation` 八阶段断言，结合独立参数化参考 SQL 与 SHA-256 字节级开发/保留集隔离防泄露。
   * [pilot_ledger.py](src/retail_insight_agent/evaluation/pilot_ledger.py) 基于 SQLite `BEGIN IMMEDIATE` 排他事务实现调用前保守预扣、响应后按供应商实报 `usage` 核销的预算账本。

---

## 实测验证与评测数据

* **全量自动化测试**（[tests/](tests/)）：`pytest -q` **380 项全部通过**（覆盖 ETL 质量与全量对账、Schema RAG、SQL AST 安全边界、故障注入、API 会话隔离及 Redis 真实多实例并发）。
* **业务能力评测基线**（数据集 `retailinsight-business-v0.1.0`，见 [Phase 08-D 报告](docs/evidence/phase08d/pilot_execution_report.md) 与 [失败归因](docs/evidence/phase08d/failure_clusters.md)）：
  * **本地规则规划基线**：90 条开发集 **70 通过 / 16 失败 / 4 阻塞**（在 Pilot 抽样的 18 例 22 轮上为 **22/22**）。
  * **真实模型 Pilot（`qwen3.7-flash`，`max_repairs=0` 无重试，18 例 22 轮 / 72 次请求）**：严格冻结评分下双模式通过 **8/18 例（44.4%）**、**9/22 轮（40.9%）**；单查询基础取数与安全拒绝门禁工作正常，主要失败集中在 `TaskPlan` JSON 结构偏差（如 `time_range` 格式）、缺年澄清未补全与复杂多步导出链路（真实模型未开启自修正闭环，详细改进方案见 [next_iteration_plan.md](docs/evidence/phase08d/next_iteration_plan.md)）。
* **3 实例并发压测**（[benchmark_multi_instance.py](scripts/benchmark_multi_instance.py)，3 个独立 Uvicorn 进程 + 本地 Redis 8.12.0 + Olist 数仓，Redis 内存 `1.64M`）：

| 压测场景 | 集群设置 | 并发请求 | 实测结果 |
| :--- | :--- | :--- | :--- |
| **全局并发上限** | 3 实例，`global_max_concurrency=2` | 18 会话同时突发 | `2` 放行并全部完成，`16` 快速返回 `429 concurrency_limit`；Redis 峰值租约 `2/2`、泄漏 `0`；突发耗时 `16.87 ms`，HTTP **P50 = 9.57 ms / P95 = 14.16 ms** |
| **滑动窗口限流** | 3 实例，`10 req / 2s` | 第 1 波 25 并发；2.15s 后第 2 波 5 并发 | 第 1 波放行 `10` 个、拦截 `15` 个 `429 rate_limited`（均含 `Retry-After`）；第 2 波 `5/5` 恢复通过；HTTP **P50 = 28.43 ms / P95 = 33.73 ms** |
| **跨实例会话锁** | 3 实例共享会话 | 同 `session_id` 跨 3 实例发 9 并发 | `1` 个获锁完成，`8` 个返回 `409 session_busy`；完成后向另一实例发起追问准确继承上文时间范围 |

---

## 快速开始（本地复现）

### 1. 环境准备
需要 **Python 3.12+** 与 **uv**：

```bash
uv sync --locked
```

*(可选) 如需启用本地多语言向量检索（Sentence-Transformers + Chroma）：*

```bash
uv sync --locked --extra vector --extra embedding
```

### 2. 准备数据并构建本地数仓与索引

从 Kaggle 手动下载 [Olist Brazilian E-Commerce Dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)（至少包含 `orders`、`order_items`、`customers`、`products`、`sellers`、`product_category_name_translation` 六份 CSV，详见 [数据契约](docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md)），放入 `data/raw/olist/`：

```bash
# 1) 构建 ODS/DWD/ADS DuckDB 数仓并执行 ETL 对账（生成 data/warehouse/retailinsight.duckdb）
uv run --no-env-file python scripts/build_warehouse.py --raw-dir data/raw/olist

# 2) 安装受控 ADS 只读查询视图
uv run --no-env-file python scripts/install_query_views.py --database data/warehouse/retailinsight.duckdb

# 3) 构建本地语义知识索引（默认 BM25；若已准备本地模型快照可传 --model-dir 启用混合检索）
uv run --no-env-file python scripts/build_knowledge_index.py --query '2018年7月各州商品销售额排行'
```

*(提示：若暂未下载原始 CSV，可直接运行测试套件，测试会自动在临时目录生成合成 Olist 夹具并验证完整链路。)*

### 3. 启动前后端服务

在仓库根目录分别启动后端（`8000`）和前端（`8501`）：

```bash
# 终端 1：启动 FastAPI 后端（默认 RETAIL_PLANNER_MODE=local，不产生模型调用费用）
uv run --no-env-file uvicorn retail_insight_agent.api.main:app --host 127.0.0.1 --port 8000

# 终端 2：启动 Streamlit 前端
uv run --no-env-file streamlit run app/streamlit_app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false
```

浏览器访问 **http://127.0.0.1:8501**。

<details>
<summary>可选配置：启用 Redis 分布式限流 / 启用 Qwen 模型规划模式</summary>

* **启用 Redis 分布式协调**（参考 `.env.example`）：
  ```bash
  RETAIL_REDIS_URL=redis://127.0.0.1:6379/0 \
  RETAIL_RATE_LIMIT_REQUESTS=30 \
  RETAIL_RATE_LIMIT_WINDOW_SECONDS=10 \
  RETAIL_GLOBAL_MAX_CONCURRENCY=4 \
  uv run --no-env-file uvicorn retail_insight_agent.api.main:app --host 127.0.0.1 --port 8000
  ```
* **启用 LLM 模型规划模式**：需先配置 `.env.example` 中列出的 `LLM_*` 供应商凭证、批准域名/模型、计费单价与预算账本，再显式设置 `RETAIL_PLANNER_MODE=llm` 与 `RETAIL_LIVE_AUTHORIZED=1`（详见 [接入审计](docs/evidence/phase08c/integration_audit.md)）。

</details>

### 4. 运行测试与多实例压测

```bash
# 运行全量自动化回归测试
uv run --no-env-file pytest -q

# 运行 3 实例 Uvicorn + 本地 Redis 并发压测（需本机已安装 redis-server 与已完成建库）
uv run --no-env-file python scripts/benchmark_multi_instance.py --json
```

---

## 目录结构

```text
retail-insight-agent/
├── app/                     # Streamlit ChatBI 前端与静态样式/交互脚本
├── config/                  # YAML 指标口径契约与模型关联定义
├── knowledge/               # 业务规则文档与经 DuckDB 校验的 SQL 示例
├── src/retail_insight_agent/
│   ├── data/                # Olist ETL、质量检查（孤儿外键/重复键/金额对账）与 DuckDB 建库
│   ├── semantic/            # 元数据注册校验、Catalog 抽取、BM25 + Chroma RRF 检索
│   ├── query/               # QueryPlan 校验、参数化 SQL 编译、SQLGlot AST 白名单与只读沙箱
│   ├── analysis/            # 两期对比与 Decimal(64) 分组贡献全量对账
│   ├── agent/               # LangGraph 状态机、CallGate、参数溯源与人工确认门禁
│   ├── delivery/            # Plotly 图表、Excel/PDF 导出与安全文件存储
│   ├── api/                 # FastAPI 网关、会话管理、Redis 分布式协调与本地规则规划器
│   └── evaluation/          # 8 阶段评分器、参考 SQL 盲测与 PilotLedger 预算账本
├── evals/                   # 业务评测问题、验收契约与离线数据集
├── scripts/                 # 建库、建索引、离线评测与多实例并发压测入口
├── tests/                   # 380 项单元、集成、安全与并发测试
└── docs/                    # 数据字典、开发记录（phase01–08）与评测证据
```

---

## 许可协议与开源致谢

* **代码许可**：本项目源码采用 [MIT License](LICENSE) 开源。
* **数据集声明**：示例数仓基于 Kaggle 公开数据集 [Olist Brazilian E-Commerce](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)（**CC BY-NC-SA 4.0** 许可）。本仓库不分发原始数据集或派生的数据库二进制文件，请遵照原数据集许可自行下载使用。
* **主要开源依赖**：[DuckDB](https://duckdb.org/)、[LangGraph](https://github.com/langchain-ai/langgraph)、[FastAPI](https://fastapi.tiangolo.com/)、[Streamlit](https://streamlit.io/)、[SQLGlot](https://github.com/tobymao/sqlglot)、[Pydantic](https://docs.pydantic.dev/)、[Plotly](https://plotly.com/python/)、[Redis](https://redis.io/)、[Chroma](https://www.trychroma.com/)、[Sentence-Transformers](https://www.sbert.net/)。
