from contextlib import contextmanager
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from retail_insight_agent.agent import AgentResponse
from retail_insight_agent.agent.models import AgentError
from retail_insight_agent.api.application import create_app


def create(client):
    result = client.post("/sessions")
    assert result.status_code == 201
    data = result.json()
    return data["session_id"], {"X-Session-Token": data["session_token"]}


def submit(client, session, headers, message="七月销售额"):
    response = client.post(
        "/chat", json={"session_id": session, "message": message}, headers=headers
    )
    assert response.status_code == 202, response.text
    return response.json()["request_id"]


def wait_for(client, session, headers, job):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        response = client.get(f"/sessions/{session}/requests/{job}", headers=headers)
        assert response.status_code == 200
        if response.json()["status"] != "running":
            return response.json()
        sleep(0.01)
    pytest.fail("request did not finish")


@pytest.fixture
def mock_client():
    agent = Mock()

    @contextmanager
    def runtime():
        yield agent, Mock(), Mock()

    with TestClient(create_app(runtime)) as client:
        yield client, agent


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("success", "completed"),
        ("needs_clarification", "needs_clarification"),
        ("error", "failed"),
    ],
)
def test_chat_status_history_and_session_ownership(mock_client, value, expected):
    client, agent = mock_client
    assert client.get("/health").json() == {"status": "ok"}
    owner, token = create(client)
    other, other_token = create(client)
    agent.run.return_value = AgentResponse(
        session_id=owner,
        request_id="agent",
        route="short",
        status=value,
        message="mock answer",
        error=AgentError(category="fixture_error", message="mock answer")
        if value == "error"
        else None,
    )
    job = submit(client, owner, token)
    assert wait_for(client, owner, token, job)["status"] == expected
    assert (
        client.get(f"/sessions/{owner}/history", headers=other_token).status_code == 404
    )
    assert (
        client.get(f"/sessions/{other}/requests/{job}", headers=other_token).status_code
        == 404
    )
    assert (
        client.get(f"/sessions/{owner}/history", headers=token).json()[0]["message"]
        == "七月销售额"
    )


def test_invalid_payload_and_adapter_exception_are_sanitized(mock_client):
    client, agent = mock_client
    owner, token = create(client)
    response = client.post(
        "/chat",
        headers=token,
        json={"session_id": owner, "message": "", "private": "hidden"},
    )
    assert response.json() == {
        "error": {"code": "invalid_request", "message": "请求格式无效。"}
    }
    agent.run.side_effect = RuntimeError("/private/test hidden")
    data = wait_for(client, owner, token, submit(client, owner, token))
    assert data["error"]["code"] == "execution_failed"
    assert "hidden" not in str(data)


def test_live_progress_and_one_pending_request_per_session(mock_client):
    client, agent = mock_client
    owner, token = create(client)
    started, finish = Event(), Event()

    def run(session_id, message, on_progress):
        on_progress("query_data:1", "running")
        started.set()
        finish.wait(2)
        return AgentResponse(
            session_id=session_id,
            request_id="agent",
            route="short",
            status="success",
            message="done",
        )

    agent.run.side_effect = run
    job = submit(client, owner, token)
    try:
        assert started.wait(1)
        data = client.get(f"/sessions/{owner}/requests/{job}", headers=token).json()
        assert data["task_progress"][-1] == {
            "step": "query_data",
            "status": "running",
            "elapsed_ms": None,
        }
        assert (
            client.post(
                "/chat", json={"session_id": owner, "message": "again"}, headers=token
            ).status_code
            == 409
        )
        assert client.delete(f"/sessions/{owner}", headers=token).status_code == 409
    finally:
        finish.set()
    assert wait_for(client, owner, token, job)["status"] == "completed"


def test_delete_releases_capacity_only_for_owner(mock_client):
    client, _ = mock_client
    client.app.state.sessions.max_sessions = 2
    owner, token = create(client)
    other, other_token = create(client)
    assert client.post("/sessions").status_code == 429
    assert client.delete(f"/sessions/{owner}", headers=other_token).status_code == 404
    assert client.post("/sessions").status_code == 429
    assert client.delete(f"/sessions/{owner}", headers=token).status_code == 204
    assert client.get(f"/sessions/{owner}/history", headers=token).status_code == 404
    assert (
        client.get(f"/sessions/{other}/history", headers=other_token).status_code == 200
    )
    create(client)
