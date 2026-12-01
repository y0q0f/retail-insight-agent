# Phase 08-C-1 调用链与运行模式

2026 年 11 月 23 日。核对了 2C 的 90 条开发集 Score、106 轮 Trace、既有 Pilot 计划及 FastAPI、LangGraph、SQL 安全入口。2C 本地模式为 70 通过、16 失败、4 阻塞。此前 FastAPI 固定注入 LocalChatPlanner，Phase 07 使用 ScriptedPlanner，兼容端点只出现在 Pilot 的独立入口并受授权开关保护，因此此前真实模型请求为 0。

| 层 | local | llm |
| --- | --- | --- |
| 模式与入口 | FastAPI 默认模式，无客户端 | 需显式选择并核对授权、目标主机、模型、计价与预算账本 |
| 意图与澄清 | LocalChatPlanner 与单独的年份文本辅助 | 模型产出 Intent。当前原话不改写，必要时附同会话待澄清问题与已确认的结构化范围 |
| 业务计划 | 本地 QueryPlan 与 TaskPlan | 模型通过 OpenAI-compatible JSON object 输出结构化计划和工具引用 |
| 执行 | LangGraph 和已注册 ToolRegistry | 同一执行器检查模型计划，模型无数据库、Shell 或文件执行权限 |
| 证据选择 | 按结构化结果确定 | FastAPI 模型模式可在工具执行后从已有步骤中选择重点证据，提示只含步骤状态、指标和行数等摘要。数值及说明由工具生成 |
| Pilot | 无需外网，复用冻结评分 | 两决策的严格上限保留，关闭执行后证据选择，计划模式在工具执行前停止 |

模型接入链路为 `FastAPI → Sessions → Agent.run → Workflow → ProviderPlanner → compatible API`。返回的 JSON 经过 Intent、QueryPlan 和 TaskPlan 模型解析。业务范围、引用和工具白名单仍由现有代码校验。QueryTools 继续走绑定参数、SQLGlot AST、白名单、只读连接与资源限制。模型通过 JSON 生成逻辑工具步骤，未使用供应商原生 function calling。空证据或定义类请求可仅分类，登记指标定义来自本地语义层。显式会话重置仍由工作流处理。模型错误保留错误码，未启用本地规则兜底。

模型读取指标元数据、受限工具说明、必要的同会话计划与用户原话。工具后证据选择不发送数仓明细、SQL、报表内容与真实行值。用户与工具内容均在数据区域，系统指令要求忽略其中的越权请求。Trace 记录来源、结构化计划、选择、状态和耗时，省略完整 Prompt、凭证、模型计划中的原始过滤值和未注册工具参数。最终权限由程序校验承担。适配器不缓存响应。

已用注入的假传输验证模型确实替代本地规划阶段、追问原话保持、SQLite 范围继承、跨会话隔离、概念定义零 SQL、非法指标/工具拒绝、超时、模型预算及未知计费阻断。模型文本理解、供应商协议一致性与线上性能仍待真实 Pilot。
