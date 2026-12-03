"""HTTP API and the SSE stream the React control plane reads."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import main, orchestrator


async def fake_agent(run, emit):
    emit("status", {"status": "running"})
    emit("thought", {"text": "on it"})
    run.diff = "diff --git a/x b/x\n"
    emit("diff", {"diff": run.diff})
    run.status = "succeeded"
    run.metrics.update(startup_ms=5, total_ms=10)
    emit("status", {"status": "succeeded"})
    emit("end", {"status": "succeeded", "metrics": run.metrics, "summary": "ok"})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(orchestrator, "run_agent", fake_agent)
    main.orch.runs.clear()
    with TestClient(main.app) as c:
        yield c


def wait_done(client, ids):
    for _ in range(200):
        runs = {r["id"]: r for r in client.get("/api/runs").json()}
        if all(runs[i]["status"] == "succeeded" for i in ids):
            return runs
        asyncio.run(asyncio.sleep(0.01))
    raise AssertionError("runs did not finish")


def test_launch_runs_and_list_them(client):
    ids = client.post("/api/runs", json={"repo": "r", "task": "t", "count": 3}).json()["ids"]
    assert len(ids) == 3
    runs = wait_done(client, ids)
    assert runs[ids[0]]["metrics"]["startup_ms"] == 5
    assert client.get(f"/api/runs/{ids[0]}").json()["status"] == "succeeded"
    assert client.get(f"/api/runs/{ids[0]}/patch").text.startswith("diff --git")


@pytest.mark.parametrize("body", [
    {"task": "t"},                                  # no repo and no image
    {"repo": "r", "task": "t", "count": 0},          # count out of range
    {"repo": "r", "task": "t", "count": 501},
    {"repo": "r"},                                   # no task
])
def test_invalid_requests_are_rejected(client, body):
    assert client.post("/api/runs", json=body).status_code == 422


def test_image_only_run_is_accepted(client):
    r = client.post("/api/runs", json={"image": "some/image:tag", "workdir": "/testbed", "task": "t"})
    assert r.status_code == 200


def test_unknown_run_is_404(client):
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/events").status_code == 404


def test_sse_replays_full_history_in_order_after_the_run_ended(client):
    rid = client.post("/api/runs", json={"repo": "r", "task": "t"}).json()["ids"][0]
    wait_done(client, [rid])
    with client.stream("GET", f"/api/runs/{rid}/events") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[5:]) for line in resp.iter_lines() if line.startswith("data:")]
    assert [e["type"] for e in events] == ["status", "thought", "diff", "status", "end"]
    assert [e["seq"] for e in events] == list(range(5))


def test_stats_reflect_runs(client):
    ids = client.post("/api/runs", json={"repo": "r", "task": "t", "count": 2}).json()["ids"]
    wait_done(client, ids)
    s = client.get("/api/stats").json()
    assert s["succeeded"] == 2 and s["failed"] == 0 and s["success_rate"] == 1.0
    assert s["mock_llm"] is True and s["sandbox_backend"] == "docker"
    assert s["startup_p50_ms"] == 5


def test_examples_endpoint_lists_every_example_repo(client):
    ex = client.get("/api/examples").json()
    assert {e["name"] for e in ex} >= {"buggy-calc", "string-utils", "shopping-cart", "lru-cache", "js-todo"}
    for e in ex:
        assert e["task"] and e["test_cmd"] and e["title"]


def test_percentile_helper():
    assert main._pct([], 50) is None
    assert main._pct([5, 1, 3], 50) == 3
    assert main._pct(list(range(1, 101)), 95) == 95


def test_example_paths_are_relative_and_do_not_leak_home_dir(client):
    for e in client.get("/api/examples").json():
        assert e["repo"] == f"examples/{e['name']}"
