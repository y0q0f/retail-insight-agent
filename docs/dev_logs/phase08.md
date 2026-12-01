# Phase 08-A 业务能力验收

2026-11-23，在 Python 3.12 和现有 uv 环境完成。新增 120 条候选业务对话，共 142 轮，每条来自人工构造的 ChatBI 自然语言输入。15 类各 8 条，由 90 条开发集和 30 条保留集组成。保留集仅做 Schema、哈希和参考答案冻结，未提交到 Agent。

## 交付

- `evals/business/questions.yaml` 只保存原文和多会话用例的会话别名。`acceptance.yaml` 另存业务范围、预期行为、工具约束、分析及交付要求。`reference_rules.yaml` 保存独立 ODS SQL 规则。`manifest.json` 固定版本、快照、分集和阶段选取，`sha256.json` 校验各文件及冻结参考。
- `evaluation/business_dataset.py` 校验输入和验收契约，复用独立的只读 ODS 执行器。参考端对真实快照执行 159 条查询，保留 4,254 行参考结果和 26 份分析参考。两次生成结果逐字节一致。
- `evaluation/business_runner.py` 通过与网页相同的 FastAPI 会话接口逐轮提交原文，加载真实 Olist 数仓的临时副本。自然语言入口为 `LocalChatPlanner`，观察器记录其真实输出。执行请求只含 `session_id` 和 `message`，不会传入验收参数或参考答案。
- `evaluation/business_trace.py` 记录 API 与 Agent 请求标识、会话哈希、分类、实际计划、工具调用、SQL 哈希、行数、进度和耗时。`business_score.py` 尝试核对每个验收环节并报告首个失败。导出场景从会话授权下载真实文件再核对内容。Trace、分数、冻结参考分别落盘，日志无会话令牌和原始用户输入。
- `scripts/run_business_evaluation.py` 支持冻结参考、分阶段回归、按用例 ID 复现和同版本运行前后对比。`tests/evaluation/test_business_acceptance.py` 覆盖分集、数据哈希、请求体、会话保持和运行比较。

## 实测

| 运行 | 用例数 | 通过 | 失败 | 阻塞 |
|---|---:|---:|---:|---:|
| 烟雾 | 5 | 5 | 0 | 0 |
| 快速回归 | 20 | 7 | 13 | 0 |
| 开发集 | 90 | 7 | 80 | 3 |
| 保留集 | 30 | 未运行 | 未运行 | 未运行 |

开发集 106 轮中 17 轮通过、85 轮失败、4 轮阻塞。有一条用例前序失败且后续阻塞，用例级按失败计。85 轮的首个失败均为意图或澄清检查，后续阶段的失败也保留在逐条评分中。烟雾和快速回归复跑均验证了与先前运行的对比功能，判定无变化。

| 开发集类别 | 通过 | 失败 | 阻塞 |
|---|---:|---:|---:|
| 基础查询 | 1 | 5 | 0 |
| 筛选 | 0 | 6 | 0 |
| 排名 | 0 | 6 | 0 |
| 多维交叉 | 0 | 6 | 0 |
| 多轮条件 | 2 | 4 | 0 |
| 两期对比 | 0 | 6 | 0 |
| 贡献 | 0 | 6 | 0 |
| 图表 | 0 | 5 | 1 |
| 报告 | 1 | 5 | 0 |
| 定义与知识 | 1 | 5 | 0 |
| 澄清 | 0 | 6 | 0 |
| 不支持需求 | 0 | 6 | 0 |
| 空结果及边界 | 1 | 5 | 0 |
| 多工具协同 | 0 | 6 | 0 |
| 连续请求与隔离 | 1 | 3 | 2 |

`BAS-02`（已送达订单数）、`RNK-01`（州 Top-N）和 `CTR-02`（销售减少贡献）均落入演示澄清，业务 SQL 次数为零。`CLR-02` 落入澄清路线却没问缺失年份。`UNS-01` 未执行 SQL，但未说清支付方式超出数据契约。`EXP-04` 通过口径、分析、图表及双格式文件核对。`SES-02` 的交错会话和全部追问通过。日粒度和需要可控超时、重开的故障用例单列为能力或夹具阻塞。

用独立 Chrome 157.0.8103.79 实测 `CTX-07`，确认 2012 年空结果有 SQL 证据，更正为 2018 年显示 27 个州，最后切换到全国合计 BRL 867,953.46。批量验收使用同款 API，按 5 条烟雾、20 条快速回归、90 条开发集的顺序执行。真实模型请求为 0。现有 `retailinsight-core-v1.0.0` 的 JSONL 哈希复核一致，全量 pytest 247 项通过，其中评测模块 20 项通过。本次代码范围 Ruff 通过。

## 本地证据与复现

问题文件的 SHA-256 为 `c976d4adbad5ef3870c005241db6aa1f9a26969123228b90e01ecad94adc68e1`。冻结参考的 SHA-256 为 `f76a6d22d5c4888758b5c2c3798c9a8c14ab65fdea763ab1b427d4454fdb5cf4`。运行摘要及逐条证据保存在 Git 忽略的 `data/logs/phase08a/`。创建新输出目录防止覆盖旧证据，出现用例失败时命令返回 1。

```bash
mkdir -p data/logs/phase08a-replay
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py freeze --reference data/logs/phase08a-replay/reference.json
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py smoke --reference data/logs/phase08a-replay/reference.json --output data/logs/phase08a-replay/smoke
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py quick --reference data/logs/phase08a-replay/reference.json --output data/logs/phase08a-replay/quick
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a-replay/reference.json --output data/logs/phase08a-replay/dev
uv run --offline --no-env-file --no-cache --no-sync pytest -q
```

定向复跑增加 `--case-id CTX-07`。与此前结果比较增加 `--against data/logs/phase08a/dev`。比较会校验模式、参考版本和先前分数文件哈希。

## 留待后续

开发集失败作为规则入口基线保留，尚未修复业务规划能力。真实模型规划与端到端评测、保留集评分和更广的浏览器覆盖均待后续授权。Trace 当前只在评测进程启用，未接入生产日志或供应商 Token 成本。
