# Phase 05 开发记录

日期为 2026-11-22。复用 Phase 03 的指标定义、QueryPlan、SQL 安全与只读 DuckDB，沿用 Phase 04 的路由、工具预算和 SQLite 状态管理。

## 业务能力

| 指标 | 两期总体对比 | 买家州贡献 | 商品类目贡献 | 卖家贡献 |
| --- | --- | --- | --- | --- |
| 商品销售额 `item_sales_amount` | 支持 | 支持 | 支持 | 支持 |
| 去重订单数 `completed_order_count` | 支持 | 支持，两期分别对账 | 仅总体对比 | 仅总体对比 |
| 商品销售客单价 `item_sales_aov` | 支持 | 仅总体对比 | 仅总体对比 | 仅总体对比 |

同一订单可跨商品类目或卖家。去重订单数的州归属来自 Phase 01 已核验的一订单对应一订单级客户记录。实际 Olist 用 [2016-01-01, 2018-01-01) 和 [2018-01-01, 2019-01-01) 核对，27 个州成员的分组计数和两期独立全局计数 43,695 与 52,783 一致，三个对账误差均为零。客单价按各期总体范围分别重新计算。

`analysis/calculation.py` 计算差值、变化率和净变化份额，使用 Decimal。两期按成员并集对齐，缺侧取零，保留 UNKNOWN。独立核对基期、报告期和差值，默认绝对容差 0.000001，默认相对容差 0.000000000001，取两者按金额换算后的较大值。总变化的绝对值不超过 0.000001 时贡献率留空，基期为零时变化率留空。总体值为空时保留原有 SQL 空值语义。对账失败可查看分组差值，贡献率留空。Top-N 只限制对账后的展示，按绝对差值降序。最大增加和减少代表成员差值方向，贡献率以总净变化为分母。

## 工具集成与证据

- `analysis/models.py` 和 `analysis/service.py` 提供可独立调用的 `analyze_metric_change`、分析输入输出、确定性说明，以及来源 SQL、视图、耗时、行数和快照证据。
- `config/metrics/` 与 `semantic/registry.py` 显式保存可拆解维度。规划器从当前注册表获得支持矩阵和工具 Schema。
- `agent/` 允许两期对比和贡献任务调用该工具。工具引用只接受本轮前序 `query_data` 的步骤 ID，须包含在 `depends_on` 中。预检核对指标、两期范围、筛选、维度和角色，拒绝限行查询、重复引用、外部引用、其他工具及手填数据。运行时以内存中的已完成查询结果计算并核对同一快照。分析步骤复用查询结果，SQL 次数仍按前序查询统计。修复时不能增加会截断分组的 LIMIT。
- `tests/analysis/` 和 `tests/agent/test_attribution.py` 验证数值、边界、业务能力、证据、结果引用与预算。现有 Agent 测试按新增工具注册状态更新了预期，Phase 06 未注册工具的拒绝测试继续有效。

## 真实 Olist 复核

使用现有真实 DuckDB 的临时副本安装 Phase 03 投影视图。分析全程通过 Phase 03 只读工具执行。

| 指标 | 2018 年 6 月 | 2018 年 7 月 | 变化 |
| --- | ---: | ---: | ---: |
| SP 州商品销售额（BRL） | 340,596.94 | 321,647.25 | −18,949.69（−5.56%） |

两期各返回 63 个类目，对齐后为 65 个。基期、报告期与差值的对账误差均为 BRL 0.00。最大减少来自 `bed_bath_table`，差值 BRL −10,634.74，占净下降约 56.12%。最大增加来自 `telephony`，差值 BRL +6,024.16，抵消净下降，净变化份额约 −31.79%。`UNKNOWN` 纳入对账。以上是销售额变化的描述性分解。四条参数化 SQL、两期范围、SP 筛选、分组结果与容差见 [复核证据](../evidence/phase05_olist_sp_sales.json)。

从仓库根目录复算。

```bash
uv run --offline --no-env-file python - <<'PY'
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from retail_insight_agent.analysis import AnalysisRequest, analyze_metric_change
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view

root = Path.cwd()
with TemporaryDirectory() as temporary:
    database = Path(temporary) / "retailinsight.duckdb"
    copyfile(root / "data/warehouse/retailinsight.duckdb", database)
    install_query_view(database)
    result = analyze_metric_change(QueryTools(database, root), AnalysisRequest(
        metric_id="item_sales_amount",
        baseline_time_range={"start": "2018-06-01", "end": "2018-07-01"},
        current_time_range={"start": "2018-07-01", "end": "2018-08-01"},
        filters=[{"field": "customer_state", "operator": "eq", "value": "SP"}],
        dimension="product_category",
    ))
    print(result.model_dump_json(indent=2))
PY
```

## 测试与 Phase 06 接入

| 检查 | 结果 |
| --- | --- |
| `uv run --offline --no-env-file --no-cache --no-sync pytest -q tests/analysis/test_calculation.py` | 17 项确定性计算测试通过 |
| `uv run --offline --no-env-file --no-cache --no-sync pytest -q` | 全量 203 项通过 |
| Mock Agent 端到端 | 销售额拆解执行 4 次只读 SQL 和 1 次分析。客单价仅执行 2 次 SQL 并返回不可加说明。非法引用、截断、输入伪造、异常修复及超预算在测试中受控 |
| Phase 05 修改范围的 Ruff 检查和格式检查 | 通过 |
| `ruff check .` | 既有千问脚本仍报告导入排序 I001 |
| `git diff --check` | 通过 |

分析结果 Schema 和端到端证据满足 Phase 06 接入条件。分组超过当前查询行数或数据大小限额时返回资源错误。现有 SQLite 会话只保存结果引用，本轮完整结果由调用方接收。Phase 06 消费结构化分析结果时需保留空值、对账状态、净变化份额及来源证据。验收使用 Mock 规划器，真实 Olist 查询也由确定性工具完成。
