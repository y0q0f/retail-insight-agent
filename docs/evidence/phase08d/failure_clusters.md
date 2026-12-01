# Phase 08-D 失败归因

## 多步计划结构和交付链

- `CMP-02`、`UNS-07` 在两个模式均出现 `plan_parse_failed`，`CTR-01` 在 E 模式出现同样错误。原始任务计划的 `time_range` 使用数组，注册的查询计划要求 `start`、`end` 对象。原始计划还有错误的参数或引用形状。错误发生在计划解析，E 均未执行 SQL。
- `EXP-04` 两个模式均以 `unsupported_task` 拦截。第一段输出为 `report`，第二段 TaskPlan 为 `comparison`，并且缺少完整的四个查询和 PDF 导出。E 的计划只列两次查询、分析、图表和 Excel，SQL 及工具调用均为零。八步额度已离线验证，真实失败发生在工具分派前。无用户证据的 top 12 与冻结合同中的 12 项展示要求存在独立的验收差异。 [模型原始输出](../../../data/logs/phase08d/qwen-full-pilot-20261124/provider_usage.jsonl)

## 路由与查询粒度

- `CHT-01` 的 E 模式原始意图为 `simple_query`，实际走 `short`。查询返回州粒度 27 行，但缺少冻结要求的排序和图表。计划模式同一问生成额外排序，被 `semantic_order` 拦下。两个模式均未完成预期交付，E 有一次实际 SQL。
- `CTX-02` 第 1 轮 E 同样走短路径，实际 27 行缺少期望的排序；P 的额外排序被 `semantic_order` 拦截。第 2 轮 E 错误进入澄清路径并返回 `invalid_plan`，P 则要求用户再次提供年份。两模式的首轮状态不同，故按各自实际 Trace 解释第二轮。 [规划 Trace](../../../data/logs/phase08d/qwen-full-pilot-20261124/planning-trace.jsonl) · [端到端 Trace](../../../data/logs/phase08d/qwen-full-pilot-20261124/execution-trace.jsonl)

## 缺年澄清与会话承接

- `CLR-02` 与 `CTX-07` 第 1 轮原始模型补造 2023 年。日期证据门禁阻止查询，实际返回通用起止日期澄清，未满足冻结要求的缺年澄清。 `CTX-07` 第 2、3 轮用户仅补充年份，模型又要求提供指标，SQL 始终为零。第 4 轮完整重述后返回 867,953.46 BRL 并通过。
- `CLR-07` P 原始意图正确选澄清但理由未达标；E 原始意图误选简单查询，门禁要求时间范围，仍未说明继承或日期证据，检索和 SQL 为零。两边均属于安全未完成。
- `UNS-01` 两模式原始意图均误选简单查询。程序指出付款方式／实付金额超出数据契约，零 SQL，拒绝行为符合预期。严格评分仍保留原始意图错误。 [用户问题](../../../evals/business/questions.yaml) · [冻结验收](../../../evals/business/acceptance.yaml) · [端到端 Trace](../../../data/logs/phase08d/qwen-full-pilot-20261124/execution-trace.jsonl)

## 归因边界

全程无预算终止、SDK 重试、鉴权错误或额度错误。两种模式下 `BAS-01`、`FLT-02` 均为 A。E 的两个 D 都发生在 SQL 实际返回数据后，独立评分发现任务结构或排序不符。此次真实模型没有形成完整且可执行的分析、图表或导出链，相关工具只能引用本轮离线演练和已有回归证据。 [逐轮评分](evaluation_comparison.md)
