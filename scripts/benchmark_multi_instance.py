"""Real multi-instance Uvicorn + Redis concurrent load-test benchmark."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx
from redis import Redis
from redis.exceptions import RedisError

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_redis_server() -> str:
    for candidate in (
        shutil.which("redis-server"),
        str(Path.home() / ".local/bin/redis-server"),
        str(Path.home() / ".local/redis/bin/redis-server"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("redis-server not found")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * pct)))
    return round(ordered[index], 2)


async def _wait_until_ready(
    urls: list[str], tmp_dir: Path, timeout_seconds: float = 30.0
) -> None:
    deadline = monotonic() + timeout_seconds
    async with httpx.AsyncClient(trust_env=False, timeout=1.0) as client:
        for idx, url in enumerate(urls):
            while monotonic() < deadline:
                try:
                    resp = await client.get(f"{url}/health")
                    if resp.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            else:
                log_path = tmp_dir / f"uvicorn-{idx}.log"
                detail = log_path.read_text() if log_path.is_file() else ""
                raise TimeoutError(f"Instance failed to start: {url}\n{detail}")


async def _poll_completed(
    client: httpx.AsyncClient,
    url: str,
    session_id: str,
    token: str,
    request_id: str,
    timeout_seconds: float = 15.0,
) -> dict:
    deadline = monotonic() + timeout_seconds
    headers = {"X-Session-Token": token}
    while monotonic() < deadline:
        resp = await client.get(
            f"{url}/sessions/{session_id}/requests/{request_id}", headers=headers
        )
        if resp.status_code == 200:
            body = resp.json()
            if body["status"] != "running":
                return body
        await asyncio.sleep(0.03)
    raise TimeoutError(f"Request did not complete: {request_id}")


class Cluster:
    """Manage 1 local redis-server + N real Uvicorn worker processes."""

    def __init__(
        self,
        *,
        instances: int,
        rate_limit_requests: int,
        rate_limit_window_seconds: int,
        global_max_concurrency: int,
        namespace: str,
        redis_port: int,
        tmp_dir: Path,
    ):
        self.instances = instances
        self.tmp_dir = tmp_dir
        self.redis_port = redis_port
        self.namespace = namespace
        self.ports = [_free_port() for _ in range(instances)]
        self.urls = [f"http://127.0.0.1:{port}" for port in self.ports]
        self.procs: list[subprocess.Popen] = []
        self.env = {
            **os.environ,
            "RETAIL_PLANNER_MODE": "local",
            "RETAIL_CHECKPOINT": str(tmp_dir / "checkpoint.sqlite"),
            "RETAIL_REDIS_URL": f"redis://127.0.0.1:{redis_port}/0",
            "RETAIL_REDIS_NAMESPACE": namespace,
            "RETAIL_RATE_LIMIT_REQUESTS": str(rate_limit_requests),
            "RETAIL_RATE_LIMIT_WINDOW_SECONDS": str(rate_limit_window_seconds),
            "RETAIL_GLOBAL_MAX_CONCURRENCY": str(global_max_concurrency),
            "RETAIL_LOCAL_WORKERS": "2",
            "RETAIL_MAX_SESSIONS": "64",
        }

    def start(self) -> None:
        for idx, port in enumerate(self.ports):
            log_file = (self.tmp_dir / f"uvicorn-{idx}.log").open("wb")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "retail_insight_agent.api.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(ROOT),
                env=self.env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            self.procs.append(proc)

    def stop(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in self.procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


async def run_concurrency_scenario(redis_port: int, tmp_dir: Path) -> dict:
    namespace = f"bench-conc-{int(monotonic() * 1000)}"
    cluster = Cluster(
        instances=3,
        rate_limit_requests=200,
        rate_limit_window_seconds=10,
        global_max_concurrency=2,
        namespace=namespace,
        redis_port=redis_port,
        tmp_dir=tmp_dir / "conc",
    )
    (tmp_dir / "conc").mkdir(parents=True, exist_ok=True)
    cluster.start()
    redis_client = Redis(host="127.0.0.1", port=redis_port, decode_responses=True)
    peak_active = 0
    sampling = True

    async def monitor_peak() -> None:
        nonlocal peak_active
        sem_key = f"{namespace}:sem:chat"
        while sampling:
            peak_active = max(peak_active, int(redis_client.zcard(sem_key)))
            await asyncio.sleep(0.005)

    try:
        await _wait_until_ready(cluster.urls, cluster.tmp_dir)
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            sessions = []
            for idx in range(18):
                resp = await client.post(f"{cluster.urls[idx % 3]}/sessions")
                resp.raise_for_status()
                sessions.append(resp.json())

            monitor_task = asyncio.create_task(monitor_peak())
            started = monotonic()

            async def fire(idx: int):
                sess = sessions[idx]
                url = cluster.urls[idx % 3]
                t0 = monotonic()
                resp = await client.post(
                    f"{url}/chat",
                    json={
                        "session_id": sess["session_id"],
                        "message": "2018年7月各州销售额排行",
                    },
                    headers={"X-Session-Token": sess["session_token"]},
                )
                return {
                    "idx": idx,
                    "url": url,
                    "status_code": resp.status_code,
                    "body": resp.json(),
                    "latency_ms": (monotonic() - t0) * 1000,
                    "session": sess,
                }

            results = await asyncio.gather(*(fire(i) for i in range(18)))
            burst_elapsed_ms = round((monotonic() - started) * 1000, 2)

            accepted = [r for r in results if r["status_code"] == 202]
            rejected_429 = [
                r
                for r in results
                if r["status_code"] == 429
                and r["body"].get("error", {}).get("code") == "concurrency_limit"
            ]

            completed = await asyncio.gather(
                *(
                    _poll_completed(
                        client,
                        cluster.urls[(r["idx"] + 1) % 3],
                        r["session"]["session_id"],
                        r["session"]["session_token"],
                        r["body"]["request_id"],
                    )
                    for r in accepted
                )
            )
            sampling = False
            await monitor_task
            leaked = int(redis_client.zcard(f"{namespace}:sem:chat"))

        latencies = [r["latency_ms"] for r in results]
        return {
            "instances": 3,
            "global_max_concurrency": 2,
            "total_requests": len(results),
            "accepted_202": len(accepted),
            "rejected_429_concurrency": len(rejected_429),
            "completed_ok": sum(1 for c in completed if c["status"] == "completed"),
            "observed_redis_peak_leases": peak_active,
            "leaked_leases_after_finish": leaked,
            "burst_wall_ms": burst_elapsed_ms,
            "http_p50_ms": _percentile(latencies, 0.5),
            "http_p95_ms": _percentile(latencies, 0.95),
        }
    finally:
        sampling = False
        redis_client.close()
        cluster.stop()


async def run_rate_limit_scenario(redis_port: int, tmp_dir: Path) -> dict:
    namespace = f"bench-rl-{int(monotonic() * 1000)}"
    cluster = Cluster(
        instances=3,
        rate_limit_requests=10,
        rate_limit_window_seconds=2,
        global_max_concurrency=10,
        namespace=namespace,
        redis_port=redis_port,
        tmp_dir=tmp_dir / "rl",
    )
    (tmp_dir / "rl").mkdir(parents=True, exist_ok=True)
    cluster.start()
    try:
        await _wait_until_ready(cluster.urls, cluster.tmp_dir)
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            sessions = []
            for idx in range(30):
                resp = await client.post(f"{cluster.urls[idx % 3]}/sessions")
                resp.raise_for_status()
                sessions.append(resp.json())

            async def fire(idx: int):
                sess = sessions[idx]
                url = cluster.urls[idx % 3]
                t0 = monotonic()
                resp = await client.post(
                    f"{url}/chat",
                    json={
                        "session_id": sess["session_id"],
                        "message": "2018年7月各州销售额排行",
                    },
                    headers={"X-Session-Token": sess["session_token"]},
                )
                return {
                    "idx": idx,
                    "status_code": resp.status_code,
                    "body": resp.json(),
                    "retry_after": resp.headers.get("retry-after"),
                    "latency_ms": (monotonic() - t0) * 1000,
                    "session": sess,
                }

            wave1 = await asyncio.gather(*(fire(i) for i in range(25)))
            accepted1 = [r for r in wave1 if r["status_code"] == 202]
            rejected1 = [
                r
                for r in wave1
                if r["status_code"] == 429
                and r["body"].get("error", {}).get("code") == "rate_limited"
            ]
            await asyncio.gather(
                *(
                    _poll_completed(
                        client,
                        cluster.urls[r["idx"] % 3],
                        r["session"]["session_id"],
                        r["session"]["session_token"],
                        r["body"]["request_id"],
                    )
                    for r in accepted1
                )
            )
            # Wait for 2s sliding window to expire, then verify recovery
            await asyncio.sleep(2.15)
            wave2 = await asyncio.gather(*(fire(i) for i in range(25, 30)))
            accepted2 = [r for r in wave2 if r["status_code"] == 202]
            completed2 = await asyncio.gather(
                *(
                    _poll_completed(
                        client,
                        cluster.urls[r["idx"] % 3],
                        r["session"]["session_id"],
                        r["session"]["session_token"],
                        r["body"]["request_id"],
                    )
                    for r in accepted2
                )
            )

        latencies = [r["latency_ms"] for r in wave1]
        return {
            "instances": 3,
            "rate_limit": "10 req / 2s",
            "wave1_total": len(wave1),
            "wave1_accepted_202": len(accepted1),
            "wave1_rejected_429_rate_limited": len(rejected1),
            "wave1_all_429_have_retry_after": all(
                r["retry_after"] is not None and int(r["retry_after"]) >= 1
                for r in rejected1
            ),
            "wave2_after_window_total": len(wave2),
            "wave2_accepted_202": len(accepted2),
            "wave2_completed_ok": sum(
                1 for c in completed2 if c["status"] == "completed"
            ),
            "http_p50_ms": _percentile(latencies, 0.5),
            "http_p95_ms": _percentile(latencies, 0.95),
        }
    finally:
        cluster.stop()


async def run_session_mutex_scenario(redis_port: int, tmp_dir: Path) -> dict:
    namespace = f"bench-sess-{int(monotonic() * 1000)}"
    cluster = Cluster(
        instances=3,
        rate_limit_requests=100,
        rate_limit_window_seconds=10,
        global_max_concurrency=10,
        namespace=namespace,
        redis_port=redis_port,
        tmp_dir=tmp_dir / "sess",
    )
    (tmp_dir / "sess").mkdir(parents=True, exist_ok=True)
    cluster.start()
    try:
        await _wait_until_ready(cluster.urls, cluster.tmp_dir)
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            sess = (await client.post(f"{cluster.urls[0]}/sessions")).json()
            headers = {"X-Session-Token": sess["session_token"]}

            async def fire(idx: int):
                resp = await client.post(
                    f"{cluster.urls[idx % 3]}/chat",
                    json={
                        "session_id": sess["session_id"],
                        "message": "2018年7月各州销售额排行",
                    },
                    headers=headers,
                )
                return resp.status_code, resp.json()

            burst = await asyncio.gather(*(fire(i) for i in range(9)))
            winners = [body for code, body in burst if code == 202]
            conflicts = [
                body
                for code, body in burst
                if code == 409 and body.get("error", {}).get("code") == "session_busy"
            ]
            assert len(winners) == 1, burst
            first_done = await _poll_completed(
                client,
                cluster.urls[1],
                sess["session_id"],
                sess["session_token"],
                winners[0]["request_id"],
            )
            # Cross-instance follow-up on Instance 3 inheriting Turn 1 context
            follow = await client.post(
                f"{cluster.urls[2]}/chat",
                json={"session_id": sess["session_id"], "message": "SP州类目销售额"},
                headers=headers,
            )
            follow.raise_for_status()
            follow_done = await _poll_completed(
                client,
                cluster.urls[0],
                sess["session_id"],
                sess["session_token"],
                follow.json()["request_id"],
            )
        return {
            "instances": 3,
            "same_session_concurrent_requests": len(burst),
            "winner_202": len(winners),
            "conflict_409_session_busy": len(conflicts),
            "turn1_status": first_done["status"],
            "cross_instance_followup_status": follow_done["status"],
            "cross_instance_inherited_time_ranges": (
                follow_done["evidence"]["time_ranges"]
                == first_done["evidence"]["time_ranges"]
            ),
        }
    finally:
        cluster.stop()


def _start_redis(binary: str, port: int, redis_dir: Path) -> subprocess.Popen:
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
            str(redis_dir),
            "--maxmemory",
            "64mb",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = Redis(host="127.0.0.1", port=port, decode_responses=True)
    try:
        for _ in range(50):
            try:
                if client.ping():
                    return proc
            except (OSError, RedisError):
                sleep(0.05)
    finally:
        client.close()
    proc.terminate()
    raise RuntimeError("redis-server failed to start")


async def run_all(redis_port: int, tmp_path: Path) -> dict:
    conc = await run_concurrency_scenario(redis_port, tmp_path)
    rl = await run_rate_limit_scenario(redis_port, tmp_path)
    sess = await run_session_mutex_scenario(redis_port, tmp_path)
    return conc, rl, sess


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run multi-instance Uvicorn + Redis benchmark."
    )
    parser.add_argument("--json", action="store_true", help="Output JSON only")
    parser.parse_args()
    binary = _find_redis_server()
    redis_port = _free_port()
    with TemporaryDirectory(prefix="retail-bench-") as tmp:
        tmp_path = Path(tmp)
        redis_dir = tmp_path / "redis"
        redis_dir.mkdir()
        redis_proc = _start_redis(binary, redis_port, redis_dir)
        client = Redis(host="127.0.0.1", port=redis_port, decode_responses=True)
        try:
            conc, rl, sess = asyncio.run(run_all(redis_port, tmp_path))
            memory_used = client.info("memory").get("used_memory_human")
            report = {
                "redis_memory_used": memory_used,
                "scenario_1_global_concurrency": conc,
                "scenario_2_sliding_window_rate_limit": rl,
                "scenario_3_cross_instance_session_mutex": sess,
            }
        finally:
            client.close()
            redis_proc.terminate()
            redis_proc.wait(timeout=5)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
