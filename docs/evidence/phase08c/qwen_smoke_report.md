# Phase 08-C 千问真实冒烟报告

2026 年 11 月 23 日。三轮均通过完整 FastAPI / Agent.run 提交，使用项目 `.env` 现有凭证及端点，实际模型为 `qwen3.7-flash`。共发出 6 次真实请求，6 次均返回用量，无重试、无本地规划兜底。仅运行已授权三例。

## 兼容性与参数

千问模型文档列明原生 Function Calling 与结构化输出均支持。现有 Agent 采用兼容 Chat Completions 的 JSON Object 模式和本地工具分派。本次运行前按文档确认模型默认开启思考，而 JSON 模式可能因此被拒绝。本次仅在请求中传 `enable_thinking=false`，并用 `max_completion_tokens=1190` 为官方说明的最多 10 Token 误差留出空间。六次均正常返回可被结构解析的 JSON。没有额外发送原生 Function Calling 探针。本地 Trace 中的工具来自 Agent 的实际分派。模型、端点、凭证、项目文件及结果验证器均沿用原配置。 [模型能力](https://platform.qianwenai.com/docs/models/qwen3-7-flash) · [思考模式](https://platform.qianwenai.com/docs/developer-guides/text-generation/thinking) · [Chat API 参数](https://platform.qianwenai.com/docs/api-reference/chat/openai-chat)

## 评分与诊断

| 用例 | 输入／输出 Token | 真实结果 |
| --- | --- | --- |
| BAS-01 | 1379／125 | 通过。模型选择 `simple_query`，生成全国无分组销售额 QueryPlan，日期为 `[2018-07-01, 2018-08-01)`。Agent 执行知识检索和 1 次 SQL，返回 1 行 **867,953.46 BRL**，匹配独立参考。 |
| FLT-02 | 1407／263 | 失败，首个偏差在规划。模型选对指标和月份，但把州筛选操作符写为 `=`，而 QueryPlan 允许 `eq`、`ne`、`in`。还添加了类目分组，原请求要两个类目合并后的去重总数。校验以 `invalid_filter` 拒绝，已检索知识，执行业务 SQL 0 次。冻结参考为 96；本轮没有产生实际查询值。 |
| CLR-07 | 1363／160 | 失败，首个偏差在意图。无历史范围仍被归为 `simple_query/new`，生成缺日期的计划后，校验才触发澄清。用户得到澄清、业务 SQL 为 0，但多做了知识检索和一次计划调用，未达到直接澄清的冻结要求。 |

按冻结评分为 1 通过、2 失败。模型参与意图和 QueryPlan；业务 SQL 与输出值仍来自现有安全执行器。FLT-02 的拒绝和 CLR-07 的零 SQL 能证明本次两处防护生效，较少样本无法推断完整 Pilot 成功率。

## Token 与费用

供应商实报输入 4,149、输出 548、合计 4,697 Token，缓存命中 0。按千问官方对应价格 ¥0.20／百万输入和 ¥0.80／百万输出估算为 **¥0.0012682**，按 2026 年 11 月 23 日中间价 6.7120 折合约 **$0.000189**。这是用量乘公开价的估算。运行汇总中的 `metered_usd=0.0012682` 来自特意高填的美元预扣费率，作用是守住 0.10 美元预算。两者都不代表供应商账单。 [千问定价](https://platform.qianwenai.com/docs/models/qwen3-7-flash) · [人民币汇率中间价](https://www.chinamoney.com.cn/chinese/bkccpr/index.html?tab=2)

## 运行证据

- Trace、Score、供应商用量、汇总位于 `data/logs/phase08c/qwen-smoke-20261123/`。
- Trace SHA-256 `b52b410c9cac5f285e58974f4b78739269e67a0d7f3bc406f312f2b36bc9b567`。
- Score SHA-256 `de44b23a0dd8c988831b7dd0b4ab4678ef207985bf2d9d1753bfd838b25d7bf5`。
- 源码 SHA-256 `1afa68a30fe14c738d1b066ddfd648af257c45bbfd166b0c262faf3b4146d36b`，Prompt 版本 `retail-planning-v2`，temperature 0。
- 冻结参考与 Phase 07 JSONL 哈希复核相同。历史 Trace 未改。
