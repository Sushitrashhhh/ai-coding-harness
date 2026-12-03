# Agent Harness

[![CI](https://github.com/Sushitrashhhh/ai-coding-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/Sushitrashhhh/ai-coding-harness/actions/workflows/ci.yml)

A harness that runs many autonomous coding agents in parallel. Each agent works in its own isolated sandbox: it explores a repository, edits code, runs the tests, and delivers a verified patch. A React control plane streams every agent's reasoning, tool calls, terminal output and diff live.

![Demo: 10 real gemini-4-carbon agents fixing 5 repos in parallel in E2B cloud sandboxes](docs/demo.gif)

*10 real `gemini-4-carbon` agents working on the 5 example repos in parallel, each in its own E2B cloud sandbox, sped up about 29×. All 10 passed the harness's own test run.*

## Architecture

![Architecture: React control plane, FastAPI orchestrator, N parallel agent loops, LLM and isolated sandboxes](docs/architecture.png)

*Source: [archi.excalidraw](archi.excalidraw). Open it at [excalidraw.com](https://excalidraw.com) to edit.*

```
React control plane ──SSE──▶ FastAPI orchestrator ──asyncio (semaphore)──▶ N × agent loop
   (grid of runs,                │                                         │
    live trace/terminal/diff)    ├─ event bus (per-run replay + fan-out)    ├─ Gemini (function calling)
                                 ├─ repo cache (clone once, tar in memory)  └─ Docker sandbox ◀── warm pool
                                 └─ warm pool (pre-booted containers)          (prebuilt image)
```

**Agent loop** ([backend/app/agent.py](backend/app/agent.py))
1. Provision a sandbox: claim a pre-booted container from the warm pool and copy in the cached repo.
2. Loop: Gemini calls `list_files`, `read_file`, `write_file` and `run_command` until it calls `finish` or hits the step limit.
3. Verify independently: the harness re-runs the test command itself instead of trusting the agent.
4. Deliver: `git diff` against the baseline commit gives the patch (`GET /api/runs/{id}/patch`).

**How startup is kept fast** ([backend/app/sandbox.py](backend/app/sandbox.py))
- **Prebuilt image:** the toolchain is installed already, so nothing is installed at runtime.
- **Repo cache:** each repo is cloned once, given a baseline git commit on the host, and packed into an in-memory tarball. A sandbox then needs a single `put_archive` call and no `git init`. A per-repo lock means 100 agents on the same repo trigger exactly one clone.
- **Warm pool:** booting a container is the slow step, and Docker Desktop boots them one at a time. Starting 100 cold took a p50 of **20.8 s**. The harness boots `WARM_POOL_SIZE` containers ahead of time and refills the pool after every claim. Claiming a sandbox then takes **0.1 s with 1 agent and 2.1 s with 100 agents** (p50).

**Concurrency**
- One asyncio task per run, capped by a semaphore.
- Blocking Docker SDK calls go to an enlarged thread pool.
- A shared token-bucket rate limiter plus exponential backoff keeps all agents inside the LLM's requests-per-minute budget.

## Quickstart

Requirements: Docker Desktop, Python 3.11+, Node 18+, and a free Gemini key from https://aistudio.google.com/apikey.

```bash
# 1. sandbox image (one time): build it...
docker build -t harness-sandbox:latest sandbox-image
#    ...or pull the prebuilt one from GitHub Container Registry
docker pull ghcr.io/sushitrashhhh/harness-sandbox:latest
docker tag ghcr.io/sushitrashhhh/harness-sandbox:latest harness-sandbox:latest

# 2. backend
cd backend
python -m venv .venv && .venv\Scripts\activate      # (Linux/mac: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env                               # then paste your GEMINI_API_KEY
uvicorn app.main:app --port 8000

# 3. frontend (new terminal)
cd frontend && npm install && npm run dev            # http://localhost:5173
```

Pick an example and click **Launch agent**, or click **Run all 5 examples**.

## Cloud sandboxes (E2B)

Agents can run in [E2B](https://e2b.dev) cloud microVMs instead of local Docker containers. Each agent gets its own Firecracker VM, so isolation is stronger and the laptop is no longer the limit. The agent loop is unchanged, because both backends share one interface: `create`, `exec`, `write_file` and `destroy` ([backend/app/sandbox_e2b.py](backend/app/sandbox_e2b.py)).

```bash
# 1. put your key in backend/.env:  E2B_API_KEY=...  (https://e2b.dev/dashboard?tab=keys)
# 2. build the cloud template once, from the same Dockerfile as the local image
cd backend && .venv\Scripts\activate
python ../sandbox-image/build_e2b_template.py
# 3. switch backends in backend/.env and restart the backend
SANDBOX_BACKEND=e2b
```

The UI header shows which backend is active. The repo cache still applies: each repo is snapshotted once, with its baseline commit, and uploaded into every VM. E2B boots VMs fast enough that no warm pool is needed.

**Plan limits are handled.** E2B caps how many sandboxes can run at once (10 on the free plan). Set `E2B_MAX_SANDBOXES` to your plan's limit: the scheduler then runs that many agents at a time and queues the rest. If E2B still refuses a VM, for example while a just-killed one is being released, the harness backs off and retries.

**Measured on E2B** (free plan, from a laptop in India to E2B `us-east-1`; startup includes uploading the repo):

| Run | Completed | Peak concurrent | Startup p50 | Startup p95 |
|---|---|---|---|---|
| mock LLM, 10 agents | 10/10, 0 errors | 10 | 2.34 s | 2.95 s |
| mock LLM, 20 agents (queued under the 10-sandbox cap) | 20/20, 0 errors | 10 | 2.20 s | 2.87 s |
| `gemini-4-carbon`, all 5 examples (run 1) | **5/5 solved** (4–6 steps each) | 5 | 2.83 s | 5.37 s |
| `gemini-4-carbon`, all 5 examples (run 2) | **5/5 solved** (4–6 steps each) | 5 | 2.17 s | 2.59 s |

Across the two real runs, **10 of 10 tasks were solved in E2B cloud VMs**, each verified by the harness re-running the tests. Run 2 per example: buggy-calc 110 s, string-utils 146 s, shopping-cart 156 s, lru-cache 203 s, js-todo 104 s. Most of that time is waiting on the free Gemini limit of 10 requests a minute.

Before the cap was added, 10 of the 20 agents failed with E2B's "maximum number of concurrent sandboxes" error. With the cap, all 20 completed.

## Example repos

Each folder in [examples/](examples) has a `task.json` (title, task, test command) and is listed in the UI automatically. Every test fails as shipped and passes once the code is fixed (checked inside the sandbox image).

| Example | Kind | What the agent has to do |
|---|---|---|
| [buggy-calc](examples/buggy-calc) | bug fix | 4 planted bugs: wrong operator, integer division, off-by-one, case handling |
| [string-utils](examples/string-utils) | bug fix | slugify edges, title case, word count, truncate length |
| [shopping-cart](examples/shopping-cart) | multi-file bug fix | quantity, discount-before-tax and rounding bugs split across `cart.py` and `pricing.py` |
| [lru-cache](examples/lru-cache) | feature | implement an O(1) LRU cache from a stub |
| [js-todo](examples/js-todo) | bug fix (JavaScript) | Node.js project tested with `node --test` |

Add your own by dropping a folder with a `task.json` into `examples/`.

## Benchmarks

```bash
# Infra load test, no API cost: set MOCK_LLM=1 (and WARM_POOL_SIZE=100) in backend/.env, restart the backend
python bench/load_test.py -n 100

# Real agents on every example repo (keep it small on the free tier)
python bench/load_test.py -n 1 --all-examples
```

Measured on a Windows 11 laptop with Docker Desktop (WSL2). Startup is the time from an agent starting to its sandbox being ready with the repo inside.

**Infrastructure (mock LLM, `WARM_POOL_SIZE=100`)**

| Agents at once | Completed without error | Peak concurrent | Startup p50 | Startup p95 | Run p50 |
|---|---|---|---|---|---|
| 1 | 1/1 | 1 | 0.10 s | 0.10 s | 4.2 s |
| 10 | 10/10 | 10 | 0.13 s | 0.17 s | 7.9 s |
| 50 | 50/50 | 50 | 0.55 s | 0.69 s | 37.3 s |
| 100 | 100/100 | 100 | 2.08 s | 2.45 s | 76.4 s |
| 100, no warm pool (before) | 100/100 | 100 | 20.8 s | 20.9 s | 71.8 s |

**Real agents (`gemini-4-carbon`, 1 agent per example, all 5 at once)**

| Example | Result | Steps | Files changed | Time |
|---|---|---|---|---|
| buggy-calc | ✅ tests pass | 6 | 1 | 255 s |
| string-utils | ✅ tests pass | 4 | 1 | 109 s |
| shopping-cart | ✅ tests pass | 6 | 2 | 191 s |
| lru-cache | ✅ tests pass | 6 | 1 | 257 s |
| js-todo | ✅ tests pass | 6 | 1 | 150 s |

5/5 solved, with the harness re-running the tests itself to confirm.

**Real agents at scale (`gemini-4-carbon`, "Run all 5 examples" × 10 agents each)**

| Runs | Peak concurrent | Solved (tests pass) | Steps p50 (min–max) | Startup p50 / p95 | Run time p50 |
|---|---|---|---|---|---|
| 52 (10–12 per example) | 50 | **52/52 (100%)** | 6 (4–8) | 6.4 s / 7.8 s | 24.8 min |

Every run was verified by the harness re-running the test suite itself, and every patch touches only the files the agent edited. Two settings explain the slow numbers in this run:
- **Startup:** the warm pool was set to 10 (`WARM_POOL_SIZE=10`) while 50 agents launched at once, so 40 sandboxes booted cold. With the pool sized to the batch, startup p50 at 50 agents is 0.55 s (see the infrastructure table above).
- **Run time:** all 50 agents share the free tier's 10 requests per minute, about 350 requests in total. Each agent needed only about 6 LLM steps; most of the 25 minutes was waiting for the rate limiter. The run times are long because the five agents share the free tier's 10 requests per minute (`GEMINI_RPM=10`). With a paid quota the LLM calls are not throttled.

> **Mock mode:** `MOCK_LLM=1` swaps Gemini for a scripted agent. Everything else is real: sandboxes, repo copies, command execution, test runs, diffs and streaming. This isolates the infrastructure for load testing without being limited by the free-tier quota. The mock agent doesn't fix code, so the harness's own test run marks those runs "failed". What the load test checks is that every run completes without an infrastructure error.

> **Where the time goes at 100 agents:** startup stays low because of the warm pool. The run time grows with concurrency because Docker Desktop on one laptop can only run so many commands inside containers at once. Hosted sandboxes remove that limit (see [Cloud sandboxes](#cloud-sandboxes-e2b)).

## SWE-bench Lite evaluation (pipeline ready)

[bench/swebench_lite.py](bench/swebench_lite.py) runs the harness on [SWE-bench Lite](https://www.swebench.com), a benchmark of 300 real GitHub issues from projects like Django, sympy and requests:

1. It takes a seeded random sample, so the easy issues aren't hand-picked.
2. It runs one agent per issue inside that issue's **official prebuilt image**, with the repo at `/testbed` and its dependencies installed.
3. The agent sees only the issue text. The tests that grade it stay hidden.
4. The patches are graded with the **official `swebench` evaluator**, which checks the FAIL_TO_PASS and PASS_TO_PASS tests.

```bash
python bench/swebench_lite.py -n 10 --seed 0      # backend running
```

To support this, the harness can run agents in a custom image with its own workdir and environment setup. It also has a `replace_in_file` edit tool, line-numbered range reads, and a per-run step limit. Files the image already ships with (such as a `build/` folder left by `pip install`) are kept out of the patch, so it contains only the agent's changes. A full 10-issue run needs about 25 GB of images, so it hasn't been run on the development laptop yet.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest -q
```

42 tests run without Docker, E2B or an LLM key. The LLM is scripted, and a local sandbox runs commands in a temp folder. One more test uses a real Docker container when the `harness-sandbox` image is present. CI builds that image, so the test runs on every push.

| File | What it checks |
|---|---|
| [test_agent_loop.py](backend/tests/test_agent_loop.py) | The full loop (provision, act, verify, deliver). An agent that claims "tests pass" without fixing anything is marked failed. Step limits stop looping agents. Sandbox failures end as `error`. |
| [test_tools.py](backend/tests/test_tools.py) | Every tool the LLM can call, including exact-match `replace_in_file`, which rejects ambiguous edits, and line-numbered range reads. |
| [test_orchestrator.py](backend/tests/test_orchestrator.py) | The concurrency cap is never exceeded, every queued run still completes, and events are sequenced and fanned out to every subscriber. |
| [test_api.py](backend/tests/test_api.py) | REST validation, the SSE stream replaying full history in order, stats and examples. |
| [test_infra.py](backend/tests/test_infra.py) | Repo snapshots (baseline commit, no junk, source untouched), 20 concurrent agents triggering a single snapshot, rate-limiter spacing, the E2B plan cap, and the real Docker round-trip. |

## Design decisions
- **Pluggable sandboxes: local Docker or E2B cloud.** A sandbox has four methods (create, exec, write_file, destroy), and `SANDBOX_BACKEND` picks the implementation. Adding Modal or Fly Machines would mean writing one more class, without touching the agent loop.
- **Server-Sent Events instead of WebSockets.** Traffic only flows server to client. SSE reconnects automatically and replays from the event log, and duplicates are dropped by sequence number.
- **Harness-side verification.** An LLM saying "tests pass" is not trusted. The final test run is done by the harness itself.

## Roadmap
- [x] E2B cloud sandbox backend
- [x] Warm container pool (pre-started sandboxes) to cut startup further
- [x] Test suite + CI
- [x] Sandbox image published to GitHub Container Registry
- [ ] Run the SWE-bench Lite evaluation (pipeline built, see below; needs a fast connection and ~25 GB of disk)
- [ ] Open a GitHub PR from the patch (`gh pr create`)

## License

[MIT](LICENSE)
