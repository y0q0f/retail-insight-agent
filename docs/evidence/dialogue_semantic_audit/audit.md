# RetailInsight 多轮条件与语义泛化专项审计

审计日期为 2026 年 11 月 24 日（上海）。范围为现有 Streamlit、FastAPI、LangGraph、SQLite、两类规划入口、语义识别和查询执行边界。

## 结论

两个问题分别发生在**澄清条件的状态合并**和**自然语言到查询粒度的映射**。在本地模式下，「2018年8月」作为补答时，之前的指标和州分组没有传入当前规划。模型适配器的传输回放则证实，原问题能进入 Intent 请求，但后置证据校验只支持特定的补年格式，仍然无法据此确认指标与维度。增加模型上下文长度无法恢复服务器从未结构化保存的澄清状态。

语义侧存在两类不同后果。用户说「各个月的销售额」时被安全地拦在规划层；说「每个月卖了多少钱」时，系统漏掉时间粒度，也漏掉了分组提示，实际执行了一条全年总额 SQL。后者优先级更高，因为数值本身正确，业务答案却偏离了用户需求。

当前可复现的专项基线为 **24 个场景、37 轮，29 轮通过、8 轮失败，17 个场景全轮通过**。Chrome 同一会话复现了两个用户原例，也验证了按月问法的对照。所有本地评测均使用真实 Olist 数仓，模型路径仅做传输层 Mock，真实模型请求为 **0**。

## 执行证据与方法

- [专项用例](cases.jsonl) 使用用户原话和每轮验收条件。验收检查状态、分组、查询期间、具体筛选、指标、指定行数及澄清时零 SQL。用例集独立于冻结的 Phase 07／08 数据。
- [执行脚本](run_audit.py) 通过 FastAPI 的会话创建、聊天提交和请求轮询接口调用实际 LangGraph、规则规划器、校验器和 DuckDB。探针记录来自规划器和已提交 checkpoint 的数据，没有改变规划输出。重启实验复用独立临时 SQLite 文件。
- [本地完整 Trace](local-trace.jsonl) 含 37 轮及一条重启记录。每轮记录原话、有效规划输入、上一份已验证计划、API pending、规划阶段、最终路由、有效计划、工具参数、SQL 哈希与执行次数。会话标识用随机盐哈希，记录不含 API Key 或会话 Token。
- [模型传输回放](model-transport-trace.jsonl) 运行真实 ProviderPlanner 序列化、图路由和证据校验，只在发送请求的边界返回预设 JSON。其用途是验证上下文传输与服务判断，无真实模型准确率数据。
- [Chrome 真实交互记录](browser-replay.jsonl) 通过本机 8509 页面和 8007 API，同一会话连续提交四条消息，运行模式经 `/runtime` 验证为 `local`。
- 现有本地规划器和模型适配器测试共 **76 项通过**。专项审计脚本 Ruff 检查通过。
- 数据快照 SHA-256 为 `1cd24fcb88b1111388bf2e2c2f07ef2f34ce2f4ce4ecb3f536ce3ea3e31198c9`。用例文件 SHA-256 为 `d90dc128aa93d1430e7bcd8e11e488494a3e3ab42b449f4b83ad60572805d79b`。

本次专项用例用于定位当前已知缺陷，后续可作为回归。评估泛化增益时应另外留出未经调优的问法家族。

## 调用链与状态边界

| 层 | 目前保存及使用的内容 | 对专项问题的影响 |
| --- | --- | --- |
| Streamlit | `st.session_state` 保存会话凭证和会话列表。页面用 `/history` 取聊天记录，提交新问题时发送当前消息和会话凭证 | 页面能展示上一问，但不会把完整历史作为规划上下文；历史仍由 API 控制。 [Streamlit 主入口](../../../app/streamlit_app.py#L714) |
| FastAPI 会话 | `Sessions.data` 进程内保存 Token、历史、`resolved_message`、`pending_question`。本地模式按上一问做文本改写，模型模式仅在上一轮澄清时单独传 pending | 两种方式都没有保存已识别槽位和缺失槽位；未能合并的片段可以覆盖旧 pending。 [会话结构](../../../src/retail_insight_agent/api/sessions.py#L87) · [请求注入](../../../src/retail_insight_agent/api/sessions.py#L378) · [澄清状态写入](../../../src/retail_insight_agent/api/sessions.py#L475) |
| LangGraph／SQLite | `Agent.run` 以会话 ID 作为 `thread_id`。已通过的短查询会把 QueryPlan 摘要、证据和近期州写入检查点。部分多工具任务另保存分析上下文，成功的多工具任务会清理或重建查询摘要。澄清状态提前返回，待补槽位未进入这份摘要 | 同一会话的成功查询可继承；第一次查询遇到澄清时，SQLite 中还没有可继承的成功计划。待补问句走运行时参数，独立于检查点。 [Agent.run](../../../src/retail_insight_agent/agent/__init__.py#L57) · [SQLite 初始化](../../../src/retail_insight_agent/agent/__init__.py#L159) · [写入策略](../../../src/retail_insight_agent/agent/workflow.py#L716) |
| 规划与执行 | 当前输入 → `classify_task` → `merge_context` → 短路径的 QueryPlan 或长路径的 TaskPlan → 校验 → 工具。非交互短路径在规划前检索，交互模型短路径已先校验证据，可直接构造 QueryPlan | 本地分类直接返回澄清时，两种检索都没有机会修复语义。模型形状正确仍需独立核对用户证据。 [图路由](../../../src/retail_insight_agent/agent/workflow.py#L810) · [模型与有效计划比较](../../../src/retail_insight_agent/agent/workflow.py#L477) |

### A. 对话状态与参数合并

**本地补答丢失发生在分类前。** D01 第 1 轮显示 API 确实保存了「查询各个州的销售额」这个待澄清问句。第 2 轮，`resolve_query_follow_up` 只处理全历史及特定类目补答，其余交给只识别裸年份的 `resolve_sales_year`。完整年月 `2018年8月` 未触发改写，`classifier_input.effective_message` 只有字面补答，`pending_question` 与 `previous_plan` 均为空。分类返回澄清、SQL 计数为 0。澄清结束后，API 还把 pending 改成了「2018年8月」。D05 证明连续补「八月」「2018年的」也会丢失最初的指标和分组。 [本地改写规则](../../../src/retail_insight_agent/api/local_planner.py#L34) · [Trace D01、D05](local-trace.jsonl)

**成功查询后的继承也依赖识别方式。** D04 已在第 1 轮保存按州销售额 QueryPlan。第 2 轮规划输入确实带有 `previous_plan`，但独立年月未被识别为上下文变更，仍返回澄清。D06 用「只看前五名」「换成 2018 年 8 月，其他条件不变」则成功，保留原分组和 Top-N。D07 切换指标后保留州和时间，D08 的完整新问题没有带入上一轮 SP 筛选，D09 重置和 D10 跨会话隔离均通过。当前合并函数能区分补丁字段，但由分类先决定是否继承，且合并维度、替换维度与清空筛选分别受不同条件控制。 [本地上下文识别](../../../src/retail_insight_agent/api/context_patch.py) · [合并逻辑](../../../src/retail_insight_agent/agent/planning.py#L65) · [Trace D04、D06–D10](local-trace.jsonl)

**模型路径存在第二个独立阻塞。** 回放第 2 轮的模型 Intent 明确提出 `item_sales_amount` 和正确的 2018 年 8 月范围，ProviderPlanner 的输入也确实含原始 pending。随后 `ground_short_query` 只在裸年补日期并产生 `pending_text_sha256` 时，才用 pending 提取指标和维度。普通年月从当前输入取得日期，再从「2018年8月」自身取指标，结果为空，返回「请说明要查询的业务指标」。全程只有 Intent 阶段，零 QueryPlan 请求、零 SQL。无需猜测千问会怎么规划即可复现这个服务端边界。另见 `PlanningContext` 中的 `recent_states` 和 `previous_analysis`，它们用于部分确定性逻辑，未序列化为当前 ProviderPlanner 的独立字段。 [传输字段](../../../src/retail_insight_agent/evaluation/provider_pilot.py#L253) · [日期及 pending 语言证据](../../../src/retail_insight_agent/agent/provenance.py#L79) · [指标取证](../../../src/retail_insight_agent/agent/provenance.py#L278) · [模型回放](model-transport-trace.jsonl)

**重启存在 API 与检查点断层。** 重启隔离的 FastAPI 运行时后，旧凭证访问历史得到 HTTP 404。同一个 `thread_id` 的 SQLite QueryPlan 仍存在，测试直接调用 Agent 后成功继承范围和前五名限制。这解释了为什么持久化 SQL 状态和网页会话恢复会有不同表现。本次还未验证在同一服务仍运行时重新打开浏览器页面的凭证恢复，代码层可见前端只用 Streamlit 会话状态保存凭证。 [API 会话查找](../../../src/retail_insight_agent/api/sessions.py#L330) · [重启记录](local-trace.jsonl)

### B. 自然语言、语义路由与错误执行

1. **识别指标、时间范围和分组用了不同的词表。** 「卖了多少钱」是销售额别名，但分组兜底的判断依赖「销售额／订单数／客单价」等字面词。月份又有独立入口 `monthly_range`。S07「各个月的销售额」命中拆分提示，缺少 `order_month` 时澄清；S08「每个月卖了多少钱」仅命中指标，其余两处均未命中，变成 `dimensions=[]` 的全年总额。 [指标词表](../../../src/retail_insight_agent/query/language.py#L140) · [分组提示](../../../src/retail_insight_agent/query/language.py#L122) · [月份规则](../../../src/retail_insight_agent/query/language.py#L225) · [规划形状](../../../src/retail_insight_agent/query/language.py#L440)
2. **已有维度也存在句式缺口。** S05「州与州分别卖了多少钱」识别到拆分，却因分组语法无法消费「州与州分别卖了」返回澄清。S14「各品类」未映射到商品类目，S13「每个商品类别」能正确分组。S01–S04 的规则已覆盖量词变体、部分语序变化和口语指标。 [维度配置和语法](../../../src/retail_insight_agent/query/language.py#L96) · [Trace S01–S14](local-trace.jsonl)
3. **SQL 校验无法从合法的错误计划反推出用户意图。** `order_month` 是已实现的编译字段，校验器对月序列设独立分组和日期上限。S06、S09 成功返回 8 个有记录的月份，8 月为部分覆盖。S08 的总额查询也合法，所以需要在 SQL 前检查原始意图中的分组是否已表达进计划。查询按真实数据覆盖返回结果，未知月份不能自动当成零。 [月度 SQL](../../../src/retail_insight_agent/query/compiler.py#L13) · [月序列边界](../../../src/retail_insight_agent/query/plan_validator.py#L70)

真实 ODS 独立核对采用参数化只读查询，将已送达订单按订单 ID 关联商品行，再按客户 ID 关联买家州，直接核对州数、月份数及 `SUM(price)`。

| 左闭右开期间 | 州数 | 有记录月份 | 商品销售额 |
| --- | ---: | ---: | ---: |
| 2018-07-01 至 2018-08-01 | 27 | 1 | 867,953.46 BRL |
| 2018-08-01 至 2018-09-01 | 26 | 1 | 838,576.64 BRL |
| 2018-01-01 至 2019-01-01 | 27 | 8 | 7,218,125.12 BRL |

```sql
SELECT COUNT(DISTINCT customer_state),
       COUNT(DISTINCT DATE_TRUNC('month', order_purchase_timestamp)),
       SUM(price)
FROM ods.orders
JOIN ods.order_items USING (order_id)
JOIN ods.customers USING (customer_id)
WHERE order_status = 'delivered'
  AND order_purchase_timestamp >= CAST(? AS DATE)
  AND order_purchase_timestamp < CAST(? AS DATE)
```

## 分类结果与全部失败轮次

| 类别 | 场景数 | 轮次通过数 | 失败轮次 |
| --- | ---: | ---: | --- |
| 澄清补槽与时间独立补答 | 5 | 7/11 | D01.2、D04.2、D05.2、D05.3 |
| 已确认范围的显式继承、覆盖及重置 | 4 | 10/10 | 无 |
| 会话隔离 | 1 | 2/2 | 无 |
| 州维度改写 | 5 | 4/5 | S05 |
| 月份维度改写 | 4 | 2/4 | S07、S08 |
| 类目维度改写 | 2 | 1/2 | S14 |
| 总额及能力边界 | 3 | 3/3 | 无 |

| 轮次 | 首个偏差 | 实际结果 | SQL |
| --- | --- | --- | ---: |
| D01.2「2018年8月」 | API 未把完整年月合并到待补问题 | 要求重填指标与时间 | 0 |
| D04.2「2018 年 8 月」 | 分类未把独立年月判为对已确认计划的时间修改 | 虽有 `previous_plan`，仍要求重填指标与时间 | 0 |
| D05.2「八月」 | API 未填入月份槽位，也未保留上轮业务原意 | 重问指标与时间，pending 变为「八月」 | 0 |
| D05.3「2018年的」 | 当时只剩「八月」可供补年 | 改写为「2018年八月」，指标和州分组仍缺失 | 0 |
| S05「州与州分别卖了多少钱」 | 通用分组语法未识别维度 | 提示明确维度 | 0 |
| S07「各个月的销售额」 | 月度表达未进入月份粒度 | 提示明确维度 | 0 |
| S08「每个月卖了多少钱」 | 月度粒度和分组提示同时漏识别 | 合法执行全年聚合，返回 7,218,125.12 BRL | 1 |
| S14「各品类的销售额」 | 业务别名未映射到商品类目 | 提示明确维度 | 0 |

## 技术选型与分阶段改造

| 优先级 | 方案和改动位置 | 选择依据及预期收益 | 验收 |
| --- | --- | --- | --- |
| P0 | **Context Engineering 与结构化对话状态。** 在现有 LangGraph State／SQLite 增加有版本的 `pending_scope`，与 `last_confirmed_scope` 分开。每个槽位记录状态和来源，支持指标、日期范围或尚不完整的年月、时间粒度、业务维度、筛选、排序及数量。将统一合并节点放在规划前。只补答缺失或显式修改的槽位；遇到全新问题、重置、取消时按明确规则切换。调用侧复用 `context_patch` 和已验证条件。 | 直接解决 D01、D04、D05 与模型回放。先统一需要传递的内容，再讨论模型效果。检查点适合保存线程内的图状态；API 会话与凭证仍需明确定义生命周期。 [LangGraph 持久化](https://langchain-ai.github.io/langgraph/cloud/concepts/threads/) | D01–D10 全轮通过；裸年月、分步年月、纠错、清空和换指标逐槽可追踪；澄清零 SQL；同会话上下文用于同会话 |
| P0 | **先保留粒度，再决定路由。** 统一表示时间窗、时间粒度、业务维度、筛选和排序。复用已有指标 YAML、实体字典、日历解析和 QueryPlan 约束。下游验证「用户要求拆分」与 QueryPlan 分组一致；对歧义提示具体范围。 | 直接覆盖 S05、S07、S08、S14 的失败机制。日期窗口和月份粒度是两个槽位。将多路语言证据统一后，可检查口语指标、分组动作和维度在不同语序中组合出现。 | 对语义相同的问法比较规范化计划、SQL 结果和数字。S08 一类静默错误为零；明确全国合计、跨州过滤合计、单品和渠道限制用例保持正确 |
| P1 | **受约束的 Query Rewrite 和 Semantic Routing。** 共享输入结构为原话、当前 pending、已确认范围和本轮明确操作。确定性合并优先；在已授权模型模式中，规则无法确定时由现有 Planner 提议结构化槽位补丁，输出引用或文本证据。模型给出候选意图，后端继续审核权限、口径和粒度，使用现有图路由、SQL 校验与工具预算。 | 文本拼接容易在连续补答后丢失原问题。结构化改写可处理只改一项和语序变化。现有模型适配器足以先验证，额外 Agent 和全文历史召回会扩大实验变量。 | 分开统计原始规划正确、校验后成功、错误计划安全拦截和错误执行。记录每轮状态 delta、已合并范围、选择原因、校验失败阶段和模型拒判。对空结果、超时和显式模式切换覆盖端到端回归 |
| P1 | **会话恢复与可观测性。** 明确 API 会话、历史、凭证和 LangGraph checkpoint 的权威来源及同一生命周期。若产品要求重启恢复，沿用 SQLite 将待补状态、所有权和历史恢复所需索引持久化，凭证只保存不可逆校验材料，并让过期／删除联动清理。 | 重启实验已证明单有 checkpoint 无法恢复网页会话。区分浏览器重连、API 重启、会话过期后可测试的行为。 | 重启后原授权会话能续接待补槽位；过期、删除或错误 Token 无法恢复。任意一轮能说明从哪个请求继承了哪个字段 |
| P2 | **Embedding 与 Dynamic Few-shot 作为对照实验。** 优先把检索接到需要候选语义的环节，按意图／粒度／实体筛选少量已验证开发样例。先跑无样例、词法检索，再跑混合检索；保留反例和拒判。 | 当前 Retriever 在 `embedder=None` 时走 BM25，默认运行入口未注入 embedder；且分类早于检索。Embedding 可帮助候选召回，不能确认两段日期、否定、单品和类目的区别。动态示例适合待状态和校验稳定后测增量。 [现有 Retriever](../../../src/retail_insight_agent/semantic/retriever.py#L36) · [Snowflake 已验证查询机制](https://docs.snowflake.com/user-guide/snowflake-cortex/cortex-analyst/verified-query-repository) | 固定同一模型、Prompt 基线、数据快照和问法划分。测槽位命中、路由准确、误继承、静默错查、弃答、延迟和每成功任务 Token。开发例不得包含保留问法或其改写。真实调用单独申请预算 |

实施顺序为先落结构化状态及粒度校验，接着验证已有模型对同一输入结构的增量，最后测试示例检索。先把重启是否需要恢复作为产品语义定清楚，再做会话凭证持久化。验收以本专项已知失败全部回归、Phase 07 冻结集零退化、独立未见问法集单独披露以及权限／澄清零 SQL 为门槛。当前证据仅支持定位缺陷和验证控制组，改造收益要在同数仓、同模式、同测试划分上重测。

## 复现

在仓库根目录运行，输出路径须为新文件。脚本默认使用项目现有 Olist 快照和索引，将检查点放在临时目录。

```bash
uv run --no-sync --no-env-file python docs/evidence/dialogue_semantic_audit/run_audit.py /tmp/retail-dialogue-local.jsonl
uv run --no-sync --no-env-file python docs/evidence/dialogue_semantic_audit/run_audit.py /tmp/retail-dialogue-model-replay.jsonl --model-replay
uv run --no-sync --no-env-file pytest -q tests/api/test_local_planner.py tests/api/test_llm_mode.py
uv run --no-sync ruff check docs/evidence/dialogue_semantic_audit/run_audit.py
```

本阶段只新增专项测试、观测脚本、Trace 和报告。业务代码、Prompt、SQL 安全规则及原冻结数据维持原样。无公网模型试跑、Token 性能评估或上线收益估算。
