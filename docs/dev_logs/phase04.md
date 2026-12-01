# Phase 04 开发记录

日期为 2026-11-22。复查 Phase 01 的本地数仓和 ADS、Phase 02 的指标注册表及检索接口、Phase 03 的 `QueryTools`。开发前完整测试通过 123 项。

## 流程与状态

```mermaid
flowchart TD
  S[解析请求与读取会话条件] --> C[分类与选择可继承的条件]
  C -->|简单查询| K[检索知识和指标候选]
  K --> Q[生成并校验 QueryPlan]
  C -->|多步骤查询| T[生成并预校验 TaskPlan]
  C -->|指标定义| M[校验指标输入]
  C -->|澄清、重置或未支持| F[返回状态]
  Q --> X[执行已注册工具]
  T --> X
  M --> X
  X --> V[校验输出并记录摘要]
  V -->|步骤剩余且预算充足| X
  V -->|可修复且有预算| R[重新规划当前查询]
  R --> X
  V -->|完成、澄清或停止| F
  F --> DB[(SQLite 会话状态)]
```

`AgentState` 保存会话与请求标识、路由、结构化查询条件、已计划步骤摘要、步骤位置、预算、检索 ID、调用记录、结果引用和结束状态。原始用户消息、规划提示和完整结果只在本轮内存中使用。通过稳定的 `thread_id` 恢复会话。重置清空当前查询条件，SQLite 仍保留历史的结构化快照。当前实现适用于单进程、单 Agent 实例；恢复范围是已结束会话的业务条件。

## 交付与限额

- `agent/models.py` 与 `agent/planning.py` 定义意图、TaskPlan、步骤、输入输出和上下文合并。多步骤路径在调用前校验全部参数、先后依赖和预算。简单路径复用 Phase 03 的 QueryPlan 校验。
- `agent/tools.py` 注册 `retrieve_knowledge`、`get_metric_definition`、`query_data`，使用 Pydantic 校验输入与输出。Phase 03 仅新增工具错误的 `retryable` 标志，用于传递已有的可修复分类。
- `agent/workflow.py` 实现 LangGraph 及条件路由，`agent/runtime.py` 提供截止时间和有界调用。默认最多 6 个步骤、8 次工具调用、5 次 SQL 查询、1 次修复、15 秒及 1,000,000 字节累计工具结果。修复计入预算，保持指标、日期、维度、过滤不变。同步回调超时后工作流停止派发，同一实例最多保留一个仍在结束的回调。
- `agent/__init__.py` 使用 LangGraph 1.2.24 和 SQLite Checkpointer 3.1.3，默认状态库为 Git 忽略的 `data/state/agent.sqlite`。同时在图和回调中关闭外部追踪。依赖与锁文件已更新。[LangGraph SQLite Checkpointer 文档](https://reference.langchain.com/python/langgraph/checkpoints)
- `tests/agent/` 覆盖路由、工具白名单、参数验证、调用和结果预算、异常、超时、有限修复、多轮条件继承、重置、隔离和 SQLite 重开恢复。

## 实际验收

| 命令或检查 | 结果 |
| --- | --- |
| `UV_NO_ENV_FILE=1 uv --no-cache sync --locked --offline --extra vector --extra embedding` | 通过 |
| `uv run --offline --no-env-file --no-cache --no-sync pytest -q tests/agent` | 38 项通过 |
| `uv run --offline --no-env-file --no-cache --no-sync pytest -q` | 全量 161 项通过 |
| Phase 04 涉及文件 `ruff check`、`ruff format --check` | 通过 |
| `git diff --check`、`git check-ignore -v data/state/agent.sqlite` | 通过 |

模拟演示中，七月各州销售额 Top-N 使用短路径，SP 返回 BRL 90.90。两期任务依次取指标定义、业务规则、六月和七月销售额，SP 两期分别返回 BRL 10.10 和 BRL 90.90。SQLite 重开之后，按顺序应用 SP 筛选、增加类目维度、把日期改为六月，重置后无法再继承旧条件。全部数值源于合成数仓，规划器为 Mock。

## Phase 05 接入前提

已具备单 Agent、结构化步骤、受限工具循环和会话保存。Phase 05 注册分析工具时，需定义分析输入输出、可加指标校验、对账规则，以及将上游查询结果传入分析步骤的受约束数据引用。当前依赖字段只约束步骤顺序，步骤输入使用显式参数。真实模型的任务分类质量、进程重启后的在途任务续跑、并发部署和长期 SQLite 快照保留策略仍待各自场景验证。
