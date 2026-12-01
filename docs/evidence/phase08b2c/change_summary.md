# Phase 08-B-2C 变更与验收

## 文件

路径以 `src/retail_insight_agent/` 为起点，测试与文档除外。

| 文件 | 作用 |
| --- | --- |
| `api/multistep.py` | 组合两期分析、独立州汇总、图表和报告步骤 |
| `api/context_patch.py` | 从明确的追问抽取增量修改 |
| `api/local_planner.py`、`api/query_language.py` | 接入本地规划和上下文，复用现有指标规则 |
| `api/sessions.py` | 展示多个带范围说明的结果、口径及结论 |
| `agent/models.py`、`agent/planning.py`、`agent/workflow.py` | 声明筛选替换，验证图表交付步骤 |
| `analysis/service.py` | 共享两期查询范围定义，保留执行前校验 |
| `evaluation/business_trace.py` | 记录筛选替换标记 |
| `tests/api/test_local_planner.py` | FastAPI 会话、作用域、多步工具、下载与变形测试 |
| `docs/evidence/phase08b2c/` | 设计、专项核查、变更与验收结果 |
| `data/logs/phase08b2c/` | 本地运行证据，按阶段与试跑保留 |

冻结问题库、验收、参考结果、评分器和历史日志未改。Phase 08 保留集未执行。没有新增依赖、数据库迁移或远程 Git 操作。开发根目录没有可用的已跟踪代码修订，复现用报告中的源树哈希。

## 运行结果

| 检查 | 结果 |
| --- | --- |
| 本地规划器 HTTP 集成 | 31 项通过 |
| 查询执行、安全校验、Agent 预算及交付专项 | 89 项通过 |
| 全量 pytest | 280 项通过 |
| Phase 07 冻结回归 | 30/30 |
| Phase 08 开发集 | 70 通过、16 失败、4 阻塞 |
| 修改文件 Ruff 和格式 | 通过 |
| 全仓 Ruff | 历史 `src/retail_insight_agent/test_qwen_api.py:1` 有 I001 |
| 供应商请求 | 0，实际费用 0 |

实际命令使用 `uv run --offline --no-env-file --no-cache --no-sync` 前缀。

```text
pytest -q
pytest -q tests/api/test_local_planner.py
pytest -q tests/query/test_execution.py tests/query/test_plan_validator.py tests/agent tests/delivery
ruff check .
ruff check src/retail_insight_agent/api src/retail_insight_agent/agent src/retail_insight_agent/analysis/service.py src/retail_insight_agent/evaluation/business_trace.py tests/api/test_local_planner.py
python -B scripts/run_evaluation.py core --output data/logs/phase08b2c/phase07-core-verified.jsonl
python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a/reference.json --output data/logs/phase08b2c/verified --against data/logs/phase08b2/release
```

复跑时为评测指定新输出路径。完整开发回归有失败，命令退出码为 1，报告及 Trace 已完整生成。本阶段验证通过 FastAPI 测试客户端和真实 Olist 数仓回归完成，未另行重跑 Phase 06 的 Playwright 浏览器验收。

后续优化优先处理卖家高基数与可对账明细、独立知识检索、贡献解释、图表默认展示范围，以及并发和恢复夹具。具体失败见 [评测对比](evaluation_comparison.md)。真实模型 Pilot 尚待授权。
