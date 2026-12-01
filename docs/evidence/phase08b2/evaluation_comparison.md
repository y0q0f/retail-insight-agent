# Phase 08-B-2 执行对比

三组均用相同的 90 条开发用例、真实 Olist 快照、独立 ODS 参考、FastAPI 会话接口和本地规划模式。保留集未执行。2A 先修评分器并落盘，2B 的增量以该基线比较。用例计数与对话轮次分开。

| 指标 | Phase 08-A 原始 | 仅评分修正 | 2B 最终 |
|---|---:|---:|---:|
| 用例通过 / 全部 | 7/90 | 9/90 | 49/90 |
| 用例通过 / 非阻塞 | 7/87 | 9/87 | 49/86 |
| 用例失败 / 阻塞 | 80 / 3 | 78 / 3 | 37 / 4 |
| 轮次通过 / 失败 / 阻塞（106 轮） | 17 / 85 / 4 | 19 / 83 / 4 | 64 / 38 / 4 |
| SQL 调用次数匹配 / 非阻塞轮次 | 38/102 | 38/102 | 73/102 |
| 误澄清 / 预期完成、空结果或部分交付的轮次 | 69/85 | 69/85 | 31/85 |
| 结果匹配 / 已返回 SQL 证据的可配对查询 | 21/21 | 21/21 | 55/57 |
| 结果匹配 / 全部参考查询 | 21/124 | 21/124 | 55/124 |


SQL 次数按每轮预期工具序列统计。仅有可配对 SQL 证据的查询才进入条件正确率；第二个结果指标保留未进入执行的参考查询，因此可以反映端到端覆盖。不可将前者用于比较独立 SQL 引擎性能。

- 2A 增加 2 条用例通过，全部为评分误判修正。
- 在同一评分器下，2B 增加 40 条用例通过。SES-01 的首轮恢复后，原有夹具阻塞成为首要问题，整例从失败移到阻塞。较 2A 已通过用例的新增回归为 0。
- 38 个失败轮次的首因为意图 37、规划参数 1。大部分需要进入 2C，包括多期间、贡献、多工具交付、独立知识问答和较复杂的追问。不能将定位结果解读成真实模型表现。

最终有 SQL 证据且结果断言未通过的两轮为 CTX-05/1 和 MUL-04/1。前者的明细排序与预期不同，后者用一次分州查询返回两州，冻结合同要求两次独立的无分组查询。更早的试跑曾对 CTR-04、CTR-07 和 MUL-05 执行不完整的单查询。发布回归中这三轮均明确澄清能力边界并继续记失败，早期证据仍保留。

## 分类别

| 类别 | Phase 08-A 通过 | 2A 通过 | 2B 通过 / 失败 / 阻塞 |
|---|---:|---:|---:|
| BAS | 1 | 1 | 6 / 0 / 0 |
| CHT | 0 | 0 | 0 / 5 / 1 |
| CLR | 0 | 1 | 6 / 0 / 0 |
| CMP | 0 | 0 | 0 / 6 / 0 |
| CTR | 0 | 0 | 0 / 6 / 0 |
| CTX | 2 | 2 | 2 / 4 / 0 |
| EDG | 1 | 1 | 5 / 1 / 0 |
| EXP | 1 | 1 | 2 / 4 / 0 |
| FLT | 0 | 0 | 5 / 1 / 0 |
| GRP | 0 | 0 | 6 / 0 / 0 |
| KNO | 1 | 1 | 3 / 3 / 0 |
| MUL | 0 | 0 | 0 / 6 / 0 |
| RNK | 0 | 0 | 6 / 0 / 0 |
| SES | 1 | 2 | 3 / 0 / 3 |
| UNS | 0 | 0 | 5 / 1 / 0 |

## 仍失败的轮次

FLT-07/1, CTX-02/2, CTX-03/2, CTX-04/2, CTX-05/1, CTX-05/2, CMP-01/1, CMP-02/1, CMP-03/1, CMP-04/1, CMP-05/1, CMP-07/1, CTR-01/1, CTR-02/1, CTR-03/1, CTR-04/1, CTR-05/1, CTR-07/1, CHT-01/1, CHT-02/1, CHT-03/1, CHT-04/1, CHT-07/1, EXP-01/1, EXP-02/1, EXP-03/1, EXP-05/1, KNO-04/1, KNO-05/1, KNO-07/1, UNS-07/1, EDG-07/1, MUL-01/1, MUL-02/1, MUL-03/1, MUL-04/1, MUL-05/1, MUL-07/1。

## 版本与回归

- 评分器为 business-scorer-v2。2A 源码 SHA-256 为 28d50b95b9c765de7fbe6ae3929d73bff81641d39a03e1d5fc0ed2549c59982e，2B 为 c9fc961be734dc952e4ba770fb3fbe7d02cc3e6692f9be8cd8bc1081f45dd110。
- 2B 逐条评分和 Trace 在 `data/logs/phase08b2/release/`，原始 08-A 与仅评分修正分别保留。参考 SHA-256 为 f76a6d22d5c4888758b5c2c3798c9a8c14ab65fdea763ab1b427d4454fdb5cf4。
- 全量 pytest **272 项通过**。本次改动范围 Ruff 校验及格式通过。全仓 Ruff 仍有历史千问冒烟脚本的 I001。
- Phase 07 冻结回归 **30/30**，查询结果 **47/47**，冻结 JSONL SHA-256 为 443e71d6b3afc1a3e63ce2459806f103a48f9ebed2e36975c1cd3bde889ab2c4。

## 复现命令

```bash
uv run --offline --no-env-file --no-cache --no-sync pytest -q
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase08b2/phase07-replay.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a/reference.json --output data/logs/phase08b2/dev-replay --against data/logs/phase08b2/scorer-only
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/api src/retail_insight_agent/evaluation scripts/run_business_evaluation.py scripts/run_llm_pilot.py tests/api/test_local_planner.py tests/evaluation
```

选择新输出目录。开发集仍有已列出的用例失败，因此回归命令以退出码 1 标识残余失败，逐轮日志和汇总会正常产出。
