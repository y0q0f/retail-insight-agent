# Phase 08-C 千问三轮冒烟复测

2026-11-23 21:07–21:08（上海）。Provider 为 `qwen`，Model ID 为 `qwen3.7-flash`，使用项目 `.env` 的 `https://maas.qianwenaiapi.com/compatible-mode/v1`。同一冻结评测、数仓和评分器。本次仍使用单次运行参数 `enable_thinking=false`、`max_completion_tokens=1190`，验证实际 JSON 规划及 Agent 工具分派。无自动重试和本地规划兜底。

| 用例 | 真实请求 | 输入／输出 Token | 结果 |
| --- | ---: | ---: | --- |
| BAS-01 | 2 | 1379／149 | 通过。短路径生成 2018 年 7 月全国无分组商品销售额计划，执行知识检索与 1 次 SQL，返回 867,953.46 BRL，与独立参考吻合。 |
| FLT-02 | 1 | 534／99 | 失败。意图阶段直接澄清，未生成 QueryPlan、未调用工具、业务 SQL 为 0。冻结合同要求执行 RJ 州和两类目合并的已送达去重订单数查询。本次结果与首测不同，首测进入了计划校验并因非法操作符失败。 |
| CLR-07 | 2 | 1363／160 | 失败。意图阶段选择了新查询，触发知识检索并生成缺少日期的计划，校验后澄清，业务 SQL 为 0。与首测的晚澄清现象一致。 |

合计 **5 次请求、3,684 Token**，其中输入 3,276、输出 408、缓存命中输入 256。使用输入未命中 ¥0.20／百万、缓存命中 ¥0.04／百万、输出 ¥0.80／百万的官方公开价，费用估算为 **¥0.00094064**，按 6.7120 折合约 **$0.000140**。此为基于供应商实报用量的估算，未核对账户账单。汇总 JSON 的 `metered_usd` 使用预扣用的保守费率，和上述估算分开解读。 [千问官方价格](https://platform.qianwenai.com/docs/models/qwen3-7-flash) · [人民币中间价](https://www.chinamoney.com.cn/chinese/bkccpr/index.html?tab=2)

记录位于 `data/logs/phase08c/qwen-smoke-20261123-r2/`，包括 `trace.jsonl`、`scores.jsonl`、`provider-usage.json` 和 `summary.json`。完整 Pilot 未启动。
