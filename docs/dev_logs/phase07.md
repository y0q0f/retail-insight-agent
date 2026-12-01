# Phase 07 开发记录

## 参考答案独立性与确定性评分审查

本次覆盖正式评测集固化前的审查。业务问题、逐轮预期条件、参考 SQL 与绑定、Mock 回复分别保存在 `evals/review/`。参考执行器直接读取 SHA-256 固定的 Olist DuckDB ODS 表，独立执行只读 SQL，保存完整返回行和复核证据。评分器只读取传入的冻结参考值，通过 `Agent.run` 取得实际值。参考计算与评分器均无需模型请求。

参考审查命令如下。JSON 写到工作区外的临时文件，作为本次取数证据。

```bash
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/audit_evaluation_reference.py > /tmp/retail-phase07-ods-audit.json
```

- 数据文件 SHA-256 为 `1cd24fcb88b1111388bf2e2c2f07ef2f34ce2f4ce4ecb3f536ce3ea3e31198c9`。审查输出两次重放逐字节一致，SHA-256 为 `d62010030eb478d96eede6b059597764183ad77fe6ed4b0c79f41133bc67ab96`。
- 核查了开发集 20 条和保留集 10 条，共 36 轮。47 次参考查询保存了 308 行。3 轮澄清或拒绝声明零业务 SQL。36 份 Mock 回复另行通过静态 Schema 校验。
- 6 组主键重复检查与 4 组必需关联孤儿检查均返回零。ODS 左关联核查有 1,627 个全量商品行没有英文类目，类目查询按数据契约归入 `UNKNOWN`。
- 参考样例包括 2018 年 7 月全国商品销售额 BRL 867,953.46，2018 年 6 月全国已送达订单数 6,099，2018 年 7 月 SP 州商品客单价约 BRL 118.470442/单。
- 3 个支持贡献拆解的用例均对账通过，1 个客单价类目贡献用例预期仅返回两期总体对比。SP 州 6 月至 7 月商品销售额从 BRL 340,596.94 变为 BRL 321,647.25，净变化 BRL −18,949.69，65 个对齐类目参与全量对账。

## 测试证据

```bash
uv run --offline --no-env-file --no-cache --no-sync pytest -q tests/evaluation
uv run --offline --no-env-file --no-cache --no-sync pytest -q
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/evaluation tests/evaluation scripts/audit_evaluation_reference.py
```

评测模块有 17 项测试通过，全量 238 项通过，Phase 07 范围 Ruff 通过。合成数仓中，正确对照通过。故障注入将含运费、不去重、右闭区间、SP 替换成 RJ 的错误查询结果注入实际端，四例均触发数值断言。篡改贡献后，分析、图表、Excel 和 PDF 的内容断言均失败。隔离测试核对参考序列化内容和数仓 SHA-256，两个值在注入前后均一致。

中途的正确对照曾暴露旧草稿多列了一个工具。当前多步骤路由直接构建 TaskPlan，测试预期按图边更新后通过，生产工作流保持原状。

## 待确认

正式 JSONL、烟雾/快速/核心 Agent 评测及其分数等待用户确认。Trace、Token 成本统计和 A/B/C 仍待后续开发。此批验证使用合成测试中的 Agent 和参考侧真实 Olist 只读查询。未执行真实模型调用或新增浏览器验收。

## 正式数据集固化

本轮发布本地数据集 `retailinsight-core-v1.0.0`。文件为 `evals/datasets/agent_cases.jsonl`，SHA-256 为 `443e71d6b3afc1a3e63ce2459806f103a48f9ebed2e36975c1cd3bde889ab2c4`。同目录的 `agent_cases.manifest.json` 记录数仓版本、数仓及四份 YAML 的 SHA-256、分集分布和烟雾子集 ID。

生成及复验命令如下。

```bash
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/freeze_evaluation_dataset.py
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/freeze_evaluation_dataset.py --check
uv run --offline --no-env-file --no-cache --no-sync pytest -q tests/evaluation/test_reference.py tests/evaluation/test_scoring.py
uv run --offline --no-env-file --no-cache --no-sync ruff check scripts/freeze_evaluation_dataset.py src/retail_insight_agent/evaluation/dataset.py
```

30 条记录逐条回读通过 Schema 校验。47 份查询证据的 SQL、参数、列、完整结果、数仓哈希和容差均与重新执行的 ODS 参考证据一致，共 308 行。8 份分析值与独立参考计算一致，3 轮澄清或拒绝声明零业务 SQL。烟雾 5 条和快速回归 20 条均仅从开发集选取。保留集 10 条只做了固化和完整性校验。参考及评分单元测试 10 项通过，本轮修改范围 Ruff 通过。

等待确认后再进行 Agent 烟雾、快速回归和完整核心评测。Trace、Token 成本及 Schema 对照实验仍待后续实施。

## Agent 离线评测

已按顺序跑完冻结数据集的烟雾、快速回归和核心评测。烟雾 5/5、快速回归 20/20、核心 30/30，核心包含开发集 20/20 和保留集 10/10。使用真实 Olist 数仓和本地 Mock 规划器。新增 `scripts/run_evaluation.py`，三个阶段的逐条证据及摘要已回读核对，脚本 Ruff 检查和格式检查均通过。失败记录、指标分母、数据集 SHA-256 和复现命令见 [正式离线评测报告](../evidence/phase07_offline_evaluation.md)。
