# C-2C 离线回归

2026-11-23。新增真实请求 0，真实 Token 0，实际 API 费用 0。真实模型复测待授权。

| 检查 | 实际结果 |
| --- | --- |
| 三条冻结冒烟用例，Mock 传输 + 真实 Olist 副本 | BAS-01、FLT-02、CLR-07 全部通过。BAS-01 总额匹配，FLT-02 由原工具按两类目合并去重计数并匹配参考，CLR-07 无知识检索与 SQL |
| 通用短路径门禁 | 对缺指标、缺时间、无效时间的三种输入提前澄清。完整复合筛选无须分组。第二次计划改变日期时在 SQL 前拒绝 |
| 真实模型适配器和 Agent 定向离线测试 | 67 项通过。最末轮全量覆盖非法计划、非法工具、超时、会话隔离、预算耗尽 |
| Phase 07 冻结 Mock | 30/30，SQL 47/47，对账 3/3 |
| Phase 08 本地开发集 | 70 通过、16 失败、4 阻塞，逐项比较 90 条均无变化 |
| 全量 pytest | 296 项通过 |
| 当前改动 Ruff | 全部通过。全仓仍有历史千问冒烟脚本的 I001 |

Mock 冒烟采用手写结构化回复，通过真实 FastAPI、ProviderPlanner、Agent、数仓及冻结评分器。该结果验证规范决策与计划可以完成任务，无法用于估算提供商真实准确率。另用故障场景验证错误决策按预期被拦截。

| 证据 | 路径 |
| --- | --- |
| 本地开发集 | `data/logs/phase08c_c2/local/{summary.json,scores.jsonl,trace.jsonl}` |
| Phase 07 | `data/logs/phase08c_c2/phase07-core.summary.json` |
| 真实路径的 Mock 冒烟 | `data/logs/phase08c_c2/scripted-smoke/{summary.json,scores.jsonl,trace.jsonl}` |

复现命令统一使用离线 uv 环境，为评测输出选择新目录。完整开发集的退出码 1 来自 16 条已有失败。Phase 08 保留集未进入本次运行。

```bash
uv run --offline --no-env-file --no-cache --no-sync pytest -q
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/agent src/retail_insight_agent/evaluation/{provider_pilot,business_trace}.py scripts/run_llm_pilot.py tests/api/test_llm_mode.py
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase08c_c2/phase07-replay.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a/reference.json --output data/logs/phase08c_c2/local-replay --against data/logs/phase08c/local-final
uv run --offline --no-env-file --no-cache --no-sync python -B data/logs/phase08c_c2/replay_scripted_smoke.py data/logs/phase08c_c2/scripted-smoke-replay
```

源码 SHA-256 为 `dddae91c903f4c97f667028fd29d5d42b267c6ffac367b871ed82d50689369fd`。Phase 08 本地 Score 哈希为 `74eb16c22e25664cb0eb5a40536b11582759374cebd282eeec3f739b4af2798c`，与旧版一致。ODS 参考和 Phase 07 JSONL 哈希仍一致。
