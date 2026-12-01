# Phase 04｜LangGraph 单 Agent、任务路由与 Tool Calling

## 目标

将 Phase 03 的查询能力封装为可调用工具，构建一个**单 Agent、多工具**的 LangGraph 工作流。

本阶段的核心不是多写一个 Chatbot，而是让 Agent 能判断任务类型、制定受约束的步骤计划，并在权限和预算范围内调用工具。

## 产品行为

### 路径 A：简单查询

适用于单指标、单时间范围、简单过滤/分组/排序。

`parse_request → merge_context → retrieve_context → build_query_plan → validate_plan → query_data → compose_response`

### 路径 B：多步骤任务

适用于需要多次查询或组合多个业务工具的任务。

`classify_task → build_task_plan → validate_task_plan → execute_next_tool → validate_tool_result → continue_or_finish → compose_response`

本阶段先完成可运行的任务规划与受限工具循环。`analyze_metric_change` 在 Phase 05 注册，`create_chart` 和 `export_report` 在 Phase 06 注册；未实现的工具不得用空函数或 Mock 冒充正式能力。

## 单 Agent 与工具边界

- 只实现一个 LangGraph Agent，不实现 Multi-Agent。
- Agent 只能调用注册表中已启用的工具。
- Phase 04 至少接入 `retrieve_knowledge`、`get_metric_definition`、`query_data`。
- `query_data` 只能接收结构化 QueryPlan，内部复用 Phase 03 的校验、编译和只读执行。
- 不允许模型直接执行 SQL、Python、Shell、任意文件读写或任意网络请求。
- 工具输入/输出均使用 Pydantic Schema，工具异常转成统一错误对象。

## TaskPlan

使用 Pydantic 定义，至少包含：

- `task_type`：`simple_query | comparison | attribution | report | definition | clarify`
- `goal`：用户目标摘要
- `steps`：有序步骤列表
- 每步包含 `step_id`、`tool_name`、`arguments`、`purpose`
- `expected_output`：预期交付内容

第一版按顺序执行，不实现复杂并行 DAG。TaskPlan Validator 必须检查：

- 工具名是否在当前注册表中启用。
- 参数是否符合对应工具 Schema。
- 步骤数是否超过上限。
- 是否存在空步骤、非法依赖或不可能完成的任务。
- 任务目标是否超出当前数据/指标/维度能力。
- 需要澄清时不执行工具。

## 执行控制

- 设置可配置的单任务最大工具调用数、最大 SQL 查询数、总超时和最大结果量。
- 初始建议：最多 6 个计划步骤、8 次工具调用、5 次 SQL 查询；单个可修复错误最多修复 1 次。实际值集中配置并写入测试。
- 不允许无界循环；每次工具返回后必须校验状态并决定继续、澄清或结束。
- 鉴权、额度、配置错误立即停止；语义不清晰时询问用户；空结果正常处理。
- 保留每一步的工具名、脱敏参数摘要、状态、耗时和结果引用，避免把大结果反复塞进 LLM 上下文。

## LangGraph State

至少包含：

`session_id`、`request_id`、`user_message`、`conversation_summary`、`intent`、`route`、`metric_id`、`time_range`、`filters`、`dimensions`、`retrieved_context_ids`、`query_plan`、`task_plan`、`current_step`、`tool_call_records`、`step_results`、`evidence`、`error_category`、`retry_count`、`status`、`response`。

按当前 LangGraph 版本官方文档接 SQLite Checkpointer，状态库放 `data/state/` 并忽略 Git。使用稳定 `thread_id`，不同 session 隔离。只保存必要的结构化条件和摘要，不无限保存完整聊天记录。

## 多轮规则

- “只看 SP”：只更新地区过滤，保留已明确的指标和时间。
- “时间改成 7 月”：只更新时间，保留其他明确条件。
- “再按类目拆分”：只增加类目维度。
- “重新开始”：清空旧业务上下文。
- 本轮明确条件优先于历史；继承可能改变含义时先澄清。

## 测试

使用 Mock LLM 和 fixture 工具，覆盖：

- 简单问题正确走查询短路径。
- 复杂问题生成多步骤 TaskPlan。
- 非法工具名、非法参数、超步骤数被拒绝。
- 工具成功、空结果、工具异常、超时和有限重试。
- 多步骤按序执行并正确保存中间结果。
- 多轮条件继承、覆盖、清空和 session 隔离。
- SQLite checkpoint 恢复。
- 任务预算耗尽后安全停止。
- 未启用的 Phase 05/06 工具不会被调用。

## 验收演示

1. “查询 2018 年 7 月商品销售额排名前五。”——走简单查询路径。
2. “分别查询 2018 年 6 月和 7 月 SP 州的商品销售额。”——生成并执行多个查询步骤，保留每一步证据。
3. “只看 SP 州，再按商品类目拆分。”——验证多轮状态继承。

## Codex 任务

只实现 Phase 04。先检查 Phase 03 的工具接口和现有代码，再画出 State、节点、边和路由条件。实现单 Agent、TaskPlan 校验、受限 Tool Loop 和 SQLite Checkpoint。不要做 Multi-Agent、任意代码执行、图表导出或未实现的分析工具。真实千问 API 不需要重测；开发测试使用 Mock LLM。
