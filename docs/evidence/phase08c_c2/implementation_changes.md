# C-2B 实现记录

| 文件 | 变更 |
| --- | --- |
| `src/retail_insight_agent/evaluation/provider_pilot.py` | Prompt 升级到 `retail-planning-v3`。区分必要范围与可选条件，解释合计查询、筛选形状、合法操作符和澄清时机。为第二次请求附上已确认范围。 |
| `src/retail_insight_agent/agent/models.py`、`planning.py`、`runtime.py` | Intent 兼容新增日期字段。复用 QueryPlan 表达经过检查的范围，独立检查必填槽和两阶段指标、日期一致性。状态仅在本轮有效。 |
| `src/retail_insight_agent/agent/workflow.py` | 对显式采用新契约的模型适配器在路由到知识检索前执行必要范围检查，使用既有 clarify 动作。新任务不继承，已有范围仅供明确追问。 |
| `scripts/run_llm_pilot.py` | 仅规划路径使用同样的范围门禁和两次决策一致性检查，保留实际意图，评分使用最终澄清动作及原因。 |
| `src/retail_insight_agent/evaluation/business_trace.py` | Trace 保留模型报告的日期槽并转发模型契约标记。历史 Trace 不更改。 |
| `tests/api/test_llm_mode.py` | 扩展模型传输测试，覆盖完整范围、明确复合筛选、缺日期、缺指标、非法日期、二次改写范围及跨会话边界。 |

这次修改由 C-2A 的 FLT-02 执行／澄清不稳定和 CLR-07 部分校验过晚驱动。Prompt 不引用冻结问题文本或 ID。短查询保持既有模型调用顺序和上限，全部 QueryPlan 仍进入原业务校验和 SQL 执行链。多步任务沿用原 TaskPlan、工具参数、依赖、预算与安全规则。无网络重试、换模型、换供应商或备用规划器。
