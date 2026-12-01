# Phase 03 开发记录

日期为 2026-11-22。

## 复查与实施

Phase 01 已提供商品行事实表和四个销售 ADS 视图。Phase 02 已提供指标 YAML、关系注册表、DuckDB Catalog 和混合检索。既有 39 项测试在开发前通过。核对了本地真实数仓的 Catalog。现有 ADS 只含销售额，去重订单数和客单价需要保留订单号，因此新增由事实表投影得到的 `ads.ads_query_order_items`。它沿用已验收的商品行粒度、关联结果和 `UNKNOWN` 规则，节点执行时无需自行 JOIN。

- `query/models.py` 和 `query/plan_validator.py` 定义 Pydantic 计划、输入输出、日期和过滤校验及结构化错误。
- `query/compiler.py` 复用指标注册表的 compiler key、维度、固定过滤和时间字段，编译销售额、去重订单数和客单价。
- `query/sql_validator.py` 和 `query/executor.py` 提供 SQLGlot 检查、运行时限额和参数化只读查询。
- `query/service.py` 提供 `QueryTools.query_data`、`QueryTools.get_metric_definition` 与接入 Phase 02 检索器和注入式规划器的 `query_question`。DuckDB 绑定或解析错误可尝试重新生成计划一次。格式、权限、资源、配置、额度和鉴权失败立即返回。
- `query/views.py` 和 `scripts/install_query_views.py` 提供本地视图安装。每次重建数仓后，运行 `uv run --no-env-file python scripts/install_query_views.py --database <warehouse.duckdb>`，再实例化查询工具。
- `tests/query/` 提供计划、编译、执行和 Mock 验收。依赖增加 SQLGlot 30.33.0。

## SQL 安全与结果证据

运行路径只接收业务计划。SQLGlot 按 DuckDB 方言解析，校验单条编译器 SELECT 的结构、AST 节点、列、占位符、唯一 ADS 白名单和行数限制。当前编译器仅生成单视图 SELECT，查询工具拒绝 CTE、JOIN、任意函数、表函数、星号、写语句与多语句。有需要的关联已经由 Phase 01 在事实表中完成。

执行前核对 ADS 视图定义，使用 DuckDB 只读连接并锁定设置，关闭外部访问及扩展自动安装和加载。默认每次尝试 3 秒、最多 500 行、行数据 JSON 编码最多 1,000,000 字节。DuckDB 使用 2 个线程、128 MB 内存配置，并禁用临时文件溢写。超时请求通过 DuckDB interrupt 中断。无显式 Top-N 时，超过返回行数上限会报资源错误。输出包含占位符 SQL、参数字段与类型、查询范围、来源视图、耗时和本地快照标识。空结果保留数据库的空值语义，空范围下订单数为 0，销售额与 AOV 为 NULL。

## 验收结果

| 命令或检查 | 实际结果 |
| --- | --- |
| `UV_NO_ENV_FILE=1 uv --no-cache sync --locked --offline --extra vector --extra embedding` | 成功 |
| `uv run --offline --no-env-file --no-cache --no-sync pytest -q` | 123 项通过，其中 Phase 03 共 84 项 |
| `pytest -q tests/query/test_nl2sql_acceptance.py` | 21 条手写问题均通过 Mock 规划、真实检索代码和合成 DuckDB 执行，与手算 fixture 预期一致。验收保留了无效 JSON、未知指标、需澄清、失败重试和配置类失败用例 |
| 在合成测试数据库上运行安装脚本，再从 Python 直接调用工具 | 返回销售额 BRL 90.90、SQL 证据与正确 ADS 来源 |
| `ruff check src/retail_insight_agent/query scripts/install_query_views.py tests/query` 及同范围 `ruff format --check` | 通过 |
| `ruff check .` | 仍报告既有千问脚本的导入排序 I001 |
| `git diff --check` | 通过 |

## Phase 04 接入条件

两个工具和 Mock 链路满足 Phase 04 接入条件。正式初始化时须先安装 ADS 查询视图，并为自然语言入口提供规划器。执行验收均在合成库完成，真实数仓仅核对 Catalog。本阶段未调用千问。超时采用数据库中断，内存限额是 DuckDB 配置。快照标识用于检测本地文件变化，依赖本地仓库的文件元数据和受信构建流程。
