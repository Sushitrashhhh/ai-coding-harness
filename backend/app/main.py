import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import config
from .orchestrator import ACTIVE, TERMINAL, Orchestrator
from .sandbox import POOL, cleanup_stale

orch = Orchestrator()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Docker SDK calls are blocking -> give each concurrent agent room in the pool.
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=config.MAX_CONCURRENT_RUNS * 2 + 8))
    if config.SANDBOX_BACKEND == "e2b":
        from . import sandbox_e2b
        await sandbox_e2b.cleanup_stale()
        yield
        await sandbox_e2b.cleanup_stale()
        return
    await asyncio.to_thread(cleanup_stale)
    POOL.refill()  # boot warm sandboxes in the background
    yield
    await asyncio.to_thread(cleanup_stale)


app = FastAPI(title="Agent Harness", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class RunRequest(BaseModel):
    repo: str = Field("", description="Git URL or local directory path (optional if the image has the repo)")
    task: str
    test_cmd: str = ""
    count: int = Field(1, ge=1, le=500)
    image: str = Field("", description="Custom sandbox image; runs on local Docker")
    workdir: str = Field("", description="Repo location inside the image, e.g. /testbed")
    setup: str = Field("", description="Shell prefix for every command, e.g. conda activate")
    max_steps: int = Field(0, ge=0, le=200)


def _get(run_id: str):
    run = orch.runs.get(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return run


@app.post("/api/runs")
async def create_runs(req: RunRequest):
    if not req.repo and not req.image:
        raise HTTPException(422, "give a repo, an image that contains one, or both")
    opts = dict(image=req.image, workdir=req.workdir, setup=req.setup, max_steps=req.max_steps)
    runs = [orch.submit(req.repo, req.task, req.test_cmd, **opts) for _ in range(req.count)]
    return {"ids": [r.id for r in runs]}


@app.get("/api/runs")
async def list_runs():
    return [r.to_dict() for r in sorted(orch.runs.values(), key=lambda r: -r.created)]


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str):
    return _get(run_id).to_dict()


@app.get("/api/runs/{run_id}/patch", response_class=PlainTextResponse)
async def get_patch(run_id: str):
    return _get(run_id).diff


@app.get("/api/runs/{run_id}/events")
async def stream_events(run_id: str, request: Request):
    run = _get(run_id)

    async def gen():
        q: asyncio.Queue = asyncio.Queue()
        run.subscribers.add(q)  # subscribe first, then replay -> no gaps
        last = -1
        try:
            for ev in list(run.events):
                last = ev["seq"]
                yield f"data: {json.dumps(ev)}\n\n"
            if run.status in TERMINAL and run.events and run.events[-1]["type"] == "end":
                return
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if ev["seq"] <= last:
                    continue
                last = ev["seq"]
                yield f"data: {json.dumps(ev)}\n\n"
                if ev["type"] == "end":
                    break
        finally:
            run.subscribers.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _pct(vals: list, p: float):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


@app.get("/api/stats")
async def stats():
    runs = list(orch.runs.values())
    startups = [r.metrics["startup_ms"] for r in runs if "startup_ms" in r.metrics]
    done = [r for r in runs if r.status in TERMINAL]
    return {
        "total": len(runs),
        "active": sum(r.status in ACTIVE for r in runs),
        "queued": sum(r.status == "queued" for r in runs),
        "succeeded": sum(r.status == "succeeded" for r in runs),
        "failed": sum(r.status in ("failed", "error") for r in runs),
        "peak_active": orch.peak_active,
        "startup_p50_ms": _pct(startups, 50),
        "startup_p95_ms": _pct(startups, 95),
        "success_rate": round(sum(r.status == "succeeded" for r in done) / len(done), 3) if done else None,
        "sandbox_backend": config.SANDBOX_BACKEND,
        "warm_pool": ({"ready": POOL.size, "target": config.WARM_POOL_SIZE}
                      if config.SANDBOX_BACKEND == "docker" else {"ready": 0, "target": 0}),
        "mock_llm": config.MOCK_LLM,
        "model": None if config.MOCK_LLM else config.GEMINI_MODEL,
    }


EXAMPLES_DIR = (Path(__file__).resolve().parents[2] / "examples")


@app.get("/api/examples")
async def examples():
    """Preset test repos: each examples/<name>/task.json holds title, task, test_cmd."""
    out = []
    for meta in sorted(EXAMPLES_DIR.glob("*/task.json")):
        info = json.loads(meta.read_text(encoding="utf-8"))
        # project-relative path: portable, and doesn't leak the server's home directory
        out.append({"name": meta.parent.name, "repo": f"examples/{meta.parent.name}", **info})
    return out
