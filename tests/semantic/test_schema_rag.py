import shutil
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.semantic.documents import load_documents
from retail_insight_agent.semantic.indexer import (
    load_embedder,
    open_chroma,
    rebuild_index,
)
from retail_insight_agent.semantic.registry import load_registry
from retail_insight_agent.semantic.retriever import Retriever
from retail_insight_agent.semantic.schema_extractor import extract_schema, open_catalog

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def warehouse(synthetic_olist, tmp_path):
    output = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, output, synthetic=True)
    return output / DATABASE_NAME


@pytest.fixture
def knowledge_root(tmp_path):
    root = tmp_path / "repository"
    for directory in ("config", "knowledge"):
        shutil.copytree(ROOT / directory, root / directory)
    for path in (
        "docs/data_dictionary.md",
        "docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md",
        "src/retail_insight_agent/data/transformations.py",
    ):
        destination = root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, destination)
    return root


def test_catalog_uses_real_objects_and_distinguishes_key_types(warehouse):
    with closing(open_catalog(warehouse)) as connection:
        catalog = extract_schema(connection)
    fact = catalog["dwd.fact_order_items"]
    assert fact.primary_key == ()
    assert fact.logical_key == ("order_id", "order_item_id")
    assert fact.row_count == 6
    assert fact.columns["price"] == "DECIMAL(18,2)"
    assert catalog["ads.ads_sales_by_state"].kind == "VIEW"
    assert "order_payments" not in {table.split(".")[1] for table in catalog}
    documents = load_documents(warehouse, ROOT)
    assert sum(doc.kind == "sql_example" for doc in documents) == 3
    assert all(doc.doc_id and doc.source_path for doc in documents)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda text: text.replace("unit: BRL\n", ""), "unit"),
        (
            lambda text: text.replace("dwd.fact_order_items", "dwd.nonexistent"),
            "Unknown model",
        ),
        (
            lambda text: text.replace(
                "time_column: order_purchase_timestamp", "time_column: absent"
            ),
            "unknown fields absent",
        ),
        (lambda text: text + "version: 2\n", "duplicate YAML key"),
    ],
)
def test_registry_rejects_invalid_metric_yaml(warehouse, knowledge_root, change, error):
    path = knowledge_root / "config/metrics/item_sales_amount.yaml"
    path.write_text(change(path.read_text()))
    with (
        closing(open_catalog(warehouse)) as connection,
        pytest.raises(ValueError, match=error),
    ):
        load_registry(knowledge_root, extract_schema(connection))


def test_registry_rejects_duplicate_metric_ids(warehouse, knowledge_root):
    path = knowledge_root / "config/metrics/item_sales_amount.yaml"
    shutil.copyfile(path, path.with_name("duplicate.yaml"))
    with (
        closing(open_catalog(warehouse)) as connection,
        pytest.raises(ValueError, match="Duplicate metric ID"),
    ):
        load_registry(knowledge_root, extract_schema(connection))


def test_examples_reject_undeclared_sources(warehouse, knowledge_root):
    path = knowledge_root / "knowledge/sql_examples/sales_by_state.sql"
    path.write_text("SELECT customer_state, 1 AS item_sales_amount FROM ods.customers")
    with pytest.raises(ValueError, match="SQL tables do not match"):
        load_documents(warehouse, knowledge_root)


def test_sql_examples_match_fixture_metrics(warehouse):
    directory = ROOT / "knowledge/sql_examples"
    with closing(open_catalog(warehouse)) as connection:
        sales = connection.execute(
            (directory / "sales_by_state.sql").read_text()
        ).fetchall()
        orders = connection.execute(
            (directory / "orders_by_category.sql").read_text()
        ).fetchall()
        aov = connection.execute(
            (directory / "item_sales_aov.sql").read_text()
        ).fetchall()
    assert sales == [("SP", Decimal("90.90"))]
    assert orders == [("UNKNOWN", 1), ("furniture", 1)]
    assert aov[0][0] == pytest.approx(90.90)


QUESTIONS = [
    ("2018年7月各州商品销售额排名", "item_sales_amount", "ads.ads_sales_by_state"),
    ("商品销售额每日趋势", "item_sales_amount", "ads.ads_sales_daily"),
    ("按品类看商品销售额", "item_sales_amount", "ads.ads_sales_by_category"),
    ("按 seller_id 看商品销售额", "item_sales_amount", "ads.ads_sales_by_seller"),
    ("销售额的运费 freight_value 怎么算", "item_sales_amount", "dwd.fact_order_items"),
    ("sales amount by customer_state", "item_sales_amount", "ads.ads_sales_by_state"),
    ("已送达订单数怎么定义", "completed_order_count", "ods.orders"),
    ("按商品类目统计完成订单数", "completed_order_count", "dwd.fact_order_items"),
    ("完成订单数如何对 order_id 去重", "completed_order_count", "dwd.fact_order_items"),
    ("每个卖家的送达单量", "completed_order_count", "dwd.fact_order_items"),
    ("completed orders by purchase time", "completed_order_count", "ods.orders"),
    ("平均每单商品金额是多少", "item_sales_aov", "dwd.fact_order_items"),
    ("商品销售客单价按州分析", "item_sales_aov", "dwd.fact_order_items"),
    ("AOV 分母为零如何处理", "item_sales_aov", "dwd.fact_order_items"),
    (
        "average order value by product_category",
        "item_sales_aov",
        "dwd.fact_order_items",
    ),
]


@pytest.fixture
def lexical(warehouse, tmp_path):
    index_dir = tmp_path / "vector"
    rebuild_index(warehouse, ROOT, index_dir)
    return Retriever(index_dir)


@pytest.mark.parametrize(("question", "metric", "table"), QUESTIONS)
def test_retrieval_questions(lexical, question, metric, table):
    assert f"metric:{metric}" in {
        hit.document.doc_id for hit in lexical.search(question, kind="metric", top_k=2)
    }
    schema_hits = lexical.search(question, kind="schema", metric_id=metric, top_k=3)
    assert f"schema:{table}" in {hit.document.doc_id for hit in schema_hits}


def test_unavailable_model_and_metadata_only(warehouse, tmp_path):
    index_dir = tmp_path / "vector"
    embedder = load_embedder(tmp_path / "missing-model")
    assert embedder is None
    manifest = rebuild_index(warehouse, ROOT, index_dir, embedder)
    assert manifest["vector"] is None
    retriever = Retriever(index_dir, embedder)
    hits = retriever.search(
        "", kind="schema", metric_id="item_sales_aov", table="dwd.fact_order_items"
    )
    assert [hit.document.doc_id for hit in hits] == ["schema:dwd.fact_order_items"]
    assert retriever.search("商品销售额", table="dwd.missing") == []
    assert retriever.search("") == []
    with pytest.raises(ValueError, match="top_k"):
        retriever.search("客单价", top_k=0)


def test_manifest_rebuild_updates_sources(warehouse, knowledge_root, tmp_path):
    index_dir = tmp_path / "vector"
    before = rebuild_index(warehouse, knowledge_root, index_dir)
    assert rebuild_index(warehouse, knowledge_root, index_dir) == before
    path = knowledge_root / "knowledge/business_rules/metric_scope.md"
    path.write_text(path.read_text() + "\n测试词索引重建。\n")
    after = rebuild_index(warehouse, knowledge_root, index_dir)
    assert len(after["documents"]) == len(before["documents"])
    assert (
        Retriever(index_dir).search("测试词索引重建", kind="rule")[0].document.doc_id
        == "rule:metric_scope"
    )


class TestEmbedder:
    __test__ = False
    model_id = "synthetic-test-embedder"

    def encode(self, texts):
        return [[1.0, 0.0] if "UNKNOWN" in text else [0.0, 1.0] for text in texts]


def test_chroma_filters_fuses_and_rebuilds(warehouse, knowledge_root, tmp_path):
    pytest.importorskip("chromadb")
    index_dir = tmp_path / "vector"
    embedder = TestEmbedder()
    index = rebuild_index(warehouse, knowledge_root, index_dir, embedder)
    assert index["vector"]
    client = open_chroma(index_dir)
    collection = client.get_collection(
        index["vector"]["collection"], embedding_function=None
    )
    assert collection.count() == len(index["documents"])
    assert rebuild_index(warehouse, knowledge_root, index_dir, embedder) == index

    hits = Retriever(index_dir, embedder).search(
        "UNKNOWN 缺失类目", kind="rule", metric_id="item_sales_aov", top_k=2
    )
    assert hits[0].document.doc_id == "rule:nulls_and_grain"
    assert hits[0].keyword_rank == hits[0].vector_rank == 1
    assert hits[0].score == pytest.approx(2 / 61)
    assert all(hit.document.kind == "rule" for hit in hits)

    path = knowledge_root / "knowledge/business_rules/join_grain.md"
    path.unlink()
    changed = rebuild_index(warehouse, knowledge_root, index_dir, embedder)
    assert changed["vector"] != index["vector"]
    assert len(client.list_collections()) == 1
    assert client.get_collection(
        changed["vector"]["collection"], embedding_function=None
    ).count() == len(changed["documents"])

    client.delete_collection(changed["vector"]["collection"])
    hits = Retriever(index_dir, embedder).search("UNKNOWN 缺失类目")
    assert hits
    assert all(hit.vector_rank is None for hit in hits)
