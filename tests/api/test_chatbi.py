from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from sqlite3 import connect
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest
from test_application import create, submit, wait_for

from retail_insight_agent.agent import AgentLimits, open_agent
from retail_insight_agent.api.application import create_app
from retail_insight_agent.api.demo import (
    ANALYSIS_QUESTION,
    CATEGORY_QUESTION,
    STATE_QUESTION,
    DemoPlanner,
)
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.delivery.charts import create_chart
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def full_client(synthetic_olist, tmp_path):
    @contextmanager
    def runtime():
        out = tmp_path / "warehouse"
        build_warehouse(synthetic_olist, out, synthetic=True)
        database = out / DATABASE_NAME
        install_query_view(database)
        index = tmp_path / "index"
        rebuild_index(database, ROOT, index)
        artifacts = ArtifactStore(tmp_path)
        with open_agent(
            QueryTools(database, ROOT),
            Retriever(index),
            DemoPlanner(),
            checkpoint_path=tmp_path / "checkpoint.sqlite",
            artifact_store=artifacts,
            limits=AgentLimits(max_steps=8),
        ) as agent:
            yield agent, artifacts, create_chart

    with TestClient(create_app(runtime)) as client:
        yield client


def test_mock_agent_chart_reports_inheritance_and_download(full_client):
    owner, token = create(full_client)
    first = wait_for(
        full_client, owner, token, submit(full_client, owner, token, STATE_QUESTION)
    )
    assert first["table"]["rows"] == [["SP", "90.90"]]
    assert first["chart"]["values"] == ["90.90"]
    second = wait_for(
        full_client, owner, token, submit(full_client, owner, token, CATEGORY_QUESTION)
    )
    assert second["evidence"]["time_ranges"] == first["evidence"]["time_ranges"]
    assert second["table"]["columns"][0] == "product_category"
    assert second["evidence"]["filters"][0]["value"] == "SP"

    final = wait_for(
        full_client, owner, token, submit(full_client, owner, token, ANALYSIS_QUESTION)
    )
    assert final["status"] == "completed", final
    assert final["evidence"]["reconciliation"]["passed"]
    assert final["chart"]["x"] == [row[0] for row in final["table"]["rows"]]
    assert {item["format"] for item in final["artifacts"]} == {"xlsx", "pdf"}
    assert [step["step"] for step in final["task_progress"]].count("query_data") == 4
    assert sum(step["step"] == "export_report" for step in final["task_progress"]) == 2
    assert "80.80" in final["answer"]
    other, other_token = create(full_client)

    for artifact in final["artifacts"]:
        url = artifact["download_url"]
        assert (
            full_client.get(
                url, headers=other_token, params={"session_id": other}
            ).status_code
            == 404
        )
        download = full_client.get(url, headers=token, params={"session_id": owner})
        assert download.status_code == 200
        assert download.headers["cache-control"] == "no-store"
        if artifact["format"] == "xlsx":
            sheets = load_workbook(BytesIO(download.content))
            assert tuple(sheets["结果"].values)[1][0:4] == ("UNKNOWN", 0, 70.7, 70.7)
            assert sheets["摘要"]["B5"].value == 80.8
        else:
            text = "".join(
                page.extract_text()
                for page in PdfReader(BytesIO(download.content)).pages
            )
            assert "80.80" in text and "ads.ads_query_order_items" in text

    exported = full_client.post(
        f"/sessions/{owner}/reports",
        headers=token,
        json={"request_id": first["request_id"], "format": "xlsx"},
    )
    assert exported.status_code == 201
    assert (
        len(
            full_client.get(f"/sessions/{owner}/history", headers=token).json()[0][
                "response"
            ]["artifacts"]
        )
        == 1
    )


def test_streamlit_routes_only_through_api(monkeypatch, full_client):
    created = []

    def request(method, url, timeout, trust_env, **kwargs):
        path = urlsplit(url).path
        result = full_client.request(method, path, **kwargs)
        if method == "POST" and path == "/sessions":
            created.append(result.json()["session_id"])
        return result

    monkeypatch.setattr(httpx, "request", request)
    app = AppTest.from_file(
        str(ROOT / "app/streamlit_app.py"), default_timeout=12
    ).run()
    assert not created

    def choose(label):
        button = next(button for button in app.button if button.label == label)
        button.click().run()
        assert not app.exception

    choose("Start 开始分析 →")
    choose("七月州销售额")
    assert len(created) == 1
    assert app.get("plotly_chart")
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value["item_sales_amount"].dtype.kind in "if"
    assert [button.proto.label for button in app.get("download_button")] == [
        "导出 Excel"
    ]
    choose("生成 XLSX")
    assert {button.proto.label for button in app.get("download_button")} == {
        "导出 Excel",
        "下载 XLSX",
    }
    choose("SP 州类目")
    assert all("product_category" in frame.value.columns for frame in app.dataframe)
    choose("两期贡献与报告")
    assert any("对账通过" in element.value for element in app.markdown)
    assert {button.proto.label for button in app.get("download_button")} == {
        "导出 Excel",
        "下载 XLSX",
        "下载 PDF",
    }
    choose("删除")
    assert len(created) == 1
    assert created[0] not in full_client.app.state.sessions.data


def test_session_deletion_removes_saved_context(full_client, tmp_path):
    owner, token = create(full_client)
    saved = wait_for(
        full_client, owner, token, submit(full_client, owner, token, STATE_QUESTION)
    )
    assert saved["status"] == "completed"
    with connect(tmp_path / "checkpoint.sqlite") as database:
        query = "SELECT count(*) FROM checkpoints WHERE thread_id = ?"
        assert database.execute(query, [owner]).fetchone()[0] > 0
        assert (
            full_client.delete(f"/sessions/{owner}", headers=token).status_code == 204
        )
        assert database.execute(query, [owner]).fetchone()[0] == 0


def test_streamlit_displays_backend_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("private fixture details")

    monkeypatch.setattr(httpx, "request", unavailable)
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py")).run()
    next(b for b in app.button if b.label == "Start 开始分析 →").click().run()
    assert not app.exception
    assert "无法连接后端 API" in app.error[0].value


@pytest.mark.parametrize(
    "violation", ["foreign_source", "literal_rows", "unknown_field"]
)
def test_agent_delivery_uses_validated_sources(full_client, monkeypatch, violation):
    import json

    original = DemoPlanner.build_task_plan

    def altered(self, context):
        plan = json.loads(original(self, context))
        chart = next(
            step for step in plan["steps"] if step["tool_name"] == "create_chart"
        )
        if violation == "foreign_source":
            chart["arguments"]["source_step_id"] = "other_turn"
        elif violation == "literal_rows":
            chart["arguments"]["rows"] = [["invented", 500]]
        else:
            chart["arguments"]["y_field"] = "invented_metric"
        return json.dumps(plan)

    monkeypatch.setattr(DemoPlanner, "build_task_plan", altered)
    owner, token = create(full_client)
    answer = wait_for(
        full_client, owner, token, submit(full_client, owner, token, ANALYSIS_QUESTION)
    )
    assert answer["status"] == "failed"
    expected = {
        "foreign_source": "invalid_delivery_reference",
        "literal_rows": "invalid_tool_arguments",
        "unknown_field": "invalid_chart_field",
    }
    assert answer["error"]["code"] == expected[violation]
    assert not answer["artifacts"]
    if violation != "unknown_field":
        assert all(step["step"] != "query_data" for step in answer["task_progress"])
