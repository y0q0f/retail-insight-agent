# Phase 08-B-2A / 2B 改动清单

| 模块 | 改动 | 对应问题 |
|---|---|---|
| `evaluation/business_score.py` | 分开判定分类、最终澄清路由和原因，独立维持工具和 SQL 检查 | G5～G8 |
| `api/query_language.py`、`api/local_planner.py`、`api/main.py` | 依指标注册表与业务别名组合提取日期、买家州、类目、卖家、分组、排行及数量。将结果交给现有 QueryPlan。澄清提示针对缺项和已知边界 | G1、G2、G5、G6、部分 G7 |
| `evaluation/business_dataset.py`、`scripts/run_business_evaluation.py` | 按开发集选择后加载问题、验收和参考结果，保留原有文件校验。记录评分版本和源码 SHA-256 | 分集保护和重复回归 |
| `evaluation/business_trace.py`、`evaluation/business_runner.py` | 评测可注入规划器，采集实际规划、执行和用量。默认继续使用本地规划器。供应商预算耗尽或超时停止后续样本 | 离线对比和可选试跑 |
| `evaluation/provider_pilot.py`、`scripts/run_llm_pilot.py` | 可选模型适配、规划与端到端试跑、输入和输出预算、预检与授权检查 | 真实规划尚待授权 |
| `tests/api/test_local_planner.py`、`tests/evaluation/test_business_acceptance.py`、`test_clarification_scoring.py`、`test_provider_pilot.py` | 自然语言变体、空范围、组合分组、限行、错误澄清、选集隔离和注入传输测试 | 定向防回归 |

业务聚合、SQL 编译器、AST 白名单、只读 DuckDB、权限和限额沿用已有实现。演示按钮、现有年份补答、SP 类目短句和历史会话行为继续由已有路径处理。本轮未改变冻结的 Phase 07 或 Phase 08-A 数据与分数。新运行目录为 `data/logs/phase08b2/`。
