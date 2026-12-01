import os
from io import BytesIO

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from retail_insight_agent.delivery.artifacts import ArtifactStore, ReportLimits
from retail_insight_agent.delivery.charts import create_chart
from retail_insight_agent.delivery.models import DeliveryIssue
from retail_insight_agent.delivery.reports import render_details_xlsx
from retail_insight_agent.delivery.views import query_view


@pytest.fixture
def data_view():
    return query_view(
        {
            "status": "success",
            "metric_id": "item_sales_amount",
            "unit": "BRL",
            "definition": "已送达商品销售额，不含运费。",
            "dimensions": ["customer_state"],
            "columns": ["customer_state", "item_sales_amount"],
            "rows": [["SP", "340596.94"], ["=1+1", "321647.25"]],
            "executed_sql": "SELECT SUM(price) FROM ads.fixture WHERE x >= ?",
            "source_views": ["ads.fixture"],
            "snapshot_id": "fixture",
            "elapsed_ms": 1.0,
            "row_count": 2,
            "parameters": [{"field": "start", "value_type": "date"}],
            "time_range": {"start": "2018-06-01", "end": "2018-07-01"},
            "filters": [],
            "default_filters": {"order_status": "delivered"},
        }
    )


def test_chart_only_uses_returned_values(data_view):
    chart = create_chart(data_view)
    assert chart.status == "success"
    assert chart.x == ["SP", "=1+1"]
    assert chart.y == [340596.94, 321647.25]
    assert chart.values == ["340596.94", "321647.25"]
    with pytest.raises(DeliveryIssue, match="字段"):
        create_chart(data_view, y_field="made_up")


def test_details_xlsx_preserves_text_numeric_values_and_all_sections(data_view):
    data_view.table.rows.append(["圣保罗 · São Paulo", None])
    workbook = load_workbook(
        BytesIO(
            render_details_xlsx(
                [data_view, data_view],
                {"customer_state": "买家州", "item_sales_amount": "商品销售额"},
            )
        )
    )
    assert workbook.sheetnames == ["明细 1", "明细 2"]
    for sheet in workbook:
        assert list(sheet.values) == [
            ("买家州", "商品销售额"),
            ("SP", 340596.94),
            ("=1+1", 321647.25),
            ("圣保罗 · São Paulo", None),
        ]
        assert sheet["A3"].data_type == "s"
        assert sheet["B2"].data_type == "n"


def test_empty_duplicate_and_incompatible_line_fall_back(data_view):
    assert create_chart(data_view, kind="line").status == "empty"
    data_view.table.rows = [["SP", "4"], ["SP", "5"]]
    assert create_chart(data_view).status == "empty"
    data_view.table.rows = []
    assert create_chart(data_view).status == "empty"


def test_line_orders_exact_dates(data_view):
    data_view.table.rows = [["2018-08-01", "2"], ["2018-07-01", "1"]]
    chart = create_chart(data_view, kind="line")
    assert chart.x == ["2018-07-01", "2018-08-01"]
    assert chart.values == ["1", "2"]


def test_artifact_roundtrip_ownership_payload_and_ttl(tmp_path, data_view):
    store = ArtifactStore(tmp_path)
    workbook_id = store.export("owner", data_view, "xlsx")
    pdf_id = store.export("owner", data_view, "pdf")
    for identifier in [workbook_id.artifact_id, "../outside", "f" * 32]:
        with pytest.raises(DeliveryIssue):
            store.read("other", identifier)

    _, blob, mime = store.read("owner", workbook_id.artifact_id)
    assert mime.endswith("spreadsheetml.sheet")
    workbook = load_workbook(BytesIO(blob))
    assert workbook.sheetnames == ["摘要", "结果", "口径与证据"]
    assert workbook["结果"]["B2"].value == 340596.94
    assert workbook["结果"]["A3"].value == "=1+1"
    assert workbook["结果"]["A3"].data_type == "s"
    assert any(
        "ads.fixture" in str(values[1]) for values in workbook["口径与证据"].values
    )

    _, blob, mime = store.read("owner", pdf_id.artifact_id)
    assert mime == "application/pdf"
    extracted = "".join(page.extract_text() for page in PdfReader(BytesIO(blob)).pages)
    assert (
        "340596.94" in extracted
        and "321647.25" in extracted
        and "ads.fixture" in extracted
    )

    assert "已送达商品销售额" in extracted
    file = tmp_path / "outputs/reports" / pdf_id.filename
    os.utime(file, (1, 1))
    with pytest.raises(DeliveryIssue, match="过期"):
        store.read("owner", pdf_id.artifact_id)
    assert not file.exists()


def test_symlink_and_capacity_are_rejected(tmp_path, data_view):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "outputs").symlink_to(outside, target_is_directory=True)
    store = ArtifactStore(tmp_path)
    with pytest.raises(DeliveryIssue):
        store.export("owner", data_view, "xlsx")
    assert not list(outside.iterdir())
    (tmp_path / "outputs").unlink()
    store = ArtifactStore(tmp_path, ReportLimits(max_bytes=20))
    with pytest.raises(DeliveryIssue) as error:
        store.export("owner", data_view, "xlsx")
    assert error.value.code == "report_too_large"


def test_report_file_count_cap(tmp_path, data_view):
    store = ArtifactStore(tmp_path, ReportLimits(max_files=1))
    first = store.export("owner", data_view, "xlsx")
    with pytest.raises(DeliveryIssue) as error:
        store.export("owner", data_view, "xlsx")
    assert error.value.code == "artifact_capacity"
    assert store.read("owner", first.artifact_id)[1]


def test_download_refuses_replaced_symlink(tmp_path, data_view):
    store = ArtifactStore(tmp_path)
    artifact = store.export("owner", data_view, "xlsx")
    file = tmp_path / "outputs/reports" / artifact.filename
    file.unlink()
    neighbor = tmp_path / "fixture-private.txt"
    neighbor.write_text("private fixture")
    file.symlink_to(neighbor)
    with pytest.raises(DeliveryIssue) as error:
        store.read("owner", artifact.artifact_id)
    assert error.value.code == "artifact_not_found"
