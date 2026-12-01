# Phase 08-D 千问综合 Pilot 执行报告

2026-11-24（上海）完成。使用现有千问官方兼容端点和 `qwen3.7-flash`，固定 Prompt `retail-planning-v4`。两个模式各运行 18 个开发用例、22 轮，共 72 次真实供应商请求。串行、零重试、无中断，未提交保留集。输入是原始自然语言，多轮按用例在同一会话逐轮提交。两种模式的会话和状态隔离。 [历史离线预检](pilot_preflight.md) · [正式运行清单](../../../data/logs/phase08d/qwen-full-pilot-20261124/run_manifest.json)

| 计量 | 规划模式 | 端到端模式 | 合计 |
| --- | ---: | ---: | ---: |
| 供应商请求 | 36 | 36 | **72 / 80** |
| 供应商实报输入 Token | 32,582 | 32,129 | 64,711 |
| 供应商实报输出 Token | 5,159 | 5,683 | 10,842 |
| 供应商实报缓存命中 Token | 0 | 0 | 0 |
| Token | 37,741 | 37,812 | **75,553 / 300,000** |
| 公开价估算（人民币） | ¥0.0106436 | ¥0.0109722 | ¥0.0216158 |
| 公开价估算（美元） | $0.00158597 | $0.00163493 | **$0.00322090 / $2.00** |
| 平均供应商请求耗时 | 1.574 秒 | 1.614 秒 | — |
| 未运行或预算阻塞轮次 | 0 | 0 | 0 |

Token 来自供应商 `usage`。金额按每百万未命中输入 ¥0.20、命中输入 ¥0.04、输出 ¥0.80 和当日 USD/CNY 6.7111 折算，未读取账号实际扣费。共享账本用较高计价进行硬门禁，完成后账本保守估算为 $0.0216158，挂起预扣为零。 [逐请求日志](../../../data/logs/phase08d/qwen-full-pilot-20261124/provider_usage.jsonl) · [预算账本摘要](../../../data/logs/phase08d/qwen-full-pilot-20261124/budget_ledger.json) · [千问官方定价](https://platform.qianwenai.com/docs/models/qwen3-7-flash) · [人民币中间价](https://www.chinamoney.com.cn/chinese/bkccpr/index.html?tab=2)

## 入口与离线验收

冻结预期路由推算每模式 39 次，极端上界为 44 次。共享上限 80 次，规划模式先限制为 40 次／150,000 Token，给端到端保留至少 40 次／150,000 Token。规划实际用了 36 次，端到端的请求上限为余下 44 次。入口在每次调用前预扣输入、输出和费用，在供应商用量核验后对账。无可信用量、超时或鉴权／额度错误会停止；到达共享预算会停止，余下轮次记未运行。 [正式入口](../../../scripts/run_phase08d.py)

正式入口按开发 ID 在字节层面过滤业务问题、验收和独立参考。整文件指纹按原始字节核对。非法 UTF-8 哨兵测试证明未解码选中范围外的记录。评分与阶段间状态独立于供应商，模型收不到冻结参考答案，日志未保存 Prompt 和 API Key。 `run_manifest.json` 包含源码、运行入口、冻结数据及数仓指纹。业务集为 `retailinsight-business-v0.1.0`，业务源码联合指纹为 `f36fad5d9ab5a6b9a6ad40d43785b5dac3637964cdfc229d9545f85b8c4f4b4b`，参考为 `f76a6d22d5c4888758b5c2c3798c9a8c14ab65fdea763ab1b427d4454fdb5cf4`。Olist 数仓为 `1cd24fcb88b1111388bf2e2c2f07ef2f34ce2f4ce4ecb3f536ce3ea3e31198c9`。 [正式运行清单](../../../data/logs/phase08d/qwen-full-pilot-20261124/run_manifest.json)

- 正式入口离线演练覆盖两模式 44 轮、74 个模拟请求，逐请求事件与共享账本一致。Pilot 范围将计划上限与工具调用上限同时调整为 8，SQL 上限仍为 5。离线合规计划完成 4 次查询、1 次分析、1 次图表和 2 次导出，Excel/PDF 均可读取。未给离线计划添加无用户证据的 top 12，冻结验收继续检查该字段。 [离线演练清单](../../../data/logs/phase08d/offline-rehearsal-final-20261124/run_manifest.json) · [离线执行 Trace](../../../data/logs/phase08d/offline-rehearsal-final-20261124/execution-trace.jsonl)
- 全量 pytest **309 通过**，改动范围 Ruff 通过。全仓 Ruff 仍有历史 `src/retail_insight_agent/test_qwen_api.py:1` 的 I001。
- Phase 07 使用 Mock 回归冻结核心 **30/30**，SQL **47/47**，对账 **3/3**。Phase 08 本地规划器完整开发集为 **70 通过、16 失败、4 阻塞**，与原基线逐例一致（90/90）。 [Phase 07 回归](../../../data/logs/phase08d/phase07-entry-validation.summary.json) · [Phase 08 开发集回归](../../../data/logs/phase08d/local-regression-20261124/summary.json)

## 变更范围

- `scripts/run_phase08d.py` 实现正式授权入口、两模式预算分配、逐请求日志和分层评分汇总。
- `scripts/run_llm_pilot.py`、`scripts/run_business_evaluation.py`、`evaluation/business_dataset.py`、`evaluation/business_runner.py`、`evaluation/business_trace.py` 实现开发选样隔离、请求关联、Pilot 专用八步额度和 Trace。
- `evaluation/pilot_ledger.py`、`evaluation/provider_pilot.py` 实现实际用量核销、分模式上限和停止逻辑。冻结评分器、问题、验收、独立参考、业务 Prompt 和 SQL 安全规则沿用原版本。
- `tests/evaluation/test_business_acceptance.py` 和 `tests/evaluation/test_provider_pilot.py` 覆盖字节隔离、核销和硬预算。

## 正式运行命令

以下记录已完成的运行，输出目录必须是新目录，再次发起真实请求需单独授权。

```bash
RETAIL_LIVE_PILOT=1 uv run --offline --no-env-file --no-cache --no-sync \
  python -B scripts/run_phase08d.py --execute-authorized --fx 6.7111 \
  --output data/logs/phase08d/qwen-full-pilot-20261124
```

复盘按 `mode + case_id + turn` 关联供应商原始结构化回复、计划和实际工具参数。执行 Trace 同时记录 Agent/请求标识、SQL 哈希、绑定参数、行数和交付格式。 [规划 Trace](../../../data/logs/phase08d/qwen-full-pilot-20261124/planning-trace.jsonl) · [端到端 Trace](../../../data/logs/phase08d/qwen-full-pilot-20261124/execution-trace.jsonl) · [冻结评分与分层](../../../data/logs/phase08d/qwen-full-pilot-20261124/scores.jsonl)
