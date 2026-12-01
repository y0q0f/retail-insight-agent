# C-3D 离线回归

2026 年 11 月 23 日，`retail-planning-v4`。新增真实模型请求、Token、费用均为 0。

| 检查 | 实际结果 |
| --- | --- |
| 规范 Mock 回复 + 真实 Olist + 冻结评分 | BAS-01、FLT-02、CLR-07 **3/3**。销售额匹配 867,953.46 BRL，合并去重订单数匹配 96，澄清时检索和 SQL 都为 0。 |
| C-2D 原始模型回复回放 | BAS-01 保持通过；FLT-02 在原知识检索后被 `semantic_filter` 拦截，SQL 为 0；CLR-07 在检索前澄清，检索和 SQL 均为 0。冻结严格评分仍保留原错误模型意图及计划失败。 |
| 来源与真实模式定向接口测试 | 25 项通过 |
| Phase 08 本地规则开发集 | 70 通过、16 失败、4 阻塞；90 例逐项相同 |
| Phase 07 冻结 Mock | 30/30，SQL 47/47，对账 3/3 |
| 全量 pytest | **307 项通过** |
| 本次改动 Ruff | 通过。全仓原有 `src/retail_insight_agent/test_qwen_api.py:1` I001 仍存在 |

规范 Mock 是手写适配器回复。原始回复回放重用 C-2D 已保存模型内容，双方都通过本地真实 Agent 和真实 Olist，当前批次没有访问模型服务。样本回放验证防护行为，不能证明 Qwen 重新规划时的正确性。Phase 08 保留集未进入运行。

证据目录为 `data/logs/phase08c_c3/`。 `scripted-smoke/` 和 `historical-replay/` 保存各轮 Trace、评分与汇总； `local/` 保存 90 条逐项对照； `phase07-core.summary.json` 保存冻结回归。开发集评分文件哈希仍为 `74eb16c22e25664cb0eb5a40536b11582759374cebd282eeec3f739b4af2798c`。当前源树 SHA-256 为 `2659cd8db6ce79f4ebc813d0f787919cc34b75fafe0d341156468d815464e50f`。

复现使用新输出目录。开发集命令因既有失败退出 1。

```bash
uv run --offline --no-env-file --no-cache --no-sync pytest -q
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/{agent,query,api} src/retail_insight_agent/evaluation/{provider_pilot,business_trace}.py scripts/run_llm_pilot.py tests/api/test_llm_mode.py tests/agent/test_provenance.py
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase08c_c3/phase07-repeat.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a/reference.json --output data/logs/phase08c_c3/local-repeat --against data/logs/phase08c_c2/local
uv run --offline --no-env-file --no-cache --no-sync python -B data/logs/phase08c_c3/replay_smoke.py data/logs/phase08c_c3/scripted-repeat
uv run --offline --no-env-file --no-cache --no-sync python -B data/logs/phase08c_c3/replay_smoke.py data/logs/phase08c_c3/historical-repeat --historical
```
