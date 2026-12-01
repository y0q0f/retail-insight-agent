# Phase 03｜NL2SQL 查询工具与安全执行

## 目标

将 Phase 02 的指标语义层和 Hybrid Retrieval 接入查询链路，实现可被 Agent 调用的 `query_data` 工具。

本阶段交付的是**可靠的数据访问能力**，不是完整 Agent。任务路由、多步骤规划放在 Phase 04。

## 核心流程

`用户问题 → 检索指标/Schema → QueryPlan(JSON) → Plan Validator → SQL Compiler → SQLGlot Validator → 只读 DuckDB → 结构化结果`

LLM 只能生成受约束的 QueryPlan，不得直接决定任意表、字段、JOIN 或执行任意 SQL。

## QueryPlan

使用 Pydantic 定义，至少包含：

- `metric_id`
- `dimensions`
- `time_range: {start, end}`
- `filters: [{field, operator, value}]`
- `order_by`
- `limit`
- `clarification_question`（可选）

如当前实现需要，可保留 `comparison` 等扩展字段，但本阶段不实现完整贡献分析。

### Plan Validator

- 指标、维度、过滤字段必须存在于语义注册表。
- 维度组合必须在指标配置允许范围内。
- operator 必须属于字段允许集合，值类型必须匹配。
- 日期合法且 `start < end`，统一左闭右开。
- limit 不超过配置上限。
- 缺少必要条件或存在歧义时返回澄清，不得擅自猜测。
- 禁止模型自创指标、字段和 JOIN 路径。

## SQL Compiler 与安全

- SQL 由指标注册表中的固定表达式、关联路径和字段白名单编译。
- 用户值使用参数化查询；表名和字段名只能来自白名单。
- SQLGlot 使用 DuckDB dialect 解析。
- 仅允许单条只读 SELECT/CTE；拒绝 DDL/DML、COPY、ATTACH、DETACH、INSTALL、LOAD、PRAGMA、SET 等。
- 拒绝未知表/字段、外部文件或网络读取函数、不允许的 table function 和无约束 `SELECT *`。
- DuckDB 使用 `read_only=True`，只暴露核准 ADS 视图。
- 设置查询超时、最大返回行数和结果大小限制。
- AST 校验不是唯一安全边界，必须与只读连接、白名单和运行资源限制组合。

## 工具接口

实现稳定的服务层接口，供 Phase 04 注册为工具：

### `query_data`

输入：经过 Pydantic 校验的 QueryPlan。

输出至少包含：

- `columns`、`rows`、`row_count`
- `metric_id`、指标定义摘要、单位
- 时间范围、过滤条件、分组维度
- `executed_sql`、参数摘要、来源 ADS 视图
- `elapsed_ms`、数据版本或数仓快照标识
- `status`、结构化错误类别

### `get_metric_definition`

输入：`metric_id`。

输出：指标名称、定义、单位、默认过滤、允许维度、注意事项和来源路径。

不要把 API Key、完整 Prompt 或敏感配置放入工具输出和日志。

## 错误类别

至少区分：计划解析失败、未知指标、未知维度、非法过滤、语义歧义、SQL 校验失败、执行失败、超时、空结果、资源限制。

SQL 方言/列名等可修复错误最多允许一次受限修复；配置、额度和鉴权错误立即停止。

## 测试

使用 fixture DuckDB 和 Mock LLM，不调用真实千问 API。

覆盖：

- 单指标聚合、分组、排序和 Top-N。
- 日期左闭右开边界。
- 合法/非法指标、维度和过滤。
- 注入字符串、多语句、DROP、COPY、ATTACH、read_csv_auto 等危险输入。
- 未授权表、未知字段、`SELECT *`、超大 limit。
- 空结果、NULL、超时和数据库只读行为。
- QueryPlan 与人工核验 SQL 的结果一致。

## 验收

- 至少 20 条人工问题生成合法 QueryPlan 并执行。
- 结果与人工核验 SQL/预期值一致；失败案例必须保留。
- 工具返回结构化结果和可审计证据。
- `query_data` 可由独立 Python 测试直接调用，不依赖 UI。
- 所有测试离线运行；不以 Mock 结果冒充真实 Olist 结果。

## Codex 任务

只实现 Phase 03。先核对 Phase 02 的真实 YAML、Schema、索引和 DuckDB 对象，再设计 QueryPlan。优先实现确定性 SQL Compiler、安全校验和 `query_data` 服务接口。不要提前开发 LangGraph Task Planner、贡献分析、ChatBI 或报告导出。
