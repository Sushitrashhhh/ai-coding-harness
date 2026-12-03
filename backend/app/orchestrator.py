"""Schedules agent runs concurrently and fans their events out to SSE subscribers."""
import asyncio
import time
import uuid
from dataclasses import dataclass, field

from . import config
from .agent import run_agent

TERMINAL = {"succeeded", "failed", "error"}
ACTIVE = {"provisioning", "running", "verifying"}


@dataclass
class Run:
    repo: str
    task: str
    test_cmd: str
    image: str = ""        # custom sandbox image (e.g. a SWE-bench instance image)
    workdir: str = ""      # where the repo lives in that image
    setup: str = ""        # shell prefix for every command (e.g. conda activate)
    max_steps: int = 0     # 0 = config.MAX_STEPS
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: str = "queued"
    created: float = field(default_factory=time.time)
    summary: str = ""
    diff: str = ""
    metrics: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    subscribers: set = field(default_factory=set)

    def to_dict(self) -> dict:
        return {"id": self.id, "repo": self.repo, "task": self.task,
                "test_cmd": self.test_cmd, "image": self.image, "status": self.status,
                "created": self.created, "summary": self.summary,
                "metrics": self.metrics}


class Orchestrator:
    def __init__(self):
        self.runs: dict[str, Run] = {}
        self.sem = asyncio.Semaphore(config.max_concurrent_runs())
        self._tasks: set[asyncio.Task] = set()
        self.peak_active = 0

    def submit(self, repo: str, task: str, test_cmd: str, **opts) -> Run:
        run = Run(repo=repo, task=task, test_cmd=test_cmd, **opts)
        self.runs[run.id] = run
        t = asyncio.create_task(self._execute(run))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return run

    def emit(self, run: Run, type_: str, data: dict) -> None:
        ev = {"seq": len(run.events), "ts": time.time(), "type": type_, "data": data}
        run.events.append(ev)
        for q in list(run.subscribers):
            q.put_nowait(ev)
        if type_ == "status":
            self.peak_active = max(self.peak_active,
                                   sum(r.status in ACTIVE for r in self.runs.values()))

    async def _execute(self, run: Run) -> None:
        async with self.sem:
            await run_agent(run, lambda t, d: self.emit(run, t, d))
