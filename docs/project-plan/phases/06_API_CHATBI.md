# Phase 06｜FastAPI、Streamlit ChatBI 与结果交付

## 目标

将 LangGraph Agent 封装成可在浏览器使用的 ChatBI。用户能够自然语言提问、查看 Agent 执行状态、查看数据证据，并按需下载分析报告。

前端只调用后端 API，不直接连接 DuckDB、ChromaDB 或 LLM。

## 架构

`Streamlit → FastAPI → LangGraph Agent → Semantic/RAG + Query/Analytics/Chart/Report Tools → DuckDB`

## FastAPI 接口

至少实现：

- `GET /health`
- `POST /sessions`
- `POST /chat`
- `GET /sessions/{session_id}/history`
- `GET /artifacts/{artifact_id}`（下载报告）
- `DELETE /sessions/{session_id}`（可选）

`POST /chat` 输入 `session_id + message`。响应使用 Pydantic，至少包含：

- `status`：`completed | needs_clarification | running | failed`
- `answer`、`summary`
- `table`：columns + rows
- `chart`：受控图表类型和真实数据
- `evidence`：指标、定义、时间、filters、SQL、来源视图、行数、耗时、数据版本
- `task_progress`：可展示的步骤名称、状态和耗时，不包含模型私有思维链
- `artifacts`：artifact_id、文件名、格式和下载地址
- `request_id`

错误返回稳定错误码，不向前端泄露 traceback、Key、绝对路径或内部配置。

## ChatBI 界面

采用对话区 + 结果/证据区：

- **对话区**：用户输入、Agent 回复、多轮追问。
- **执行状态**：解析、规划、查询、分析、生成图表/报告等阶段状态。
- **结果区**：结论、数据表格、Plotly 图表。
- **证据区**：指标口径、过滤条件、时间范围、实际 SQL、来源视图、数据版本和耗时。
- **报告区**：显示已生成的 Excel/PDF 文件并提供下载。
- **追问建议**：按类目拆分、修改月份、查看 SQL、生成报告等。

默认先展示答案，再允许展开证据。不要显示模型内部思维链。

## 图表工具

注册受控的 `create_chart` 工具或确定性图表规格生成服务：

- 只接受后端真实查询结果或分析结果。
- 仅支持明确允许的图表类型，例如折线图、柱状图。
- 图表字段必须来自结果列，不允许模型编造数据点。
- 返回结构化 chart spec，由 Streamlit 使用 Plotly 渲染。
- 空数据、字段类型不适合或类别过多时，返回说明或使用表格，不强行绘图。

## 报告导出工具

注册 `export_report`，第一版支持 Excel 和 PDF：

- 输入为已经校验的分析结果、表格、图表规格和证据。
- Excel 至少包含摘要、明细/分组结果、指标口径和查询条件。
- PDF 至少包含分析摘要、关键指标、图表或表格、口径说明和数据来源。
- 数字、排名和贡献值必须来自结构化结果；LLM 不能自行编造或重新计算。
- 文件只能写入项目内 `outputs/reports/`；文件名由程序生成，防止路径穿越和覆盖任意文件。
- API 只根据 `artifact_id` 下载文件，不接受用户传入任意本地路径。
- 大文件大小、保留时间和清理策略集中配置；生成失败时不返回虚假下载链接。

依赖先检查现有环境，再按需添加；使用 `uv add` 更新 `pyproject.toml` 和 `uv.lock`。

## 测试

- FastAPI TestClient：健康检查、创建会话、简单问数、澄清、失败响应、历史查询和 session 隔离。
- Agent API 使用 Mock，不调用真实千问 API。
- 图表只使用后端返回数据；验证空数据和不支持字段。
- Excel/PDF 文件可打开，内容与输入结构化结果一致。
- artifact ID 有效性、越权/不存在文件、路径穿越和下载错误。
- UI 无法连接 API 时给出明确提示。
- 前端不直接访问数据库或 LLM。

## 验收演示

完成一次浏览器端闭环：

1. 查询某月各州销售额。
2. 追问某州的类目拆分。
3. 对比两个时间段并查看贡献分析。
4. 展示执行步骤、图表和 SQL/指标证据。
5. 导出并下载 Excel/PDF 报告。

## Codex 任务

只实现 Phase 06。先核对 Agent 调用接口和 checkpoint，再定义 API Schema。Streamlit 仅作为 API 客户端。图表和报告必须使用真实结构化结果；不接入任意桌面操作或任意代码执行。
