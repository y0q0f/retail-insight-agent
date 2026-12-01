# 本地 Pilot 预检

运行 `scripts/run_llm_pilot.py --mode planning --subset all` 和 `--mode e2e --subset all`，使用正式冻结 ODS 参考。两模式均加载 18 条开发用例、22 轮，状态均为 `not_run`，0 次供应商请求，实际 API 支出为 0。预检输出为 `data/logs/phase08b2c/pilot-planning.json` 与 `pilot-e2e.json`。

真实路径由现有 ProviderPlanner 接 OpenAI 兼容接口，供应商为 qwen。样例配置模型为 `qwen3.7-flash`，实际注入模型及目标主机由未来授权参数显式核对。每模式硬上限 44 次，每次至多 6000 输入 Token 和 1200 输出 Token，对应每模式最多 264000 输入及 52800 输出 Token，两模式合计上限 88 次。货币预算需使用授权模型的实际单价，并传入明确总上限。当前未对型号、单价或验证后的 Token 估算边界作授权判断。

提示词版本为 `retail-planning-v1`，使用已注册指标、结构化历史、知识摘要与工具 Schema。调用超时为 10 秒，SDK 自动重试为 0。请求端核对准许的 HTTPS 主机，余额、额度或鉴权错误停止后续执行。预检发现当前没有独立的应用层模型响应缓存基准。Trace 只保存受限结构化规划、耗时、工具摘要和 SQL 哈希。本地执行通过现有只读工具注册表，全链路模式再比较独立数据参考。后续真实模式仍需单独批准及确认预算。
