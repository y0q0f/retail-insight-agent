# Phase 02｜业务语义层与 Schema RAG

## 目标

构建可维护、可版本化的业务知识源，并检索与用户问题相关的指标、表、字段、关系、规则和
SQL 示例。

## 知识从哪里来

1.  DuckDB catalog：真实表名、字段、类型、主键和行数。
2.  `config/relationships.yaml`：人工核对的关联键、基数和 JOIN 路径。
3.  `config/metrics/*.yaml`：指标定义、表达式、时间字段、单位、允许维度和过滤条件。
4.  `knowledge/business_rules/`：订单状态、时间口径、NULL 规则和 JOIN
    禁忌。
5.  `knowledge/sql_examples/`：经过执行验证的问题、QueryPlan、SQL
    和适用范围。

YAML/Markdown/SQL 是 source of truth；ChromaDB
是可重建索引。不要把订单明细向量化。

## 指标 YAML 字段

至少包含 `metric_id`、`display_name`、`description`、`expression` 或
compiler
key、`source_model`、`time_column`、`default_filters`、`allowed_dimensions`、`unit`、`caveats`、`version`。首批实现
`item_sales_amount`、`completed_order_count`、`item_sales_aov`。

## 检索实现

采用轻量 Hybrid Retrieval： - 元数据过滤：按文档类型、指标
ID、表名过滤。 - BM25/关键词：匹配字段名、指标别名和业务词。 -
ChromaDB + 本地多语言 Sentence Transformers：语义检索。 - 使用 RRF
合并排名，默认 top-k=5，可配置。 - 暂不引入 reranker。 - 返回
doc_id、来源路径、类型和排名，便于审计。 - 本地 embedding 模型缓存不提交
Git。若模型无法下载，关键词/元数据检索必须仍能运行。

## 推荐模块

``` text
config/metrics/
config/relationships.yaml
knowledge/business_rules/
knowledge/sql_examples/
src/retail_insight_agent/semantic/
  registry.py
  schema_extractor.py
  documents.py
  indexer.py
  retriever.py
scripts/build_knowledge_index.py
```

## 测试与验收

-   YAML 缺字段、重复 ID、未知表/字段必须报错。
-   检索问题能找到预期指标和关键表。
-   所有结果有来源 ID。
-   重建索引不重复累积。
-   修改知识源后索引可重建。
-   向量模型不可用时 fallback 正常。
-   准备至少 15 个检索测试问题；有人工标注相关文档后才计算 Recall@K。

## Codex 任务

只实现 Phase 02。先检查 Phase 01
的真实表结构，再创建指标、关系和业务规则文件。实现 Hybrid Retrieval
与索引重建。不要编造 Schema。首次下载 embedding
模型前说明缓存大小、网络和 CPU 影响。
