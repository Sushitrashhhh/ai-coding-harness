"""Run the harness on a random SWE-bench Lite subset and grade it with the official evaluator.

    python bench/swebench_lite.py -n 10 --seed 0             # backend must be running
    python bench/swebench_lite.py --eval-only <out dir>       # re-grade saved predictions

Pipeline:
  1. fetch SWE-bench Lite (300 real GitHub issues) and take a seeded random sample
  2. pull each instance's official prebuilt image (repo at /testbed, deps installed)
  3. launch one agent per issue through the harness API (image = that instance image)
     - the agent sees only the issue text; the grading tests stay hidden
  4. collect each agent's patch into predictions.jsonl
  5. grade with the official `swebench` harness (FAIL_TO_PASS + PASS_TO_PASS tests),
     run inside a Linux container that talks to the host's Docker daemon
"""
import argparse
import json
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATASET = "princeton-nlp/SWE-bench_Lite"
SETUP = "source /opt/miniconda3/bin/activate && conda activate testbed"
MODEL_TAG = "agent-harness"

TASK = """You are resolving a real GitHub issue in the {repo} repository.

<issue>
{problem}
</issue>

The repository is checked out at the commit where this issue was reported.
Edit the non-test source files to resolve the issue. The tests that will grade
your change are hidden and are not in the repository. So:
1. Find the relevant code (grep -rn is your friend).
2. Reproduce the bug yourself with a small script via run_command (python -c "..." or a temp file).
3. Make a minimal fix with replace_in_file.
4. Re-run your reproduction, and any existing tests close to the change.
Do not modify or add test files. Delete any temporary scripts you created. Then call finish."""


def http(base, path, body=None):
    req = urllib.request.Request(
        base + path, method="POST" if body else "GET",
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()


def _get_json(url: str, attempts: int = 6) -> dict:
    for i in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return json.loads(r.read())
        except Exception as e:  # slow / busy connections: back off and retry
            if i == attempts - 1:
                raise
            print(f"  fetch failed ({type(e).__name__}), retrying in {5 * 2 ** i}s", flush=True)
            time.sleep(5 * 2 ** i)


def load_dataset() -> list[dict]:
    """All 300 SWE-bench Lite instances, cached on disk after the first fetch."""
    cache = ROOT / "swebench" / "lite-dataset.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"dataset": DATASET, "config": "default", "split": "test",
                                    "offset": offset, "length": 100})
        page = _get_json(f"https://datasets-server.huggingface.co/rows?{q}")
        rows += [x["row"] for x in page["rows"]]
        offset += 100
        if offset >= page["num_rows_total"]:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(rows), encoding="utf-8")
            return rows


def image_for(instance_id: str) -> str:
    return f"swebench/sweb.eval.x86_64.{instance_id.replace('__', '_1776_')}:latest".lower()


def pull(images: list[str], min_free_gb: float = 8) -> None:
    import shutil
    for i, img in enumerate(images, 1):
        free = shutil.disk_usage(Path.home().anchor).free / 1e9  # Docker Desktop's disk lives here
        if free < min_free_gb:
            sys.exit(f"stopping: only {free:.0f} GB free on disk (need {min_free_gb})")
        have = subprocess.run(["docker", "image", "inspect", img], capture_output=True).returncode == 0
        print(f"  [{i}/{len(images)}] {'cached ' if have else 'pulling'} {img}", flush=True)
        if not have:
            subprocess.run(["docker", "pull", "-q", img], check=True, stdout=subprocess.DEVNULL)


def run_agents(base: str, sample: list[dict], concurrency: int, max_steps: int) -> dict:
    """Launch at most `concurrency` agents at a time; return instance_id -> run dict."""
    pending, active, done = list(sample), {}, {}
    t0 = time.time()
    while pending or active:
        while pending and len(active) < concurrency:
            inst = pending.pop(0)
            rid = http(base, "/api/runs", {
                "repo": "", "image": image_for(inst["instance_id"]), "workdir": "/testbed",
                "setup": SETUP, "max_steps": max_steps, "test_cmd": "",
                "task": TASK.format(repo=inst["repo"], problem=inst["problem_statement"]),
            })["ids"][0]
            active[inst["instance_id"]] = rid
            print(f"  {time.time() - t0:6.0f}s  start  {inst['instance_id']}  (run {rid})", flush=True)
        time.sleep(5)
        for iid, rid in list(active.items()):
            run = http(base, f"/api/runs/{rid}")
            if run["status"] in ("succeeded", "failed", "error"):
                run["patch"] = http(base, f"/api/runs/{rid}/patch") or ""
                done[iid] = run
                del active[iid]
                m = run["metrics"]
                print(f"  {time.time() - t0:6.0f}s  done   {iid}  {run['status']}  steps={m.get('steps')}  "
                      f"files={m.get('files_changed')}  {m.get('total_ms', 0) / 1000:.0f}s", flush=True)
    return done


def evaluate(out: Path, ids: list[str], workers: int) -> dict:
    """Grade predictions with the official SWE-bench harness, run from a Linux container."""
    cmd = (
        "pip install -q --root-user-action=ignore swebench >/dev/null && "
        "python -m swebench.harness.run_evaluation "
        f"--dataset_name {DATASET} --predictions_path predictions.jsonl "
        f"--instance_ids {' '.join(ids)} --max_workers {workers} "
        "--run_id harness --namespace swebench --cache_level instance --timeout 1800"
    )
    subprocess.run(["docker", "run", "--rm", "-v", "/var/run/docker.sock:/var/run/docker.sock",
                    "-v", f"{out}:/work", "-w", "/work", "python:3.11-slim", "bash", "-c", cmd], check=True)
    report = out / f"{MODEL_TAG}.harness.json"
    return json.loads(report.read_text())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=10, help="instances to sample")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--concurrency", type=int, default=3, help="agents at once (LLM quota bound)")
    ap.add_argument("--max-steps", type=int, default=50)
    ap.add_argument("--eval-workers", type=int, default=2)
    ap.add_argument("--eval-only", type=Path, help="grade an existing output directory")
    args = ap.parse_args()

    if args.eval_only:
        out = args.eval_only.resolve()
        results = json.loads((out / "runs.json").read_text())
    else:
        print(f"loading {DATASET} ...", flush=True)
        rows = load_dataset()
        sample = random.Random(args.seed).sample(rows, args.n)
        print(f"{len(rows)} instances; random sample of {args.n} (seed {args.seed}):", flush=True)
        for r in sample:
            print("  ", r["instance_id"])
        print("pulling official instance images ...", flush=True)
        pull([image_for(r["instance_id"]) for r in sample])

        stats = http(args.base, "/api/stats")
        print(f"running agents ({stats['model']}, {args.concurrency} at a time, "
              f"max {args.max_steps} steps) ...", flush=True)
        t0 = time.time()
        done = run_agents(args.base, sample, args.concurrency, args.max_steps)

        out = ROOT / "swebench" / f"lite-n{args.n}-seed{args.seed}-{int(t0)}"
        out.mkdir(parents=True, exist_ok=True)
        results = {"model": stats["model"], "seed": args.seed, "n": args.n,
                   "agent_wall_s": round(time.time() - t0), "runs": done}
        (out / "runs.json").write_text(json.dumps(results, indent=2))
        with (out / "predictions.jsonl").open("w") as f:
            for iid, run in done.items():
                f.write(json.dumps({"instance_id": iid, "model_name_or_path": MODEL_TAG,
                                    "model_patch": run["patch"]}) + "\n")
        print(f"predictions -> {out / 'predictions.jsonl'}", flush=True)

    print("grading with the official SWE-bench harness ...", flush=True)
    report = evaluate(out, list(results["runs"]), args.eval_workers)
    resolved = set(report.get("resolved_ids", []))
    n = len(results["runs"])

    rows = []
    for iid, run in sorted(results["runs"].items()):
        m = run["metrics"]
        rows.append({"instance_id": iid, "resolved": iid in resolved, "status": run["status"],
                     "steps": m.get("steps"), "files_changed": m.get("files_changed"),
                     "run_s": round(m.get("total_ms", 0) / 1000)})
    summary = {"model": results["model"], "seed": results["seed"], "n": n,
               "resolved": len(resolved), "resolve_rate": round(len(resolved) / n, 3) if n else None,
               "empty_patches": report.get("empty_patch_instances"), "errors": report.get("error_instances"),
               "instances": rows}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"\nRESOLVED {len(resolved)}/{n}  ->  {out / 'summary.json'}")


if __name__ == "__main__":
    sys.exit(main())
