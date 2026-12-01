# Phase 08-B-2 真实模型试跑报告

状态为 **not_run**。两种模式均完成离线预检，没有读取实际环境文件或调用供应商。真实请求 0，实际 API 费用 0。离线注入传输验证了 JSON 格式校验、调用上限、供应商用量记账、缺用量停止和端点校验。未启用开关时，执行命令经验证在创建客户端前拒绝。

试跑沿用 18 个开发用例、22 轮对话。每个模式最多 44 次请求，两模式最多 88 次。单次输入上限 6,000 Token、输出上限 1,200 Token。模型计费和包装计量规则仍需确认。按百万 Token 计价时，双模式美元预算上限以 `0.528 × 输入费率 + 0.1056 × 输出费率` 加经核定的附加费用计算。本轮没有将示例模型或示例端点作为已批准配置。

## 离线复现

```bash
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_llm_pilot.py --mode planning --subset all --reference data/logs/phase08a/reference.json
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_llm_pilot.py --mode e2e --subset all --reference data/logs/phase08a/reference.json
```

预检输出为 `data/logs/phase08b2/pilot-planning-preflight.json` 和 `pilot-e2e-preflight.json`。

## 仅在明确授权后启用

核对官方模型、端点、币种、按量费率和所有额外计费。确认 UTF-8 标记的保守上界加 framing 预留对该端点成立，输出限制包含所有计费输出。通过进程环境注入经授权的 LLM_PROVIDER、LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 以及 RETAIL_LIVE_PILOT=1，不在命令或日志中填写密钥。替换下列占位值，先跑首批规划，授权范围允许时再单独运行端到端，并使用各自的新输出目录。

```bash
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_llm_pilot.py --mode planning --subset first \
  --execute-authorized --verified-byte-token-bound \
  --reference data/logs/phase08a/reference.json --output data/logs/phase08b2/approved-planning \
  --approved-host APPROVED_HOST --approved-model APPROVED_MODEL \
  --max-requests 16 --max-usd APPROVED_USD \
  --input-usd-per-million APPROVED_INPUT_RATE --output-usd-per-million APPROVED_OUTPUT_RATE
```

预检标记与真实模型计划的供应商兼容性仍待实跑。运行中关闭供应商自动重试和 Agent 修复重试，遇到异常、预算用尽或用量无法确认时停止。将规划模式改为 `--mode e2e` 后才执行实际业务工具，评测输出仍分开。真实结果不得与本地规则评分混报。
