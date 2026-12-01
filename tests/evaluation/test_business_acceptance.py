import json
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from retail_insight_agent.api.application import create_app
from retail_insight_agent.api.local_planner import resolve_sales_year
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.evaluation.business_dataset import (
    Catalog,
    Utterance,
    _reference_query,
)
from retail_insight_agent.evaluation.business_runner import (
    _execute,
    _runtime,
    compare_results,
)
from retail_insight_agent.evaluation.reference import execute_reference, fingerprint
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]


def test_catalog_is_literal_natural_language_and_keeps_holdout_out_of_dev():
    catalog = Catalog(ROOT / "evals/business", development_only=True)
    assert len(catalog.select("dev")) == 90
    assert all(case.split == "dev" for case in catalog.cases)
    with pytest.raises(ValueError, match="sealed"):
        catalog.select("core")
    assert len(catalog.select("smoke")) == 5
    assert len(catalog.select("quick")) == 20
    with pytest.raises(ValueError, match="selected split"):
        catalog.select("dev", case_id="BAS-08")
    with pytest.raises(ValueError, match="human utterance"):
        Utterance(message='{"用户":"七月"}')
    locked = json.loads((ROOT / "evals/business/sha256.json").read_text())
    assert locked["sha256"] == catalog.dataset_hashes()
    core = ROOT / "evals/datasets/agent_cases.jsonl"
    assert fingerprint(core) == catalog.manifest["core_sha256"]


def test_chat_driver_sends_only_original_messages_to_one_api_session(
    synthetic_olist, tmp_path
):
    warehouse = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, warehouse, synthetic=True)
    database = warehouse / DATABASE_NAME
    catalog = Catalog(ROOT / "evals/business", development_only=True)
    [case] = catalog.select("smoke", case_id="CTX-07")
    queries = {
        f"{case.case_id}/{turn}/1": _reference_query(catalog, expected.queries[0])
        for turn, expected in enumerate(case.expected, 1)
        if expected.queries
    }
    references = {
        "queries": execute_reference(
            database, queries, expected_sha256=fingerprint(database)
        )
    }
    install_query_view(database)
    index = tmp_path / "index"
    rebuild_index(database, ROOT, index)
    runtime = partial(
        _runtime, QueryTools(database, ROOT), Retriever(index), tmp_path, b"isolated"
    )
    trace, requests = [], []

    def capture(request):
        if request.method == "POST" and request.url.path == "/chat":
            requests.append(json.loads(request.content))

    with TestClient(
        create_app(runtime, resolve_follow_up=resolve_sales_year)
    ) as client:
        client.event_hooks["request"].append(capture)
        result = _execute(
            client,
            client.app.state.sessions.agent,
            catalog,
            case,
            references,
            trace.append,
        )

    assert result["verdict"] == "passed"
    assert [request["message"] for request in requests] == [
        turn.message for turn in case.inputs
    ]
    assert all(set(request) == {"session_id", "message"} for request in requests)
    assert len({request["session_id"] for request in requests}) == 1
    assert len({row["session_hash"] for row in trace}) == 1
    assert [row["sql_calls"] for row in trace] == [0, 1, 1, 1]
    assert [
        row["effective_query_plan"]["time_range"]["start"] for row in trace[1:]
    ] == [
        "2012-07-01",
        "2018-07-01",
        "2018-07-01",
    ]
    assert trace[-1]["effective_query_plan"]["dimensions"] == []
    assert all(row["model_calls"] == 0 for row in trace)
    assert not any(
        turn.message in json.dumps(trace, ensure_ascii=False) for turn in case.inputs
    )


def test_run_comparison_reports_changed_failure_stage():
    def case(verdict, phase):
        return {
            "case_id": "GRP-01",
            "verdict": verdict,
            "turns": [{"first_failure": phase}],
        }

    before = [case("failed", "intent")]
    after = [case("failed", "sql_data")]
    assert compare_results(before, after)["differences"][0]["first_failures_after"] == [
        "sql_data"
    ]
    assert compare_results(before, before)["unchanged"] == 1


def test_development_reader_discards_sealed_body_before_utf8_decode(tmp_path):
    (tmp_path / "questions.yaml").write_bytes(
        b"BAS-01:\n  - allowed\nBAS-08:\n  - \xff\xfe\n"
    )
    catalog = Catalog.__new__(Catalog)
    catalog.folder = tmp_path
    catalog.development_only = True
    catalog.manifest = {"holdout_suffixes": ["08"]}
    assert catalog._yaml("questions") == {"BAS-01": ["allowed"]}
