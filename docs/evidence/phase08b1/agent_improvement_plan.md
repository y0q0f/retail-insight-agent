# Phase 08-B-1 Agent 改进计划

本阶段只分析和规划。拟按下列顺序实施，每一步都应能用冻结开发用例和原始 Trace 对照。预期指标均待实测。

| 优先级 | 对应失败 | 下一阶段拟改动 | 预期改善的指标与验收 |
|---|---|---|---|
| **P0 · 拆开意图和最终澄清** | CLR-07/1、SES-03/2 | 评分器独立检查业务意图、是否追问、最终路由、澄清原因、工具和 SQL 次数。允许查询型追问最终需要澄清。新增结构化原因码和未到达阶段标记，保留旧报告及评分版本。修改位置见 [业务评分](../../../src/retail_insight_agent/evaluation/business_score.py#L62) · [无上下文分支](../../../src/retail_insight_agent/agent/workflow.py#L177) · [Trace](../../../src/retail_insight_agent/evaluation/business_trace.py#L60)。 | 澄清误报数、阶段归因正确性。用两条实测 Trace 和反例校验。无上下文的正确澄清应通过，通用演示提示和意外执行 SQL 的澄清继续失败。 |
| **P1 · 共用语义字段和能力边界** | BAS-02/1、BAS-03/1、FLT-02/1、RNK-05/1、GRP-04/1、CLR-01/1～CLR-05/1、SES-04/1–2、UNS-01/1～UNS-05/1、EDG-07/1 | 复用现有指标注册表与别名。分开建模指标、日期、实体与筛选、分组和排序。为缺字段、非法值、不支持请求定义可观测原因。使用经过注入和预算约束的规划接口，避免对单条失败追加匹配分支。保留本地模式。修改位置见 [本地规划器](../../../src/retail_insight_agent/api/local_planner.py#L70) · [语义注册](../../../src/retail_insight_agent/semantic/registry.py#L80) · [规划器接口](../../../src/retail_insight_agent/agent/planning.py#L21) · [QueryPlan 校验](../../../src/retail_insight_agent/query/plan_validator.py#L40)。 | 意图、参数、条件组合与排序准确率，针对性澄清率、明确拒绝率。用同义输入和组合变体验证。越出数据契约维持零业务 SQL。 |
| **P2 · 工具协同与知识回答** | CMP-02/1、CMP-05/1、CTR-03/1、CHT-04/1、EXP-02/1、MUL-03/1、MUL-07/1、UNS-07/1、KNO-02/1～KNO-05/1 和 KNO-07/1 | 使用合法 QueryPlan 组装两期角色和受限步骤，预检工具依赖、预算、可加性、来源匹配。对独立知识问题验证并补齐检索结果呈现与来源。复用已通过验收的 SQL、分析和报告工具。修改位置见 [多步验证](../../../src/retail_insight_agent/agent/workflow.py#L340) · [引用校验](../../../src/retail_insight_agent/agent/tools.py#L174) · [分析服务](../../../src/retail_insight_agent/analysis/service.py) · [API 呈现](../../../src/retail_insight_agent/api/sessions.py#L24)。 | TaskPlan 可用率、工具和引用正确率、定义及知识证据覆盖、对账和交付一致率。先证明计划实际生成，再核对数值。图表或州对比逻辑的业务等价做法应另行审定，不改冻结标准。 |
| **P3 · 上下文变更与失败恢复** | CTX-02/2、CTX-03/2、CTX-04/2、CTX-05/2、SES-04/2 | 先使首轮建立查询范围，再测试按原话改月、换州、清空筛选、替换分组。Trace 区分上一轮有效范围、当前补丁和合并后的 QueryPlan。评测禁止用预期计划填充首轮。修改位置见 [API 会话](../../../src/retail_insight_agent/api/sessions.py#L139) · [QueryPlan 合并](../../../src/retail_insight_agent/agent/planning.py#L36)。 | 首轮成功率、字段继承和覆盖正确率、澄清后恢复率。CTX-01、CTX-07、SES-02 作为必须保留的正向回归。SES-03/2 继续验证隔离。 |
| **P4 · 独立验收阻塞用例** | CHT-05/1、SES-01/2、SES-05/1、SES-07/2 | 在夹具中分别制造请求重叠、受控超时与 SQLite 重开。日粒度需业务范围单独批准，同步计划 Schema、查询层与数据契约。修改位置见 [业务驱动](../../../src/retail_insight_agent/evaluation/business_runner.py#L56) · [查询计划模型](../../../src/retail_insight_agent/query/models.py#L45)。 | 异常路径的可测覆盖、资源边界与会话恢复判定。未达到执行条件的用例保持阻塞，避免误认为通过或工具失败。 |

## 回归与保护

1. 保持问题、验收、参考和数据哈希不变，给未来评分器及执行模式单独版本。保留原始评分、逐轮 Trace、失败例和同版本前后差异。
2. 先重跑失败用例及其必要前序轮，再跑对应类别、开发集和 Phase 07 离线回归。30 条保留集继续隔离，最终验收前不参与调整。
3. 分别报告意图、计划、SQL、分析、交付、呈现的适用分母；首因修复后首个偏差移到下游，应记录为阶段迁移。
4. 真实模型只按 [试运行计划](llm_pilot_plan.md) 在独立授权后执行。模式间的数值分别报告。
