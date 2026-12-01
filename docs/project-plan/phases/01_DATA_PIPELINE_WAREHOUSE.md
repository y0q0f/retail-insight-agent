# Phase 01｜Olist 数据接入、ETL 与本地数仓

## 目标

将公开 Olist CSV 转换为可重复构建、可校验的 DuckDB 本地数仓，供 Agent
查询。

## 数据与存储

用户手动下载文件到 `data/raw/olist/`。分层： - Raw：原始
CSV，不覆盖、不提交 Git。 - ODS：类型规范化后的 Parquet。 -
DWD：`fact_order_items`，粒度为 `order_id + order_item_id`。 -
DWS：按日、州、商品类目等聚合。 - ADS：Agent 可查询的受控分析视图。 -
数据库：`data/warehouse/retailinsight.duckdb`。

## 实现要求

1.  检查必需文件，缺文件时给出准确文件名。
2.  统一日期、数值、字符串类型；保留 Raw。
3.  DWD 关联 orders、customers、products、sellers
    和类目翻译；不得改变订单商品明细粒度。
4.  建立
    `ads_sales_daily`、`ads_sales_by_state`、`ads_sales_by_category`
    等受控视图（可调整命名，但必须文档化）。
5.  商品销售额按 delivered 订单商品行 `SUM(price)`，不含 freight。
6.  不把 payments 明细直接 JOIN 到 order_items 后汇总。
7.  缺失类目映射为 `UNKNOWN`，质量报告记录数量。
8.  构建脚本幂等；失败时不留下半成品或覆盖可用数据库。
9.  记录各文件行数、大小、各层行数、耗时、主键重复、空值、孤儿外键和数据库大小。

## 推荐模块

``` text
src/retail_insight_agent/data/
  readers.py
  transformations.py
  warehouse.py
  quality.py
scripts/build_warehouse.py
tests/unit/test_data_quality.py
tests/integration/test_warehouse_build.py
```

按现有结构调整，不要机械搬文件。

## 测试

-   缺文件、重复主键、坏日期、空类目。
-   DWD 行数与 order_items 对账。
-   JOIN 不放大金额。
-   重复运行构建结果一致。
-   用小型 fixture 测试，不依赖真实 Olist 文件。

## 验收

有真实数据时构建完整数据库并输出实测 data profile；没有数据时，fixture
测试可以通过，但必须明确完整构建未验证，不得编造行数。

## Codex 任务

只实现 Phase 01。先确认本地是否已有 Olist 文件，不要访问 Kaggle
或索要账号。先确定表粒度和 JOIN 路径，再实现
ETL、质量检查和数据字典。运行 fixture 测试，报告真实数据构建是否完成。
