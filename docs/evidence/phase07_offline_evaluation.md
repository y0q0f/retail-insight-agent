# Phase 07 Agent 离线评测报告

## 运行配置

- 运行日期为 2026-11-22（Asia/Shanghai）。按烟雾、快速回归和核心集的顺序运行。
- 数据集为 `retailinsight-core-v1.0.0`，SHA-256 为 `443e71d6b3afc1a3e63ce2459806f103a48f9ebed2e36975c1cd3bde889ab2c4`。
- 使用真实 Olist 数仓 `olist-phase01-1cd24fcb88b11113` 的临时副本，源库 SHA-256 为 `1cd24fcb88b1111388bf2e2c2f07ef2f34ce2f4ce4ecb3f536ce3ea3e31198c9`。原始数据库及冻结数据集在运行前后均通过哈希校验。
- 规划器为 `scripted-agent-planner-v1`，检索使用本地 BM25。工作流经过完整 `Agent.run`、SQLite 检查点、DuckDB 查询工具和适用的分析与交付工具。评测只读取冻结参考，保留集首次评分发生在核心阶段。

## 评测结果

各单元格为通过数 / 适用数。

| 指标 | 烟雾 | 快速回归 | 核心开发集 | 核心保留集 | 核心合计 |
|---|---:|---:|---:|---:|---:|
| 任务路由准确率 | 6/6 | 23/23 | 23/23 | 13/13 | 36/36 |
| 工具选择与顺序准确率 | 6/6 | 23/23 | 23/23 | 13/13 | 36/36 |
| 参数正确率 | 7/7 | 41/41 | 41/41 | 17/17 | 58/58 |
| SQL 结果准确率 | 6/6 | 32/32 | 32/32 | 15/15 | 47/47 |
| 端到端任务成功率 | 5/5 | 20/20 | 20/20 | 10/10 | 30/30 |
| 多轮条件继承准确率 | 1/1 | 3/3 | 3/3 | 3/3 | 6/6 |
| 贡献对账通过率 | 不适用（0 条） | 2/2 | 2/2 | 1/1 | 3/3 |

路由和工具按轮计数，包含预期无工具的轮次。参数按冻结集有参数断言的工具步骤，以及有有效计划和结果的查询步骤计数。SQL 结果按参考查询计数，要求成功返回匹配的列、行数、内容和顺序。端到端按用例计数，每轮所有断言均通过才记为通过。多轮指标包含继承与覆盖，以及隔离会话不能继承条件的用例。贡献对账只统计有参考对账结果的贡献用例。

核心集的图表、Excel、PDF 各有一个适用样本，三种交付产物内容均核对通过。三轮预期澄清或拒绝均记录零业务 SQL。

## 失败记录与局限

- 三个完成阶段均无用例失败。烟雾首次尝试在汇总对比任务时因读取了短路径专有的 `effective_plan` 字段而中断。已修正汇总代码，前三条的部分日志仍保留在 `data/logs/phase07-offline/smoke-runner-aborted.jsonl`。修正未修改冻结数据、参考答案或评分断言。
- Mock 回放固定规划回复，得分衡量给定计划后的执行链。真实模型的意图理解、计划生成、Token、成本和 Schema A/B/C 对照均未测。系统 P50/P95 未测。
- 结果使用一个 Olist 数仓快照。贡献、会话隔离和各导出格式的适用样本有限。此轮没有复跑浏览器验收。

## 本地证据与复现

逐条记录存放在 `data/logs/phase07-offline/`，包括每轮路由、工具调用、结构化结果、断言和失败字段。该目录被 Git 忽略。日志包含查询结果，应保留在本地。汇总 JSON 包含对应逐条日志的 SHA-256，三个阶段均已回读校验。

```bash
mkdir -p data/logs/phase07-replay
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py smoke --output data/logs/phase07-replay/smoke.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py quick --output data/logs/phase07-replay/quick.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase07-replay/core.jsonl
uv run --offline --no-env-file --no-cache --no-sync ruff check scripts/run_evaluation.py
```
