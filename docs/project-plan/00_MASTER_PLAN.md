# 00｜RetailInsight：智能数据分析 Agent 总体方案

> 本文描述目标架构，不代表所有功能已经实现。Phase 00–02 已完成；后续按 Phase 03–08 逐步实现。
> 核心原则：先保证数据与计算正确，再实现 Agent 编排，最后完善交互、评测和发布。

## 1. 项目定位

**RetailInsight 是面向零售业务的智能数据分析 Agent。**

它不只是把自然语言转换成 SQL，而是让业务人员用自然语言提出数据问题或分析目标，由一个 LangGraph Agent 在受控范围内规划任务、调用业务工具、分析结果并交付答案。

第一版采用 **单 Agent + 多个确定性工具**，不采用 Multi-Agent。

### 核心能力

| 层次 | 能力 | 主要实现 |
|---|---|---|
| 数据访问 | 自然语言查数、指标口径问答 | Schema RAG、指标语义层、NL2SQL、DuckDB |
| 智能分析 | 指标对比、多步骤查询、维度贡献拆解 | LangGraph、Tool Calling、Python/SQL |
| 结果交付 | 表格、图表、Excel/PDF 报告、证据展示 | FastAPI、Streamlit、Plotly、报告生成 |

### 典型任务

1. **事实查询**："2018 年 7 月各州商品销售额排名前五。"
2. **指标对比**："SP 州 7 月商品销售额相比 6 月变化多少？"
3. **连续追问**："只看 SP 州"、"再按商品类目拆分"。
4. **多步骤分析**："分析最近三个月销售额变化，找出贡献较大的地区和类目。"
5. **报告交付**："将上述分析整理成 Excel/PDF 报告。"
6. **口径问答**："商品销售额包含运费吗？订单数如何去重？"

分析结果是对 Olist 历史数据的描述性分析。维度贡献不代表因果关系。

## 2. 业务边界

### 数据边界

- 数据来源为公开 Olist 巴西电商历史数据，不代表真实企业生产数据。
- 第一版只使用数据契约中已加载并核验的表、指标和维度。
- 当前核心指标：`item_sales_amount`、`completed_order_count`、`item_sales_aov`。
- 当前核心维度：`customer_state`、`product_category`、`seller_id`。
- 指标和维度的可组合范围以 `config/metrics/`、`config/relationships.yaml` 及数据契约为准；不支持的组合必须澄清或明确拒绝。

### 不做

- 不做通用桌面控制、任意终端命令、任意 Python 代码执行或任意文件读写。
- 不做真实企业 ERP 接入、实时流处理、生产级财务核算、因果推断。
- 不做 LLM 训练/微调、分布式 PB 级系统或无限工具调用。
- 不为展示概念而堆 Multi-Agent、Redis、Kafka、Flink、Kubernetes 等组件。

## 3. 目标架构

```mermaid
flowchart TB
    U[业务用户 / Streamlit ChatBI] --> API[FastAPI]
    API --> G[LangGraph 单 Agent]
    G --> I[请求解析与多轮上下文]
    I --> R{任务路由}
    R -->|简单查数/口径问答| Q[查询工作流]
    R -->|多步骤分析| P[Task Planner]
    Q --> K[Schema / Metric Retriever]
    K --> QP[QueryPlan]
    QP --> PV[Plan Validator]
    PV --> C[Deterministic SQL Compiler]
    C --> SV[SQLGlot + 只读安全校验]
    SV --> EX[DuckDB Query Tool]
    P --> TV[TaskPlan Validator]
    TV --> TL[受限 Tool Loop]
    TL -->|query_data| EX
    TL -->|analyze_metric_change| AN[确定性分析工具]
    TL -->|create_chart| CH[图表规格生成]
    TL -->|export_report| RP[Excel/PDF 报告工具]
    EX --> DB[(DuckDB ADS Views)]
    K <--> KB[(YAML/Markdown/SQL + Chroma)]
    AN --> TL
    CH --> TL
    RP --> TL
    TL --> OUT[结果整理与证据]
    Q --> OUT
    OUT --> API
    G <--> CP[(SQLite Checkpointer)]
    G --> TR[脱敏 Trace / Token / Eval]
    CSV[Olist CSV] --> ETL[Python ETL]
    ETL --> DB
```

**关键约束：** 图中的节点不是多个独立 Agent。LLM 负责理解、分类、规划和自然语言表达；SQL 编译、安全校验、数值计算、图表规格和文件生成由确定性程序完成。

## 4. 两种执行路径

### A. 简单查询

适用于单指标、单时间范围、简单过滤/分组/排序。

`用户问题 → 解析 → 检索指标与 Schema → QueryPlan → 校验 → 编译 SQL → 只读执行 → 答案与证据`

不需要为简单问题启动复杂的多步骤规划。

### B. 多步骤分析

适用于跨时间对比、维度贡献拆解、组合多个查询或生成报告。

`用户目标 → TaskPlan → 校验计划 → 按序调用白名单工具 → 检查工具结果 → 必要时继续下一步 → 汇总交付`

第一版使用有限步骤的顺序执行，不实现任意代码执行、开放式循环或 Multi-Agent。

## 5. 工具边界

按阶段逐步注册工具：

| 工具 | 用途 | 实现阶段 |
|---|---|---|
| `retrieve_knowledge` | 检索指标、Schema、业务规则和 SQL 示例 | Phase 02 已具备检索基础，Phase 03 接入查询链路 |
| `query_data` | 接收结构化 QueryPlan，编译并执行只读 SQL | Phase 03 |
| `get_metric_definition` | 返回指标定义、单位、过滤条件和 caveats | Phase 03 |
| `analyze_metric_change` | 对比两期指标并进行允许的维度贡献拆解 | Phase 05 |
| `create_chart` | 将真实查询结果转换成受控图表规格 | Phase 06 |
| `export_report` | 将已验证结果导出到项目报告目录 | Phase 06 |

工具必须有 Pydantic 输入/输出 Schema、权限边界、超时和测试。Agent 只能调用注册表中启用的工具。不得将模型生成的代码直接执行。

## 6. 关键数据与计算规则

沿用 `11_DATASET_AND_DATA_CONTRACT.md`：

- `item_sales_amount`：`delivered` 商品行 `SUM(price)`，不含运费，按下单时间，币种语境 BRL。
- `completed_order_count`：同一口径下按 `order_id` 去重。
- `item_sales_aov`：商品销售额 / 已送达订单数；分母为 0 返回 null。
- 时间区间统一左闭右开 `[start, end)`。
- 维度缺失值保留为 `UNKNOWN`。
- 不得将 `order_items` 与 `order_payments` 明细直接 JOIN 后汇总商品金额。
- 跨类目或卖家的订单数不能简单相加；AOV 不能通过分组 AOV 求和/平均得到总 AOV。
- 维度贡献只在该指标和维度组合可加、维度覆盖完整且对账通过时计算。不得把统计贡献称为因果原因。

## 7. LangGraph State

至少包含：

- 会话：`session_id`、`request_id`、`user_message`、必要的结构化上下文摘要。
- 路由：`task_type`、`route`、`needs_clarification`。
- 查询：`metric_id`、`time_range`、`filters`、`dimensions`、`query_plan`、`compiled_sql`。
- 规划：`task_plan`、`current_step`、`tool_calls_used`、`step_results`。
- 证据：`retrieved_context_ids`、`query_evidence`、`analysis_evidence`。
- 结果：`analysis_result`、`chart_spec`、`artifacts`、`response`。
- 控制：`retry_count`、`error_category`、`status`。

只保存完成会话所需的结构化信息和摘要，不无限累积完整历史或大型查询结果。不同 session 必须隔离。

## 8. 安全与可靠性

- SQL 必须经过 QueryPlan 校验、SQLGlot AST 校验、表/字段白名单和参数化处理。
- DuckDB 使用只读连接，只暴露受控 ADS 视图。
- 设置单任务最大工具调用数、最大 SQL 次数、超时、最大结果行数和有限重试。
- Agent 不允许执行任意 shell、Python、文件系统或网络操作。
- `export_report` 只能写入项目指定的 `outputs/reports/`，文件名由程序生成；下载通过 artifact ID，不接受任意路径。
- 配置、额度、鉴权错误立即停止，不自动重试或切换收费模型。
- 不读取、打印或提交 `.env`；不记录 API Key、完整敏感 Prompt 或不必要的用户原文。
- 真实 LLM 调用和批量评测须先获得用户许可。

## 9. 交互原则

- 默认先展示结论，再展示表格/图表，最后提供可展开的 SQL、指标口径和来源证据。
- 显示“解析、规划、查询、分析、生成报告”等执行状态，不显示模型私有思维链。
- 简单问题走短路径；复杂问题显示任务步骤和完成状态。
- 条件缺失或语义歧义时先澄清，不擅自补默认条件。
- 结果必须能追溯到数据版本、指标定义、时间范围、过滤条件和实际查询。

## 10. 完成定义

陌生开发者在自备 API Key、手动准备公开 Olist CSV 的条件下，可以依据 README 安装、重建数仓和知识索引、启动 ChatBI 并运行测试。

最终 Demo 至少覆盖：

1. 单轮自然语言查数。
2. 排名/Top-N 和维度筛选。
3. 多轮追问及条件继承。
4. 两期指标对比。
5. 适用范围内的维度贡献拆解及对账。
6. 一个多步骤分析任务，展示真实工具调用过程。
7. 图表与 Excel/PDF 报告交付。
8. SQL、指标口径和数据来源证据。
9. 可复核的评测报告。

GitHub 发布必须经用户明确授权；当前阶段只做本地发布准备。
