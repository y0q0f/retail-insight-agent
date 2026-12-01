"""Tests for Redis distributed rate limiting, global concurrency, and cross-instance sessions."""

from __future__ import annotations

import shutil
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from retail_insight_agent.agent import AgentLimits, AgentResponse, open_agent
from retail_insight_agent.agent.runtime import CallGate
from retail_insight_agent.api.application import create_app
from retail_insight_agent.api.demo import CATEGORY_QUESTION, STATE_QUESTION, DemoPlanner
from retail_insight_agent.api.distributed import (
    RedisCoordinator,
    RedisSemaphore,
    RedisSettings,
)
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.delivery.charts import create_chart
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]


def _find_redis_server() -> str | None:
    candidates = [
        shutil.which("redis-server"),
        str(Path.home() / ".local/bin/redis-server"),
        str(Path.home() / ".local/redis/bin/redis-server"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def redis_url(tmp_path_factory):
    binary = _find_redis_server()
    if binary is None:
        pytest.skip("redis-server binary is not installed")
    port = _free_port()
    data_dir = tmp_path_factory.mktemp("redis-data")
    proc = subprocess.Popen(
        [
            binary,
            "--bind",
            "127.0.0.1",
            "--port",
            str(port),
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            str(data_dir),
            "--maxmemory",
            "64mb",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"redis://127.0.0.1:{port}/0"
    settings = RedisSettings(url=url, namespace="probe")
    deadline = monotonic() + 5.0
    while monotonic() < deadline:
        try:
            coordinator = RedisCoordinator(settings)
            if coordinator.ping():
                coordinator.close()
                break
        except (OSError, RedisError):
            sleep(0.05)
    else:
        proc.terminate()
        pytest.fail("Timed out waiting for local redis-server")
    try:
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _make_mock_app(redis_url: str, namespace: str, **overrides):
    agent = Mock()
    settings = RedisSettings(url=redis_url, namespace=namespace, **overrides)

    @contextmanager
    def runtime():
        coordinator = RedisCoordinator(settings)
        try:
            yield (
                agent,
                Mock(),
                Mock(),
                {"coordinator": coordinator, "max_workers": 2},
            )
        finally:
            coordinator.close()

    return create_app(runtime), agent


def _wait_completed(client: TestClient, session_id: str, headers: dict, request_id: str):
    deadline = monotonic() + 4.0
    while monotonic() < deadline:
        resp = client.get(f"/sessions/{session_id}/requests/{request_id}", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        if body["status"] != "running":
            return body
        sleep(0.01)
    pytest.fail("Request did not finish in time")


def test_distributed_sliding_window_rate_limit(redis_url):
    namespace = f"rl-{int(monotonic() * 1000)}"
    app_a, agent_a = _make_mock_app(
        redis_url,
        namespace,
        rate_limit_requests=3,
        rate_limit_window_seconds=1,
        global_max_concurrency=5,
    )
    app_b, agent_b = _make_mock_app(
        redis_url,
        namespace,
        rate_limit_requests=3,
        rate_limit_window_seconds=1,
        global_max_concurrency=5,
    )
    for agent in (agent_a, agent_b):
        agent.run.return_value = AgentResponse(
            session_id="s", request_id="r", route="short", status="success", message="ok"
        )

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        assert client_a.get("/runtime").json()["distributed_coordinator"] == "redis"
        s1 = client_a.post("/sessions").json()
        s2 = client_b.post("/sessions").json()
        h1 = {"X-Session-Token": s1["session_token"]}
        h2 = {"X-Session-Token": s2["session_token"]}

        r1 = client_a.post(
            "/chat", json={"session_id": s1["session_id"], "message": "查七月销售额"}, headers=h1
        )
        assert r1.status_code == 202
        _wait_completed(client_a, s1["session_id"], h1, r1.json()["request_id"])

        r2 = client_b.post(
            "/chat", json={"session_id": s2["session_id"], "message": "查八月销售额"}, headers=h2
        )
        assert r2.status_code == 202
        _wait_completed(client_b, s2["session_id"], h2, r2.json()["request_id"])

        r3 = client_a.post(
            "/chat", json={"session_id": s1["session_id"], "message": "查九月销售额"}, headers=h1
        )
        assert r3.status_code == 202
        _wait_completed(client_a, s1["session_id"], h1, r3.json()["request_id"])

        # 4th request across instances within 1s window must fail fast with 429
        r4 = client_b.post(
            "/chat", json={"session_id": s2["session_id"], "message": "超限请求"}, headers=h2
        )
        assert r4.status_code == 429
        assert r4.json()["error"]["code"] == "rate_limited"
        assert int(r4.headers["retry-after"]) >= 1

        # Wait for sliding window to expire -> recovers automatically
        sleep(1.1)
        r5 = client_b.post(
            "/chat", json={"session_id": s2["session_id"], "message": "恢复请求"}, headers=h2
        )
        assert r5.status_code == 202


def test_global_concurrency_semaphore_and_cross_instance_session_lock(redis_url):
    namespace = f"conc-{int(monotonic() * 1000)}"
    app_a, agent_a = _make_mock_app(
        redis_url,
        namespace,
        rate_limit_requests=50,
        rate_limit_window_seconds=10,
        global_max_concurrency=2,
    )
    app_b, agent_b = _make_mock_app(
        redis_url,
        namespace,
        rate_limit_requests=50,
        rate_limit_window_seconds=10,
        global_max_concurrency=2,
    )

    entered_a, release_a = Event(), Event()
    entered_b, release_b = Event(), Event()

    def slow_a(session_id, message, on_progress=None):
        entered_a.set()
        release_a.wait(3)
        return AgentResponse(
            session_id=session_id, request_id="a", route="short", status="success", message="A"
        )

    def slow_b(session_id, message, on_progress=None):
        entered_b.set()
        release_b.wait(3)
        return AgentResponse(
            session_id=session_id, request_id="b", route="short", status="success", message="B"
        )

    agent_a.run.side_effect = slow_a
    agent_b.run.side_effect = slow_b

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        # Session 1 created on A, Session 2 created on B, Session 3 created on A
        s1 = client_a.post("/sessions").json()
        s2 = client_b.post("/sessions").json()
        s3 = client_a.post("/sessions").json()
        h1 = {"X-Session-Token": s1["session_token"]}
        h2 = {"X-Session-Token": s2["session_token"]}
        h3 = {"X-Session-Token": s3["session_token"]}

        try:
            job1 = client_a.post(
                "/chat", json={"session_id": s1["session_id"], "message": "q1"}, headers=h1
            )
            assert job1.status_code == 202
            assert entered_a.wait(1.5)

            # Same session_id hitting Instance B while active on Instance A -> 409 session_busy
            dup = client_b.post(
                "/chat", json={"session_id": s1["session_id"], "message": "q1-dup"}, headers=h1
            )
            assert dup.status_code == 409
            assert dup.json()["error"]["code"] == "session_busy"

            # Polling request on Instance B sees Instance A's active request
            poll_b = client_b.get(
                f"/sessions/{s1['session_id']}/requests/{job1.json()['request_id']}",
                headers=h1,
            )
            assert poll_b.status_code == 200
            assert poll_b.json()["status"] == "running"

            # 2nd concurrent session on Instance B fills global_max_concurrency=2
            job2 = client_b.post(
                "/chat", json={"session_id": s2["session_id"], "message": "q2"}, headers=h2
            )
            assert job2.status_code == 202
            assert entered_b.wait(1.5)

            # 3rd concurrent request on different session -> fast-fail 429 concurrency_limit
            rejected = client_a.post(
                "/chat", json={"session_id": s3["session_id"], "message": "q3"}, headers=h3
            )
            assert rejected.status_code == 429
            assert rejected.json()["error"]["code"] == "concurrency_limit"
        finally:
            release_a.set()
            release_b.set()

        done1 = _wait_completed(client_b, s1["session_id"], h1, job1.json()["request_id"])
        assert done1["status"] == "completed"
        _wait_completed(client_a, s2["session_id"], h2, job2.json()["request_id"])

        # After completion, slot is released -> Session 3 succeeds on Instance B
        agent_b.run.side_effect = None
        agent_b.run.return_value = AgentResponse(
            session_id=s3["session_id"], request_id="c", route="short", status="success", message="C"
        )
        job3 = client_b.post(
            "/chat", json={"session_id": s3["session_id"], "message": "q3-ok"}, headers=h3
        )
        assert job3.status_code == 202
        assert _wait_completed(client_a, s3["session_id"], h3, job3.json()["request_id"])[
            "status"
        ] == "completed"


def test_semaphore_ttl_reclamation_and_callgate_integration(redis_url):
    settings = RedisSettings(
        url=redis_url,
        namespace=f"ttl-{int(monotonic() * 1000)}",
        global_max_concurrency=1,
        semaphore_ttl_seconds=0.15,
    )
    coordinator = RedisCoordinator(settings)
    try:
        sem = RedisSemaphore(
            coordinator.client,
            f"{settings.namespace}:sem:test",
            max_concurrency=1,
            ttl_seconds=0.15,
        )
        lease = sem.acquire("crashed-worker")
        assert lease == "crashed-worker"
        with pytest.raises(Exception) as exc:
            sem.acquire("next-worker")
        assert getattr(exc.value, "code", None) == "concurrency_limit"

        # Wait past TTL without releasing crashed-worker -> auto-reclaimed
        sleep(0.22)
        reclaimed = sem.acquire("healthy-worker")
        assert reclaimed == "healthy-worker"
        sem.release(reclaimed)
        assert sem.active_count() == 0

        # CallGate with distributed semaphore enforces cap and cleans up on error
        gate_sem = RedisSemaphore(
            coordinator.client,
            f"{settings.namespace}:sem:gate",
            max_concurrency=1,
            ttl_seconds=2.0,
        )
        gate = CallGate(distributed_semaphore=gate_sem)
        assert gate.call(monotonic() + 2.0, lambda: 42) == 42
        assert gate_sem.active_count() == 0

        held = gate_sem.acquire("external-holder")
        with pytest.raises(Exception) as gate_err:
            gate.call(monotonic() + 2.0, lambda: 99)
        assert getattr(gate_err.value, "category", None) == "concurrency_limit"
        gate_sem.release(held)
    finally:
        coordinator.close()


def test_redis_outage_fail_closed_and_fail_open():
    dead_port = _free_port()
    dead_url = f"redis://127.0.0.1:{dead_port}/0"

    app_closed, _ = _make_mock_app(
        dead_url,
        "dead-closed",
        socket_timeout_seconds=0.2,
        fail_open=False,
    )
    with TestClient(app_closed) as client:
        resp = client.post("/sessions")
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "coordinator_unavailable"

    app_open, agent_open = _make_mock_app(
        dead_url,
        "dead-open",
        socket_timeout_seconds=0.2,
        fail_open=True,
    )
    agent_open.run.return_value = AgentResponse(
        session_id="s", request_id="r", route="short", status="success", message="ok"
    )
    with TestClient(app_open) as client:
        created = client.post("/sessions")
        assert created.status_code == 201


def test_real_agent_cross_instance_warehouse_query(synthetic_olist, tmp_path, redis_url):
    out = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, out, synthetic=True)
    database = out / DATABASE_NAME
    install_query_view(database)
    index = tmp_path / "index"
    rebuild_index(database, ROOT, index)
    checkpoint = tmp_path / "checkpoint.sqlite"
    namespace = f"real-{int(monotonic() * 1000)}"
    settings = RedisSettings(
        url=redis_url,
        namespace=namespace,
        rate_limit_requests=20,
        rate_limit_window_seconds=10,
        global_max_concurrency=2,
    )

    @contextmanager
    def make_runtime():
        coordinator = RedisCoordinator(settings)
        artifacts = ArtifactStore(tmp_path)
        with open_agent(
            QueryTools(database, ROOT),
            Retriever(index),
            DemoPlanner(),
            checkpoint_path=checkpoint,
            artifact_store=artifacts,
            limits=AgentLimits(max_steps=8),
            distributed_semaphore=coordinator.gate_semaphore,
            wal_mode=True,
        ) as agent:
            try:
                yield agent, artifacts, create_chart, {"coordinator": coordinator}
            finally:
                coordinator.close()

    with (
        TestClient(create_app(make_runtime)) as client_a,
        TestClient(create_app(make_runtime)) as client_b,
    ):
        session = client_a.post("/sessions").json()
        headers = {"X-Session-Token": session["session_token"]}
        resp = client_b.post(
            "/chat",
            json={"session_id": session["session_id"], "message": STATE_QUESTION},
            headers=headers,
        )
        assert resp.status_code == 202
        done = _wait_completed(
            client_a, session["session_id"], headers, resp.json()["request_id"]
        )
        assert done["status"] == "completed"
        assert done["table"]["rows"] == [["SP", "90.90"]]

        follow_up = client_a.post(
            "/chat",
            json={"session_id": session["session_id"], "message": CATEGORY_QUESTION},
            headers=headers,
        )
        assert follow_up.status_code == 202
        done2 = _wait_completed(
            client_b, session["session_id"], headers, follow_up.json()["request_id"]
        )
        assert done2["status"] == "completed"
        assert done2["evidence"]["time_ranges"] == done["evidence"]["time_ranges"]
        assert done2["table"]["columns"][0] == "product_category"
