# Phase 08-C 变更与验收

C-1 已完成。C-2 停在费用授权门禁，真实调用与 C-3 真实评分未运行。业务口径、冻结测试及历史证据未修改。

| 文件 | 作用 |
| --- | --- |
| `.env.example`、`README.md` | 运行模式、授权配置与预检入口 |
| `src/retail_insight_agent/api/planner_settings.py`、`api/main.py` | 模式切换、供应商配置、兼容客户端与生命周期 |
| `src/retail_insight_agent/api/sessions.py` | 原话和同会话澄清上下文透传，展示模型选择的已验证证据 |
| `src/retail_insight_agent/agent/{__init__,models,planning,runtime,workflow}.py` | 同轮模型预算、上下文字段和证据选择 |
| `src/retail_insight_agent/evaluation/{provider_pilot,pilot_ledger}.py` | 模型结构化调用、用量、故障停止与跨批预算 |
| `src/retail_insight_agent/evaluation/{business_runner,business_trace}.py` | 复用 FastAPI 评测入口，记录来源与脱敏证据 |
| `scripts/{run_llm_pilot,run_business_evaluation}.py` | 冒烟、规划、其余端到端批次及版本证据 |
| `tests/api/test_llm_mode.py`、`tests/evaluation/test_provider_pilot.py` | 模型路径离线测试、持久预算与脱敏 |

全量 pytest **291 项通过**。改动范围 Ruff 通过，全仓仍报告历史冒烟脚本的 I001。Phase 08 的 90 条开发用例无回退，Phase 07 冻结 Mock 为 30/30。真实供应商调用保持零。

使用 Playwright 驱动独立 Chrome 157.0.8103.79，本地规则模式与真实数仓副本完成真实浏览器回归。页面显示 27 个州，其中 SP 为 321,647.25 BRL。追问得到 63 个类目并继承七月。两期分析显示 12 个成员、65 个贡献成员对账，能查看四条 SQL 证据。Excel、PDF 两个下载均完成。首次沙箱运行不允许绑定本机端口及启动 Chrome。经自动批准的本机重跑通过。日志见 `data/logs/phase08c/browser-verified.log`。

## 复现

```bash
uv run --offline --no-env-file --no-cache --no-sync pytest -q
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/agent src/retail_insight_agent/api src/retail_insight_agent/evaluation/{pilot_ledger,provider_pilot,business_trace,business_runner}.py scripts/run_{llm_pilot,business_evaluation}.py tests/api/test_llm_mode.py tests/evaluation/test_provider_pilot.py
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase08c/phase07-core-replay.jsonl
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_business_evaluation.py dev --reference data/logs/phase08a/reference.json --output data/logs/phase08c/local-replay --against data/logs/phase08b2c/verified
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_llm_pilot.py --mode planning --subset all --reference data/logs/phase08a/reference.json
```

新评测使用未占用的输出路径。开发回归退出码为 1，反映原有 16 条失败用例。后续优先核实实际供应商与价格并获授权，随后跑三轮冒烟和同样本配对评测，再根据首次失败阶段区分模型规划问题、既有业务限制和六工具预算导致的交付差异。
