import json
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Timer

import duckdb
import yaml
from pydantic import Field

from .registry import (
    Metadata,
    Text,
    UniqueLoader,
    load_registry,
    read_yaml,
    require_model,
)
from .schema_extractor import extract_schema, open_catalog

FIELD_LABELS = {
    "order_id": "订单号",
    "order_status": "订单状态 已送达",
    "order_purchase_timestamp": "下单时间 purchase time",
    "order_date": "下单日期 按天 每日 日汇总",
    "customer_state": "买家州 各州 州排名",
    "seller_state": "卖家州 发货州 发货地",
    "product_category": "商品类目 品类",
    "seller_id": "卖家 商家",
    "price": "商品行价格",
    "freight_value": "运费",
    "item_sales_amount": "商品销售额",
}


@dataclass(frozen=True)
class Document:
    doc_id: str
    kind: str
    source_path: str
    title: str
    text: str
    metric_ids: tuple[str, ...] = ()
    tables: tuple[str, ...] = ()

    @property
    def searchable_text(self) -> str:
        return f"{self.title}\n{self.text}\n{' '.join(self.tables)} {' '.join(self.metric_ids)}"


class Rule(Metadata):
    title: Text
    metric_ids: list[Text]
    tables: list[Text]
    sources: list[Text] = Field(min_length=1)


class Example(Metadata):
    example_id: Text
    question: Text
    tables: list[Text] = Field(min_length=1)
    underlying_tables: list[Text] = Field(default_factory=list)
    scope: Text
    expected_columns: list[Text] = Field(min_length=1)
    query_plan: dict
    sources: list[Text] = Field(min_length=1)


def _check_refs(root, catalog, metrics, tables, metric_ids, sources):
    for table in tables:
        require_model(catalog, table)
    for metric_id in metric_ids:
        if metric_id not in metrics:
            raise ValueError(f"Unknown metric ID: {metric_id}")
    for source in sources:
        path = (root / source).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Invalid provenance path: {source}")


def _example_documents(connection, root, catalog, metrics):
    directory = root / "knowledge/sql_examples"
    manifest = directory / "examples.yaml"
    for entry in read_yaml(manifest):
        example = Example.model_validate(entry)
        if not example.example_id.isidentifier():
            raise ValueError(f"Invalid SQL example ID: {example.example_id}")
        metric_id = example.query_plan.get("metric_id")
        _check_refs(
            root,
            catalog,
            metrics,
            [*example.tables, *example.underlying_tables],
            [metric_id],
            example.sources,
        )
        metric, _ = metrics[metric_id]
        plan = example.query_plan
        dimensions = plan.get("dimensions")
        if not isinstance(dimensions, list) or not set(dimensions) <= set(
            metric.allowed_dimensions
        ):
            raise ValueError(f"{example.example_id}: invalid example dimensions")
        time_range = plan["time_range"]
        if date.fromisoformat(time_range["start"]) >= date.fromisoformat(
            time_range["end"]
        ):
            raise ValueError(f"{example.example_id}: invalid example time range")
        if not set(example.tables) <= {metric.source_model, *metric.related_models}:
            raise ValueError(
                f"{example.example_id}: tables do not match metric sources"
            )

        path = directory / f"{example.example_id}.sql"
        sql = path.read_text(encoding="utf-8").strip()
        statements = connection.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise ValueError(f"{path}: expected one curated SELECT")
        if connection.get_table_names(sql, qualified=True) != set(
            example.underlying_tables or example.tables
        ):
            raise ValueError(f"{path}: SQL tables do not match declared sources")
        connection.execute(sql)
        columns = [column[0] for column in connection.description]
        if columns != example.expected_columns:
            raise ValueError(
                f"{path}: expected columns {example.expected_columns}, got {columns}"
            )
        # Execute and consume the result. Only example text and provenance go into the index.
        connection.fetchall()
        text = (
            f"{example.scope}\n{json.dumps(plan, ensure_ascii=False)}\n{sql}"
            f"\nSources: {', '.join(example.sources)}"
        )
        yield Document(
            f"sql:{example.example_id}",
            "sql_example",
            path.relative_to(root).as_posix(),
            example.question,
            text,
            (metric_id,),
            tuple(example.tables),
        )


def _collect_documents(connection, root):
    catalog = extract_schema(connection)
    metrics, relationships = load_registry(root, catalog)
    metric_ids_by_table = {table: [] for table in catalog}
    documents = []
    for metric_id, (metric, path) in metrics.items():
        tables = (metric.source_model, *metric.related_models)
        _check_refs(root, catalog, metrics, tables, [metric_id], metric.sources)
        for table in tables:
            metric_ids_by_table[table].append(metric_id)
        documents.append(
            Document(
                f"metric:{metric_id}",
                "metric",
                path,
                metric.display_name,
                metric.model_dump_json(),
                (metric_id,),
                tables,
            )
        )
    for name, model in catalog.items():
        fields = ", ".join(f"{field} {dtype}" for field, dtype in model.columns.items())
        labels = " ".join(
            FIELD_LABELS[field] for field in model.columns if field in FIELD_LABELS
        )
        metric_terms = []
        for metric_id in metric_ids_by_table[name]:
            metric, _ = metrics[metric_id]
            metric_terms.extend([metric.display_name, *metric.aliases])
        text = (
            f"{model.kind}. Columns: {fields}. Rows: {model.row_count}. "
            f"{labels}. Applicable metrics: {', '.join(metric_terms)}. "
            f"Physical primary key: {', '.join(model.primary_key) or 'none'}. "
            f"Phase 01 logical key: {', '.join(model.logical_key) or 'not declared'}. "
            "Sources: DuckDB catalog; docs/data_dictionary.md."
        )
        documents.append(
            Document(
                f"schema:{name}",
                "schema",
                f"duckdb://{name}",
                name,
                text,
                tuple(metric_ids_by_table[name]),
                (name,),
            )
        )
    for name, relationship in relationships.items():
        tables = (relationship.left_model, relationship.right_model)
        _check_refs(root, catalog, metrics, tables, (), relationship.sources)
        documents.append(
            Document(
                f"relationship:{name}",
                "relationship",
                "config/relationships.yaml",
                f"{name} JOIN 关联键与基数",
                relationship.model_dump_json(),
                tables=tables,
            )
        )
    for path in sorted((root / "knowledge/business_rules").glob("*.md")):
        first, _, remainder = path.read_text(encoding="utf-8").partition("\n")
        header, separator, body = remainder.partition("\n---\n")
        if first != "---" or not separator or not body.strip():
            raise ValueError(f"{path}: expected YAML front matter and rule text")
        rule = Rule.model_validate(yaml.load(header, Loader=UniqueLoader))
        _check_refs(root, catalog, metrics, rule.tables, rule.metric_ids, rule.sources)
        text = f"{body.strip()}\nSources: {', '.join(rule.sources)}"
        documents.append(
            Document(
                f"rule:{path.stem}",
                "rule",
                path.relative_to(root).as_posix(),
                rule.title,
                text,
                tuple(rule.metric_ids),
                tuple(rule.tables),
            )
        )
    documents.extend(_example_documents(connection, root, catalog, metrics))
    if len({doc.doc_id for doc in documents}) != len(documents):
        raise ValueError("Duplicate knowledge document IDs")
    return sorted(documents, key=lambda doc: doc.doc_id)


def load_documents(database: Path, root: Path) -> list[Document]:
    with closing(open_catalog(database)) as connection:
        timer = Timer(30, connection.interrupt)
        timer.start()
        try:
            return _collect_documents(connection, root.resolve())
        finally:
            timer.cancel()
            timer.join()
