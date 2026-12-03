"""Scheduling and event fan-out."""
import asyncio

from app import orchestrator
from app.orchestrator import ACTIVE, Orchestrator


def test_concurrency_cap_is_respected(monkeypatch):
    live, peak = 0, 0

    async def fake_agent(run, emit):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        run.status = "running"  # the real agent sets status, then emits it
        emit("status", {"status": "running"})
        await asyncio.sleep(0.02)
        run.status = "succeeded"
        emit("status", {"status": "succeeded"})
        live -= 1

    monkeypatch.setattr(orchestrator, "run_agent", fake_agent)

    async def main():
        orch = Orchestrator()
        orch.sem = asyncio.Semaphore(3)
        runs = [orch.submit("r", "t", "") for _ in range(12)]
        while any(r.status != "succeeded" for r in runs):
            await asyncio.sleep(0.01)
        return orch, runs

    orch, runs = asyncio.run(main())
    assert peak == 3                       # never more than the cap...
    assert len(runs) == 12                 # ...but every run still completes
    assert len({r.id for r in runs}) == 12  # unique ids
    assert orch.peak_active == 3


def test_events_are_sequenced_and_fanned_out_to_every_subscriber():
    async def main():
        orch = Orchestrator()
        run = orchestrator.Run(repo="r", task="t", test_cmd="")
        orch.runs[run.id] = run
        a, b = asyncio.Queue(), asyncio.Queue()
        run.subscribers |= {a, b}
        for i in range(5):
            orch.emit(run, "thought", {"i": i})
        return run, [a.get_nowait()["seq"] for _ in range(5)], [b.get_nowait()["seq"] for _ in range(5)]

    run, seq_a, seq_b = asyncio.run(main())
    assert seq_a == seq_b == [0, 1, 2, 3, 4]
    assert [e["seq"] for e in run.events] == [0, 1, 2, 3, 4]  # kept for replay


def test_peak_active_counts_only_active_states():
    orch = Orchestrator()
    runs = [orchestrator.Run(repo="r", task="t", test_cmd="") for _ in range(4)]
    for r, s in zip(runs, ["running", "provisioning", "queued", "succeeded"]):
        r.status = s
        orch.runs[r.id] = r
    orch.emit(runs[0], "status", {"status": "running"})
    assert orch.peak_active == sum(r.status in ACTIVE for r in runs) == 2
