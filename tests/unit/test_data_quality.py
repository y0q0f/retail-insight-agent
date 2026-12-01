import pytest

from retail_insight_agent.data.quality import DataQualityError
from retail_insight_agent.data.readers import SOURCES, source_paths
from retail_insight_agent.data.warehouse import build_warehouse


def test_missing_files_reports_exact_names(tmp_path):
    (tmp_path / SOURCES[0].filename).touch()
    with pytest.raises(FileNotFoundError) as error:
        source_paths(tmp_path)
    assert SOURCES[0].filename not in str(error.value)
    assert all(source.filename in str(error.value) for source in SOURCES[1:])


@pytest.mark.parametrize(
    ("filename", "before", "after", "issue"),
    [
        ("olist_customers_dataset.csv", "", "c1,dup,SP\n", "duplicate_key_rows"),
        (
            "product_category_name_translation.csv",
            "",
            "moveis,duplicate\n",
            "duplicate_key_rows",
        ),
        ("olist_orders_dataset.csv", "2018-07-01", "2018-02-30", "invalid_values"),
        ("olist_order_items_dataset.csv", "20.20", "20.201", "invalid_values"),
        (
            "olist_order_items_dataset.csv",
            ",p1,s1,",
            ",missing,s1,",
            "orphan_foreign_keys",
        ),
        ("olist_order_items_dataset.csv", ",p1,s1,", ",p1,,", "required_nulls"),
    ],
)
def test_rejects_rows_that_break_the_data_contract(
    synthetic_olist, tmp_path, filename, before, after, issue
):
    path = synthetic_olist / filename
    original = path.read_text(encoding="utf-8")
    path.write_text(
        original.replace(before, after) if before else original + after,
        encoding="utf-8",
    )
    with pytest.raises(DataQualityError, match=issue):
        build_warehouse(synthetic_olist, tmp_path / "warehouse", synthetic=True)
    assert not (tmp_path / "warehouse" / "retailinsight.duckdb").exists()


def test_missing_columns(synthetic_olist, tmp_path):
    path = synthetic_olist / "olist_order_items_dataset.csv"
    path.write_text(path.read_text().replace("freight_value", "unexpected_name"))
    with pytest.raises(
        ValueError,
        match="olist_order_items_dataset.csv: missing columns: freight_value",
    ):
        build_warehouse(synthetic_olist, tmp_path / "warehouse", synthetic=True)
